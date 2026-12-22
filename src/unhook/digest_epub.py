"""EPUB for the weekly Bluesky digest, one chapter per section."""

from __future__ import annotations

import hashlib
import mimetypes
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from html import escape
from pathlib import Path

from ebooklib import epub

from unhook.digest_collect import (
    DigestPost,
    ImageRef,
    Person,
    SharedLink,
    Thread,
)
from unhook.epub_builder import _sanitize_content
from unhook.window import Window

# Replies deeper than this are drawn at this indent, to keep lines readable
# on a small screen.
MAX_INDENT_DEPTH = 5
MAX_VOICES = 8

ImageHtml = Callable[[ImageRef], str]

CSS = """\
.meta { color: #555555; font-size: 0.85em; margin: 0.2em 0; }
.summary { font-style: italic; }
.link, .post { margin: 1em 0; }
.reply { margin: 0.6em 0; }
""" + "".join(
    f".depth-{depth} {{ margin-left: {depth * 0.8:g}em; }}\n"
    for depth in range(1, MAX_INDENT_DEPTH + 1)
)


@dataclass
class LinkEntry:
    link: SharedLink
    summary: str
    sentiment: str
    sharers: list[Person]


@dataclass
class ClusterEntry:
    title: str
    summary: str
    voices: list[Person]
    links: list[LinkEntry] = field(default_factory=list)


@dataclass
class DiscussionEntry:
    thread: Thread
    title: str
    summary: str


@dataclass
class Digest:
    window: Window
    clusters: list[ClusterEntry] = field(default_factory=list)
    discussions: list[DiscussionEntry] = field(default_factory=list)
    workflow_posts: list[DigestPost] = field(default_factory=list)
    memes: list[DigestPost] = field(default_factory=list)
    # Set when the fetch limit stopped short of the window's start: the
    # time of the oldest post the digest saw.
    covers_from: datetime | None = None

    @property
    def title(self) -> str:
        start, end = self.window.start, self.window.end
        return f"Bluesky digest {start:%d %b} - {end:%d %b %Y}"

    def image_urls(self) -> list[str]:
        """Every image the EPUB shows, in reading order."""
        refs = [
            image
            for discussion in self.discussions
            for entry in discussion.thread.posts
            for image in entry.images
        ]
        refs += [image for post in self.workflow_posts for image in post.images]
        refs += [image for post in self.memes for image in post.images]
        return list(dict.fromkeys(ref.url for ref in refs))


class DigestEpubBuilder:
    def build(
        self,
        digest: Digest,
        images: dict[str, tuple[bytes, str]],
        output_path: Path,
        include_images: bool = True,
    ) -> Path:
        book = epub.EpubBook()
        book.set_identifier(f"unhook-bsky-digest-{digest.window.end:%Y%m%d%H%M}")
        book.set_title(digest.title)
        book.set_language("en")

        style = epub.EpubItem(
            uid="style",
            file_name="style/digest.css",
            media_type="text/css",
            content=CSS,
        )
        book.add_item(style)

        image_files: dict[str, str] = {}

        def image_html(ref: ImageRef) -> str:
            entry = images.get(ref.url) if include_images else None
            if entry is None:
                return ""
            file_name = image_files.get(ref.url)
            if file_name is None:
                content, media_type = entry
                digest_name = hashlib.sha1(ref.url.encode()).hexdigest()[:16]
                extension = mimetypes.guess_extension(media_type) or ".img"
                file_name = f"images/{digest_name}{extension}"
                book.add_item(
                    epub.EpubItem(
                        uid=file_name,
                        file_name=file_name,
                        media_type=media_type,
                        content=content,
                    )
                )
                image_files[ref.url] = file_name
            alt = escape(ref.alt or ("Video thumbnail" if ref.is_video else "Image"))
            label = '<p class="meta">Video</p>' if ref.is_video else ""
            return f'<p><img src="{file_name}" alt="{alt}" /></p>{label}'

        sections = [
            ("Overview", "overview.xhtml", _overview_html(digest)),
            ("Topics", "topics.xhtml", _topics_html(digest.clusters)),
            (
                "Discussions",
                "discussions.xhtml",
                _discussions_html(digest.discussions, image_html),
            ),
            (
                "AI/ML workflows",
                "workflows.xhtml",
                _posts_html("AI/ML workflows", digest.workflow_posts, image_html),
            ),
            ("Memes", "memes.xhtml", _posts_html("Memes", digest.memes, image_html)),
        ]

        chapters = []
        for title, file_name, html in sections:
            if not html:
                continue
            chapter = epub.EpubHtml(title=title, file_name=file_name, lang="en")
            chapter.content = html
            chapter.add_item(style)
            book.add_item(chapter)
            chapters.append(chapter)

        book.toc = chapters
        book.spine = ["nav", *chapters]
        book.add_item(epub.EpubNcx())
        book.add_item(epub.EpubNav())
        epub.write_epub(str(output_path), book)
        return output_path


