"""EPUB for the weekly Bluesky digest, one chapter per section."""

from __future__ import annotations

import hashlib
import mimetypes
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from html import escape
from pathlib import Path
from urllib.parse import urlsplit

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
# A paper's own blurb (often the start of its abstract), shortened.
MAX_DESCRIPTION_CHARS = 300

ImageHtml = Callable[[ImageRef], str]

CSS = """\
.meta { color: #555555; font-size: 0.85em; margin: 0.2em 0; }
.summary { font-style: italic; }
.link, .post { margin: 1em 0; }
.news li { margin: 0.5em 0; }
.reply { margin: 0.6em 0; }
""" + "".join(
    f".depth-{depth} {{ margin-left: {depth * 0.8:g}em; }}\n"
    for depth in range(1, MAX_INDENT_DEPTH + 1)
)


@dataclass
class LinkEntry:
    link: SharedLink
    # What the people who shared it think of it; empty if they didn't say.
    reaction: str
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
    papers: list[LinkEntry] = field(default_factory=list)
    research_posts: list[DigestPost] = field(default_factory=list)
    discussions: list[DiscussionEntry] = field(default_factory=list)
    workflow_posts: list[DigestPost] = field(default_factory=list)
    news: list[LinkEntry] = field(default_factory=list)
    # Set when the fetch limit stopped short of the window's start: the
    # time of the oldest post the digest saw.
    covers_from: datetime | None = None

    @property
    def title(self) -> str:
        start, end = self.window.start, self.window.end
        return f"Bluesky digest {start:%d %b} - {end:%d %b %Y}"

    def image_urls(self) -> list[str]:
        """Every image the EPUB shows, in reading order."""
        refs = [image for post in self.research_posts for image in post.images]
        refs += [
            image
            for discussion in self.discussions
            for entry in discussion.thread.posts
            for image in entry.images
        ]
        refs += [image for post in self.workflow_posts for image in post.images]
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
                "Papers and research",
                "research.xhtml",
                _research_html(digest.papers, digest.research_posts, image_html),
            ),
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
            ("In the news", "news.xhtml", _news_html(digest.news)),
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
        (len(digest.papers), "paper", "papers"),
        (len(digest.research_posts), "research post", "research posts"),
        (len(digest.discussions), "discussion", "discussions"),
        (len(digest.workflow_posts), "workflow post", "workflow posts"),
        (len(digest.news), "news article", "news articles"),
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
        parts.extend(_link_html(entry) for entry in cluster.links)
    return "".join(parts)


def _research_html(
    papers: list[LinkEntry], posts: list[DigestPost], image_html: ImageHtml
) -> str:
    if not papers and not posts:
        return ""
    parts = ["<h1>Papers and research</h1>"]
    parts.extend(_link_html(entry, with_description=True) for entry in papers)
    if posts:
        parts.append("<h2>Research posts</h2>")
        parts.extend(_post_html(post, image_html) for post in posts)
    return "".join(parts)


def _news_html(news: list[LinkEntry]) -> str:
    """One line per article: the reader wants to know of them, no more."""
    if not news:
        return ""
    items = []
    for entry in news:
        link = entry.link
        meta = " · ".join(
            part
            for part in (
                escape(_host(link.url)) if link.title else "",
                f"shared by {_names(entry.sharers)}" if entry.sharers else "",
            )
            if part
        )
        details = f' <span class="meta">{meta}</span>' if meta else ""
        reaction = f" {escape(entry.reaction)}" if entry.reaction else ""
        items.append(
            f'<li><a href="{escape(link.url)}">{escape(link.display_title)}</a>'
            f"{details}{reaction}</li>"
        )
    return f'<h1>In the news</h1><ul class="news">{"".join(items)}</ul>'


def _link_html(entry: LinkEntry, with_description: bool = False) -> str:
    link = entry.link
    source = (
        f' <span class="meta">{escape(_host(link.url))}</span>' if link.title else ""
    )
    parts = [
        '<div class="link">'
        f'<p><strong><a href="{escape(link.url)}">'
        f"{escape(link.display_title)}</a></strong>{source}</p>"
    ]
    if with_description and link.description:
        parts.append(
            f'<p class="meta">{escape(_clip(link.description, MAX_DESCRIPTION_CHARS))}'
            "</p>"
        )
    if entry.reaction:
        parts.append(f"<p>{escape(entry.reaction)}</p>")
    if entry.sharers:
        parts.append(f'<p class="meta">Shared by {_names(entry.sharers)}</p>')
    parts.append("</div>")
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
    return f"<h1>{escape(title)}</h1>" + "".join(
        _post_html(post, image_html) for post in posts
    )


def _post_html(post: DigestPost, image_html: ImageHtml) -> str:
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
    return (
        '<div class="post">'
        f'<p class="meta">{meta}</p>{reposted}'
        f"{_sanitize_content(post.body)}"
        f"{''.join(image_html(image) for image in post.images)}"
        f"{open_link}</div><hr />"
    )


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


def _host(url: str) -> str:
    return (urlsplit(url).hostname or "").removeprefix("www.")


def _clip(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else f"{text[: limit - 3].rstrip()}..."


__all__ = [
    "ClusterEntry",
    "Digest",
    "DigestEpubBuilder",
    "DiscussionEntry",
    "LinkEntry",
]
