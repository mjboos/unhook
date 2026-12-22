"""A week of your Bluesky timeline as JSON, for an agent or a script to read.

No model and no formatting. The file holds:

- the posts, with their full text and web URLs (reposts are merged, and
  self-threads are folded into one post);
- the links they share, grouped by normalised URL, each with everyone who
  shared it;
- conversations fetched in full, since the timeline only shows replies from
  people you follow.

It is what ``digest_collect`` gathers, written out as plain data.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from atproto import Client

from unhook.digest_collect import (
    DEFAULT_LIMIT,
    DEFAULT_MAX_THREADS,
    DEFAULT_MIN_REPLIES,
    DigestPost,
    ImageRef,
    Person,
    SharedLink,
    Thread,
    collect_posts,
    fetch_threads,
    group_links,
    link_sharers,
    post_web_url,
    select_thread_roots,
)
from unhook.feed import create_client, fetch_feed_posts
from unhook.window import Window

EXPORT_VERSION = 1

ABOUT = (
    "Your Bluesky home timeline for one window, from unhook's bsky-export. "
    "posts: top-level posts, oldest first; reposts are merged into the "
    "original (reposted_by), a quoted post's text is inlined into the "
    "quoting post, and an author's self-thread is one post. links: every URL "
    "shared in the window, grouped by normalised URL, most shared first; "
    "'posts' lists the IDs of the posts that shared it, and kind is 'paper' "
    "or 'news' when the site makes that plain, else null. conversations: "
    "busy threads fetched in full, including replies from people the account "
    "does not follow; depth is how far below the root a reply sits. IDs (P#, "
    "L#, T#) are only valid within this file."
)


@dataclass
class ExportResult:
    """What a run collected, for the log."""

    window: Window
    fetched: int = 0
    limit: int = 0
    posts: list[DigestPost] = field(default_factory=list)
    links: list[SharedLink] = field(default_factory=list)
    threads: list[Thread] = field(default_factory=list)
    output_path: Path | None = None

    @property
    def limit_reached(self) -> bool:
        """Whether the fetch stopped at --limit, short of the window's start."""
        return bool(self.limit and self.posts and self.fetched >= self.limit)

    @property
    def covers_from(self) -> datetime:
        """Where the data starts: the window's start unless the limit cut it."""
        return self.posts[0].created_at if self.limit_reached else self.window.start

    def summary_lines(self) -> list[str]:
        lines = [
            f"Fetched {self.fetched:,} timeline items; collected "
            f"{len(self.posts)} posts, {len(self.links)} shared links "
            f"and {len(self.threads)} conversations"
        ]
        if self.limit_reached:
            lines.append(
                f"Reached the --limit of {self.limit:,}: the export starts at "
                f"{self.covers_from:%a %Y-%m-%d %H:%M} UTC, not at the window's "
                "start. Raise --limit to cover all of it."
            )
        return lines

    def to_dict(self) -> dict:
        posts_by_id = {post.id: post for post in self.posts}
        link_ids = {link.url: link.id for link in self.links}
        return {
            "about": ABOUT,
            "version": EXPORT_VERSION,
            "window": {
                "start": self.window.start.isoformat(),
                "end": self.window.end.isoformat(),
            },
            "covers_from": self.covers_from.isoformat(),
            "complete": not self.limit_reached,
            "posts": [_post(post, link_ids) for post in self.posts],
            "links": [_link(link, posts_by_id) for link in self.links],
            "conversations": [_thread(thread) for thread in self.threads],
        }


def export_bsky_week(
    output_path: Path | str,
    window: Window,
    limit: int = DEFAULT_LIMIT,
    min_replies: int = DEFAULT_MIN_REPLIES,
    max_threads: int = DEFAULT_MAX_THREADS,
    client: Client | None = None,
) -> ExportResult:
    """Fetch ``window`` of the timeline and write it to ``output_path``.

    Nothing is written when the window holds no posts.
    """
    client = client or create_client()
    items = fetch_feed_posts(
        limit=limit, since=window.start, until=window.end, client=client
    )
    result = ExportResult(
        window=window,
        fetched=len(items),
        limit=limit,
        posts=collect_posts(items, window),
    )
    if not result.posts:
        return result

    result.links = group_links(result.posts)
    roots = select_thread_roots(
        items, result.posts, window, min_replies=min_replies, max_threads=max_threads
    )
    result.threads = fetch_threads(client, roots, result.posts)

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(result.to_dict(), indent=1, ensure_ascii=False), encoding="utf-8"
    )
    result.output_path = output_path
    return result


def _person(person: Person) -> dict:
    return {"name": person.display_name.strip(), "handle": person.handle}


def _images(images: list[ImageRef]) -> list[dict]:
    return [
        {"url": image.url, "alt": image.alt, "video": image.is_video}
        for image in images
    ]


def _post(post: DigestPost, link_ids: dict[str, str]) -> dict:
    return {
        "id": post.id,
        "url": post.web_url,
        "author": _person(post.author),
        "created_at": post.created_at.isoformat(),
        "text": post.body,
        "likes": post.likes,
        "reposts": post.reposts,
        "replies": post.replies,
        "quotes": post.quotes,
        "reposted_by": [_person(person) for person in post.reposted_by],
        "links": [link_ids[card.url] for card in post.links if card.url in link_ids],
        "images": _images(post.images),
        "conversation": post.thread_id,
    }


def _link(link: SharedLink, posts_by_id: dict[str, DigestPost]) -> dict:
    return {
        "id": link.id,
        "url": link.url,
        "kind": link.kind,
        "title": link.title,
        "description": link.description,
        "shared_by": [_person(person) for person in link_sharers(link, posts_by_id)],
        "posts": link.post_ids,
    }


def _thread(thread: Thread) -> dict:
    return {
        "id": thread.id,
        "url": thread.web_url,
        "replies": thread.reply_count,
        "root_post": thread.root_post_id,
        "posts": [
            {
                "url": post_web_url(post.uri, post.author.handle),
                "author": _person(post.author),
                "created_at": post.created_at.isoformat(),
                "depth": post.depth,
                "likes": post.likes,
                "text": post.body,
                "images": _images(post.images),
            }
            for post in thread.posts
        ],
    }