def _overview_html(digest: Digest) -> str:
    counts = [
        (len(digest.clusters), "topic", "topics"),
        (sum(len(c.links) for c in digest.clusters), "link", "links"),
        (len(digest.discussions), "discussion", "discussions"),
        (len(digest.workflow_posts), "workflow post", "workflow posts"),
        (len(digest.memes), "meme", "memes"),
    ]
    items = "".join(
        f"<li>{count} {singular if count == 1 else plural}</li>"
        for count, singular, plural in counts
    )
    start = digest.covers_from or digest.window.start
    coverage = (
        f"Your timeline from {start:%a %d %b %H:%M} to "
        f"{digest.window.end:%a %d %b %Y %H:%M} UTC."
    )
    if digest.covers_from:
        coverage += (
            " The fetch limit was reached before the start of the week, "
            f"{digest.window.start:%a %d %b %H:%M}."
        )
    return (
        f'<h1>{escape(digest.title)}</h1><p class="meta">{coverage}</p><ul>{items}</ul>'
    )


def _topics_html(clusters: list[ClusterEntry]) -> str:
    if not clusters:
        return ""
    parts = ["<h1>Topics</h1>"]
    for cluster in clusters:
        parts.append(f"<h2>{escape(cluster.title)}</h2>")
        parts.append(f"<p>{escape(cluster.summary)}</p>")
        if cluster.voices:
            parts.append(f'<p class="meta">From {_names(cluster.voices)}</p>')
        for entry in cluster.links:
            link = entry.link
            parts.append(
                '<div class="link">'
                f'<p><strong><a href="{escape(link.url)}">'
                f"{escape(link.display_title)}</a></strong></p>"
                f"<p>{escape(entry.summary)}</p>"
                f"<p><em>Reactions:</em> {escape(entry.sentiment)}</p>"
                f'<p class="meta">Shared by {_names(entry.sharers)}</p>'
                "</div>"
            )
    return "".join(parts)


def _discussions_html(discussions: list[DiscussionEntry], image_html: ImageHtml) -> str:
    if not discussions:
        return ""
    parts = ["<h1>Discussions</h1>"]
    for discussion in discussions:
        thread = discussion.thread
        heading = discussion.title or f"Started by {thread.root.author.name}"
        parts.append(f"<h2>{escape(heading)}</h2>")
        parts.append(f'<p class="summary">{escape(discussion.summary)}</p>')
        parts.append(
            f'<p class="meta">{thread.reply_count} replies · '
            f'<a href="{escape(thread.web_url)}">Open on Bluesky</a></p>'
        )
        for entry in thread.posts:
            depth = min(entry.depth, MAX_INDENT_DEPTH)
            css_class = f"reply depth-{depth}" if depth else "reply"
            parts.append(
                f'<div class="{css_class}">'
                f'<p class="meta"><strong>{escape(entry.author.name)}</strong> · '
                f"{_when(entry.created_at)} · {entry.likes} likes</p>"
                f"{_sanitize_content(entry.body)}"
                f"{''.join(image_html(image) for image in entry.images)}"
                "</div>"
            )
        parts.append("<hr />")
    return "".join(parts)


def _posts_html(title: str, posts: list[DigestPost], image_html: ImageHtml) -> str:
    if not posts:
        return ""
    parts = [f"<h1>{escape(title)}</h1>"]
    for post in posts:
        meta = (
            f"<strong>{escape(post.author.label)}</strong> · "
            f"{_when(post.created_at)} · "
            f"{post.likes} likes"
        )
        reposted = (
            f'<p class="meta">Reposted by {_names(post.reposted_by)}</p>'
            if post.reposted_by
            else ""
        )
        open_link = (
            f'<p class="meta"><a href="{escape(post.web_url)}">Open on Bluesky</a></p>'
            if post.web_url
            else ""
        )
        parts.append(
            '<div class="post">'
            f'<p class="meta">{meta}</p>{reposted}'
            f"{_sanitize_content(post.body)}"
            f"{''.join(image_html(image) for image in post.images)}"
            f"{open_link}</div><hr />"
        )
    return "".join(parts)


def _names(people: list[Person]) -> str:
    names = [escape(person.name) for person in people[:MAX_VOICES]]
    extra = len(people) - MAX_VOICES
    if extra > 0:
        names.append(f"{extra} more")
    if len(names) <= 1:
        return "".join(names)
    return f"{', '.join(names[:-1])} and {names[-1]}"


def _when(moment: datetime) -> str:
    return f"{moment:%a %d %b %H:%M}"


__all__ = [
    "ClusterEntry",
    "Digest",
    "DigestEpubBuilder",
    "DiscussionEntry",
    "LinkEntry",
]
