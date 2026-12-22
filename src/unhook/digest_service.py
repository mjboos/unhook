"""Weekly Bluesky digest: collect, one model call, EPUB.

``export_bsky_digest`` fetches the window's timeline, gathers posts, shared
links and conversations, asks the model to cluster and summarise them in a
single call, and builds a sectioned EPUB from the answer.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from atproto import Client

from unhook.digest_collect import (
    DEFAULT_LIMIT,
    DEFAULT_MAX_THREADS,
    DEFAULT_MIN_REPLIES,
    DigestPost,
    Person,
    SharedLink,
    Thread,
    collect_posts,
    fetch_threads,
    group_links,
    link_sharers,
    select_thread_roots,
)
from unhook.digest_epub import (
    ClusterEntry,
    Digest,
    DigestEpubBuilder,
    DiscussionEntry,
    LinkEntry,
)
from unhook.digest_llm import (
    DigestPlan,
    Summarizer,
    TokenUsage,
    build_prompt,
    clean_plan,
)
from unhook.epub_service import download_images
from unhook.feed import create_client, fetch_feed_posts
from unhook.gmail_epub_service import MAX_EPUB_BYTES
from unhook.window import Window

logger = logging.getLogger(__name__)

# A meme must have more likes than this share of the week's posts: the
# model judges what is funny, the timeline judges what landed.
MEME_LIKES_QUANTILE = 0.75
MAX_MEMES = 20


@dataclass
class DigestResult:
    """What a run collected and produced, for the log and ``--report-json``."""

    window: Window
    fetched: int = 0
    limit: int = 0
    posts: list[DigestPost] = field(default_factory=list)
    links: list[SharedLink] = field(default_factory=list)
    threads: list[Thread] = field(default_factory=list)
    plan: DigestPlan | None = None
    model: str | None = None
    usage: TokenUsage | None = None
    output_path: Path | None = None
    prompt_path: Path | None = None

    @property
    def limit_reached(self) -> bool:
        """Whether the fetch stopped at --limit, short of the window's start."""
        return bool(self.limit and self.posts and self.fetched >= self.limit)

    def summary_lines(self) -> list[str]:
        lines = [
            f"Fetched {self.fetched:,} timeline items; collected "
            f"{len(self.posts)} posts, {len(self.links)} shared links "
            f"and {len(self.threads)} conversations"
        ]
        if self.limit_reached:
            lines.append(
                f"Reached the --limit of {self.limit:,}: the start of the "
                "window may be missing. Raise --limit to cover all of it."
            )
        if self.usage is not None:
            lines.append(
                f"{self.model}: {self.usage.prompt_tokens:,} prompt tokens, "
                f"{self.usage.output_tokens:,} output tokens, "
                f"{self.usage.thinking_tokens:,} thinking tokens"
            )
        if self.plan is not None:
            lines.append(
                f"Digest: {len(self.plan.clusters)} topics, "
                f"{sum(len(c.links) for c in self.plan.clusters)} links, "
                f"{len(self.plan.discussions)} discussions, "
                f"{len(self.plan.workflow_post_ids)} workflow posts, "
                f"{len(self.plan.meme_post_ids)} memes"
            )
        return lines

    def to_dict(self) -> dict:
        """The plan plus an index of what its IDs refer to, for prompt tuning."""
        return {
            "window": {
                "start": self.window.start.isoformat(),
                "end": self.window.end.isoformat(),
            },
            "model": self.model,
            "usage": vars(self.usage) if self.usage else None,
            "plan": self.plan.model_dump() if self.plan else None,
            "posts": {
                post.id: {
                    "author": post.author.handle,
                    "url": post.web_url,
                    "created_at": post.created_at.isoformat(),
                    "likes": post.likes,
                    "replies": post.replies,
                    "text": post.body[:280],
                }
                for post in self.posts
            },
            "links": {
                link.id: {"url": link.url, "title": link.title, "posts": link.post_ids}
                for link in self.links
            },
            "threads": {
                thread.id: {
                    "url": thread.web_url,
                    "replies": thread.reply_count,
                    "root_post": thread.root_post_id,
                }
                for thread in self.threads
            },
        }


async def export_bsky_digest(
    output_dir: Path | str,
    window: Window,
    summarizer: Summarizer | None,
    limit: int = DEFAULT_LIMIT,
    file_prefix: str = "bluesky-digest",
    min_replies: int = DEFAULT_MIN_REPLIES,
    max_threads: int = DEFAULT_MAX_THREADS,
    client: Client | None = None,
) -> DigestResult:
    """Build the digest EPUB for ``window``.

    With ``summarizer`` set to ``None`` this is a dry run: the prompt is
    written next to where the EPUB would go and no model is called.
    """
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    client = client or create_client()
    items = fetch_feed_posts(
        limit=limit, since=window.start, until=window.end, client=client
    )
    result = DigestResult(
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
    prompt = build_prompt(result.posts, result.links, result.threads, window)

    if summarizer is None:
        result.prompt_path = output_dir / f"{file_prefix}-prompt.txt"
        result.prompt_path.write_text(prompt, encoding="utf-8")
        return result

    summary = summarizer.summarize(prompt)
    result.model = summary.model
    result.usage = summary.usage
    result.plan = clean_plan(summary.plan, result.posts, result.links, result.threads)

    digest = assemble_digest(
        result.plan,
        result.posts,
        result.links,
        result.threads,
        window,
        covers_from=result.posts[0].created_at if result.limit_reached else None,
    )
    result.plan.meme_post_ids = [post.id for post in digest.memes]
    image_urls = digest.image_urls()
    images = await download_images(image_urls) if image_urls else {}

    timestamp = datetime.now().strftime("%Y%m%d%H%M%S")
    output_path = output_dir / f"{file_prefix}-{timestamp}.epub"
    builder = DigestEpubBuilder()
    builder.build(digest, images, output_path)

    size = output_path.stat().st_size
    if size > MAX_EPUB_BYTES:
        logger.warning(
            "EPUB is %.1f MB, over the %.1f MB email limit; rebuilding without images",
            size / 1e6,
            MAX_EPUB_BYTES / 1e6,
        )
        builder.build(digest, images, output_path, include_images=False)

    result.output_path = output_path
    return result


def assemble_digest(
    plan: DigestPlan,
    posts: list[DigestPost],
    links: list[SharedLink],
    threads: list[Thread],
    window: Window,
    covers_from: datetime | None = None,
) -> Digest:
    """Resolve a cleaned plan's IDs into the content the EPUB shows.

    ``covers_from`` marks a digest whose fetch stopped short of the window's
    start, at the time of the oldest post it saw.
    """
    posts_by_id = {post.id: post for post in posts}
    links_by_id = {link.id: link for link in links}
    threads_by_id = {thread.id: thread for thread in threads}

    clusters = [
        ClusterEntry(
            title=cluster.title,
            summary=cluster.summary,
            voices=_authors(posts_by_id[i] for i in cluster.post_ids),
            links=[
                LinkEntry(
                    link=links_by_id[pick.link_id],
                    summary=pick.summary,
                    sentiment=pick.sentiment,
                    sharers=link_sharers(links_by_id[pick.link_id], posts_by_id),
                )
                for pick in cluster.links
            ],
        )
        for cluster in plan.clusters
    ]
    discussions = [
        DiscussionEntry(
            thread=threads_by_id[pick.thread_id], title=pick.title, summary=pick.summary
        )
        for pick in plan.discussions
    ]
    workflow_posts = sorted(
        (posts_by_id[i] for i in plan.workflow_post_ids),
        key=lambda post: post.created_at,
    )
    memes = popular_memes([posts_by_id[i] for i in plan.meme_post_ids], posts)

    return Digest(
        window=window,
        clusters=clusters,
        discussions=discussions,
        workflow_posts=workflow_posts,
        memes=memes,
        covers_from=covers_from,
    )


def popular_memes(
    candidates: list[DigestPost], all_posts: list[DigestPost]
) -> list[DigestPost]:
    """Keep the model's meme picks that were also liked, most-liked first."""
    if not candidates:
        return []
    likes = sorted(post.likes for post in all_posts)
    threshold = likes[int(MEME_LIKES_QUANTILE * (len(likes) - 1))]
    popular = [post for post in candidates if post.likes >= threshold]
    return sorted(popular, key=lambda post: post.likes, reverse=True)[:MAX_MEMES]


def _authors(posts) -> list[Person]:
    authors: list[Person] = []
    for post in posts:
        if post.author not in authors:
            authors.append(post.author)
    return authors


__all__ = [
    "DigestResult",
    "assemble_digest",
    "export_bsky_digest",
    "popular_memes",
]
