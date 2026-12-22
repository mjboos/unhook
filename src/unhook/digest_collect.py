"""Turn a window of Bluesky timeline items into citable digest inputs.

Everything the digest presents as fact is gathered here, from the API
data: who wrote what, who shared which link, and the words of each
conversation. Each post, link and thread gets a short ID (``P12``, ``L3``,
``T2``). The model only refers to those IDs and never reproduces the
content, so it cannot misquote anyone or credit a link to the wrong person.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from atproto import Client

from unhook.constants import BSKY_LINK_FACET, get_type_field
from unhook.feed import find_self_threads, parse_timestamp
from unhook.post_content import _extract_record_view, map_posts_to_content
from unhook.window import Window

logger = logging.getLogger(__name__)

# Links that are not reading material: Bluesky itself, and the GIF services
# behind Bluesky's GIF picker (a GIF arrives as a link card to Tenor).
IGNORED_LINK_HOSTS = frozenset(
    {"bsky.app", "go.bsky.app", "tenor.com", "media.tenor.com", "giphy.com"}
)
# Query parameters that say who shared a link or where it was clicked, not
# what it points to. Left in, they split shares of one page into several.
TRACKING_PARAMS = frozenset(
    {
        "_gl",
        "cmp",  # The Guardian
        "dclid",
        "fbclid",
        "gbraid",
        "gclid",
        "igshid",
        "mc_cid",
        "mc_eid",
        "msclkid",
        "ref",
        "ref_src",
        "si",
        "smid",  # The New York Times
        "srsltid",  # Google
        "wbraid",
    }
)
# Substack share links carry the sharer's referral code, on its own domains
# and on publications' custom ones alike, whose posts all live under /p/.
SUBSTACK_SHARE_PARAMS = frozenset({"r", "showwelcomeonshare", "triedredirect"})
_SUBSTACK_APP_PATH = re.compile(r"^/pub/(?P<publication>[\w-]+)(?P<post>/p/.+)$")
# GitHub's card text for repositories that have no description of their own.
_GITHUB_BOILERPLATE = re.compile(
    r"^Contribute to \S+ development by creating an account on GitHub\.?$"
)

# What kind of page a link is, told to the model and used to keep news
# coverage in the digest's one-line news list. Hosts match with subdomains.
NEWS_HOSTS = frozenset(
    {
        "404media.co",
        "apnews.com",
        "arstechnica.com",
        "axios.com",
        "bbc.co.uk",
        "bbc.com",
        "bloomberg.com",
        "businessinsider.com",
        "cnbc.com",
        "cnn.com",
        "derstandard.at",
        "economist.com",
        "faz.net",
        "fortune.com",
        "ft.com",
        "latimes.com",
        "nbcnews.com",
        "newyorker.com",
        "npr.org",
        "nytimes.com",
        "politico.com",
        "reuters.com",
        "semafor.com",
        "slate.com",
        "spiegel.de",
        "statnews.com",
        "sueddeutsche.de",
        "techcrunch.com",
        "technologyreview.com",
        "theatlantic.com",
        "thebookseller.com",
        "theguardian.com",
        "theinformation.com",
        "theregister.com",
        "thetimes.com",
        "theverge.com",
        "time.com",
        "vanityfair.com",
        "vox.com",
        "washingtonpost.com",
        "wired.com",
        "wsj.com",
        "zeit.de",
    }
)
PAPER_HOSTS = frozenset(
    {
        "academic.oup.com",
        "aclanthology.org",
        "alphaxiv.org",
        "arxiv.org",
        "biorxiv.org",
        "cell.com",
        "dl.acm.org",
        "doi.org",
        "elifesciences.org",
        "frontiersin.org",
        "hal.science",
        "ieeexplore.ieee.org",
        "jmlr.org",
        "journals.plos.org",
        "journals.sagepub.com",
        "jstor.org",
        "link.springer.com",
        "medrxiv.org",
        "neurips.cc",
        "onlinelibrary.wiley.com",
        "openreview.net",
        "osf.io",
        "papers.ssrn.com",
        "pnas.org",
        "proceedings.mlr.press",
        "psyarxiv.com",
        "pubmed.ncbi.nlm.nih.gov",
        "royalsocietypublishing.org",
        "sciencedirect.com",
        "ssrn.com",
        "tandfonline.com",
        "zenodo.org",
    }
)
# Hosts that publish both, told apart by path: journals' news sections, and
# papers on sites that are mostly something else.
_KIND_PATHS = (
    ("science.org", "/content/article/", "news"),
    ("nature.com", "/articles/d41586-", "news"),
    ("science.org", "/doi/", "paper"),
    ("nature.com", "/articles/s", "paper"),
    ("nber.org", "/papers/", "paper"),
    ("ncbi.nlm.nih.gov", "/pmc/", "paper"),
)

# arXiv papers get shared as /abs/, /pdf/ and versioned links to the same paper.
_ARXIV_PATH = re.compile(r"^/(?:abs|pdf)/(?P<id>.+?)(?:v\d+)?(?:\.pdf)?$")

# A safety cap rather than a target: fetching stops at the start of the
# window anyway. A busy timeline measured 2,000 items in 4.5 days, so a week
# can run to 3,000-5,000; the API serves 100 per request.
DEFAULT_LIMIT = 10_000
# A post needs this many replies before its conversation is fetched in full.
DEFAULT_MIN_REPLIES = 5
DEFAULT_MAX_THREADS = 25

# Replies to read below each conversation root. The API returns the tree
# depth-first; the cap keeps a viral pile-on from eating the prompt.
THREAD_DEPTH = 6
MAX_THREAD_POSTS = 40


@dataclass(frozen=True)
class Person:
    handle: str
    display_name: str = ""

    @property
    def name(self) -> str:
        """Display name when set, else ``@handle``."""
        return self.display_name.strip() or f"@{self.handle}"

    @property
    def label(self) -> str:
        """``Name (@handle)``, or just ``@handle`` when there is no name."""
        name = self.display_name.strip()
        return f"{name} (@{self.handle})" if name else f"@{self.handle}"


@dataclass
class ImageRef:
    url: str
    alt: str = ""
    is_video: bool = False


@dataclass
class LinkCard:
    url: str
    title: str = ""
    description: str = ""


@dataclass
class DigestPost:
    """A top-level post (or a whole self-thread) from the timeline."""

    id: str
    uri: str
    author: Person
    created_at: datetime
    body: str
    likes: int = 0
    reposts: int = 0
    replies: int = 0
    quotes: int = 0
    links: list[LinkCard] = field(default_factory=list)
    images: list[ImageRef] = field(default_factory=list)
    reposted_by: list[Person] = field(default_factory=list)
    thread_id: str | None = None

    @property
    def web_url(self) -> str:
        return post_web_url(self.uri, self.author.handle)


@dataclass
class ThreadPost:
    """One post in a fetched conversation, ``depth`` levels below its root."""

    uri: str
    author: Person
    created_at: datetime
    body: str
    likes: int
    depth: int
    images: list[ImageRef] = field(default_factory=list)


@dataclass
class Thread:
    id: str
    root_uri: str
    reply_count: int
    posts: list[ThreadPost]
    root_post_id: str | None = None

    @property
    def root(self) -> ThreadPost:
        return self.posts[0]

    @property
    def web_url(self) -> str:
        return post_web_url(self.root_uri, self.root.author.handle)


@dataclass
class SharedLink:
    """One URL and every timeline post that shared it."""

    id: str
    url: str
    title: str = ""
    description: str = ""
    post_ids: list[str] = field(default_factory=list)

    @property
    def kind(self) -> str | None:
        """``"paper"``, ``"news"``, or ``None`` when the site doesn't say."""
        return link_kind(self.url)

    @property
    def display_title(self) -> str:
        if self.title:
            return self.title
        short = self.url.removeprefix("https://")
        return short if len(short) <= 80 else f"{short[:77]}..."


def link_kind(url: str) -> str | None:
    """Whether ``url`` is a paper or news coverage, judged by its site."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower().removeprefix("www.")
    for kind_host, prefix, kind in _KIND_PATHS:
        if _on_host(host, {kind_host}) and parts.path.startswith(prefix):
            return kind
    if _on_host(host, NEWS_HOSTS):
        return "news"
    if _on_host(host, PAPER_HOSTS):
        return "paper"
    return None


def _on_host(host: str, hosts: set[str] | frozenset[str]) -> bool:
    return any(host == known or host.endswith(f".{known}") for known in hosts)


def normalize_url(url: object) -> str | None:
    """Return a canonical form of a shared URL, so that shares group together.

    Returns ``None`` for links that are not reading material (Bluesky's own
    pages, GIFs) or that are not web URLs at all.
    """
    if not isinstance(url, str):
        return None
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return None
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        return None

    host = parts.hostname.lower().removeprefix("www.")
    if host in IGNORED_LINK_HOSTS:
        return None

    path = parts.path.rstrip("/")
    if host == "arxiv.org" and (match := _ARXIV_PATH.match(path)):
        path = f"/abs/{match['id']}"
    if host == "open.substack.com" and (match := _SUBSTACK_APP_PATH.match(path)):
        host, path = f"{match['publication']}.substack.com", match["post"]

    dropped = TRACKING_PARAMS
    if path.startswith("/p/"):
        dropped = dropped | SUBSTACK_SHARE_PARAMS
    query = urlencode(
        [
            (key, value)
            for key, value in parse_qsl(parts.query, keep_blank_values=True)
            if not key.lower().startswith("utm_") and key.lower() not in dropped
        ]
    )
    return urlunsplit(("https", host, path, query, ""))


def post_web_url(uri: str, handle: str) -> str:
    """Turn an ``at://`` post URI into its bsky.app address."""
    match = re.match(r"^at://[^/]+/app\.bsky\.feed\.post/([^/#]+)", uri or "")
    if not match:
        return ""
    return f"https://bsky.app/profile/{handle}/post/{match.group(1)}"


def collect_posts(feed_items: list[dict], window: Window) -> list[DigestPost]:
    """Return the window's top-level posts, with IDs ``P1``, ``P2``, ...

    Reposts of the same post are merged, with every reposter recorded. A
    self-thread is merged into its root post. Replies to other people are
    left out here; conversations are fetched whole by ``fetch_threads``.
    """
    items_by_uri: dict[str, dict] = {}
    reposters: dict[str, list[Person]] = {}
    for item in feed_items:
        uri = (item.get("post") or {}).get("uri")
        if not uri:
            continue
        items_by_uri.setdefault(uri, item)
        reposter = _reposter(item)
        if reposter and reposter not in reposters.setdefault(uri, []):
            reposters[uri].append(reposter)

    continuations: dict[str, list[dict]] = {}
    continuation_uris: set[str] = set()
    for chain in find_self_threads(list(items_by_uri.values())):
        root_uri = chain[0]["post"]["uri"]
        continuations[root_uri] = [entry["post"] for entry in chain[1:]]
        continuation_uris.update(entry["post"]["uri"] for entry in chain[1:])

    posts: list[DigestPost] = []
    for uri, item in items_by_uri.items():
        post_data = item["post"]
        record = post_data.get("record") or {}
        if uri in continuation_uris or record.get("reply") is not None:
            continue
        created = record.get("created_at")
        if not created or not window.contains(parse_timestamp(created)):
            continue

        post = _make_post(post_data)
        post.reposted_by = reposters.get(uri, [])
        for part in continuations.get(uri, []):
            _append_continuation(post, part)
        if post.body or post.links or post.images:
            posts.append(post)

    posts.sort(key=lambda post: post.created_at)
    for index, post in enumerate(posts, start=1):
        post.id = f"P{index}"
    return posts


def group_links(posts: list[DigestPost]) -> list[SharedLink]:
    """Group posts by the URLs they share, most-shared first (``L1``, ...)."""
    by_url: dict[str, SharedLink] = {}
    for post in posts:
        for card in post.links:
            link = by_url.setdefault(card.url, SharedLink(id="", url=card.url))
            if card.title and not link.title:
                link.title = card.title
                link.description = card.description
            if post.id not in link.post_ids:
                link.post_ids.append(post.id)

    links = sorted(by_url.values(), key=lambda link: -len(link.post_ids))
    for index, link in enumerate(links, start=1):
        link.id = f"L{index}"
    return links


def link_sharers(link: SharedLink, posts_by_id: dict[str, DigestPost]) -> list[Person]:
    """Everyone who shared ``link``: the posts' authors, then their reposters."""
    sharers: list[Person] = []
    for post_id in link.post_ids:
        post = posts_by_id.get(post_id)
        if post is None:
            continue
        for person in [post.author, *post.reposted_by]:
            if person not in sharers:
                sharers.append(person)
    return sharers


def select_thread_roots(
    feed_items: list[dict],
    posts: list[DigestPost],
    window: Window,
    min_replies: int,
    max_threads: int,
) -> list[str]:
    """Pick the conversations worth fetching in full.

    Candidates are window posts with at least ``min_replies`` replies, plus
    the roots of conversations that people you follow replied in. The
    latter rank first, by how many of them joined in: a conversation inside
    your own network is a better bet than a stranger's viral post.
    """
    reply_counts: dict[str, int] = {}
    network_repliers: dict[str, set[str]] = {}

    for post in posts:
        if post.replies >= min_replies:
            reply_counts[post.uri] = post.replies

    for item in feed_items:
        reply = item.get("reply")
        root = reply.get("root") if isinstance(reply, dict) else None
        if not isinstance(root, dict) or not root.get("uri"):
            continue
        created = (root.get("record") or {}).get("created_at")
        if not created or not window.contains(parse_timestamp(created)):
            continue
        replies = int(root.get("reply_count") or 0)
        if replies < min_replies:
            continue
        reply_counts[root["uri"]] = max(reply_counts.get(root["uri"], 0), replies)
        replier = ((item.get("post") or {}).get("author") or {}).get("handle")
        if replier:
            network_repliers.setdefault(root["uri"], set()).add(replier)

    ranked = sorted(
        reply_counts,
        key=lambda uri: (len(network_repliers.get(uri, ())), reply_counts[uri]),
        reverse=True,
    )
    return ranked[:max_threads]


def fetch_threads(
    client: Client,
    root_uris: list[str],
    posts: list[DigestPost],
    max_posts: int = MAX_THREAD_POSTS,
) -> list[Thread]:
    """Fetch each conversation in full, with IDs ``T1``, ``T2``, ...

    A post that roots a fetched conversation has its ``thread_id`` set, so
    the model can see that the conversation is available.
    """
    posts_by_uri = {post.uri: post for post in posts}
    threads: list[Thread] = []
    for uri in root_uris:
        try:
            response = client.get_post_thread(
                uri=uri, depth=THREAD_DEPTH, parent_height=0
            )
        except Exception as exc:  # deleted, blocked, or a transient API error
            logger.warning("Could not fetch thread %s: %s", uri, exc)
            continue

        node = response.model_dump().get("thread")
        thread_posts = flatten_thread(node, max_posts=max_posts)
        if len(thread_posts) < 2:
            continue

        root_post = posts_by_uri.get(uri)
        thread = Thread(
            id=f"T{len(threads) + 1}",
            root_uri=uri,
            reply_count=int((node.get("post") or {}).get("reply_count") or 0),
            posts=thread_posts,
            root_post_id=root_post.id if root_post else None,
        )
        if root_post:
            root_post.thread_id = thread.id
        threads.append(thread)
    return threads


def flatten_thread(node: dict | None, max_posts: int) -> list[ThreadPost]:
    """Flatten a thread tree depth-first, root first.

    Among sibling replies, the original poster's come first (usually the
    continuation of their argument), then the most-liked. Deleted and
    blocked replies are skipped along with everything below them.
    """
    flattened: list[ThreadPost] = []
    if not _is_thread_node(node):
        return flattened
    op_handle = ((node["post"].get("author")) or {}).get("handle")

    def sort_key(reply: dict) -> tuple:
        post_data = reply["post"]
        handle = (post_data.get("author") or {}).get("handle")
        created = (post_data.get("record") or {}).get("created_at") or ""
        return (handle != op_handle, -int(post_data.get("like_count") or 0), created)

    def visit(current: dict, depth: int) -> None:
        if len(flattened) >= max_posts:
            return
        post_data = current["post"]
        author, created_at, body = _basics(post_data)
        flattened.append(
            ThreadPost(
                uri=post_data.get("uri") or "",
                author=author,
                created_at=created_at,
                body=body,
                likes=int(post_data.get("like_count") or 0),
                depth=depth,
                images=_images(post_data.get("embed")),
            )
        )
        replies = [
            reply for reply in current.get("replies") or [] if _is_thread_node(reply)
        ]
        for reply in sorted(replies, key=sort_key):
            visit(reply, depth + 1)

    visit(node, 0)
    return flattened


def _is_thread_node(node: object) -> bool:
    return isinstance(node, dict) and isinstance(node.get("post"), dict)


def _make_post(post_data: dict) -> DigestPost:
    author, created_at, body = _basics(post_data)
    return DigestPost(
        id="",
        uri=post_data["uri"],
        author=author,
        created_at=created_at,
        body=body,
        likes=int(post_data.get("like_count") or 0),
        reposts=int(post_data.get("repost_count") or 0),
        replies=int(post_data.get("reply_count") or 0),
        quotes=int(post_data.get("quote_count") or 0),
        links=_link_cards(post_data),
        images=_images(post_data.get("embed")),
    )


def _append_continuation(post: DigestPost, part: dict) -> None:
    _, _, body = _basics(part)
    if body:
        post.body = f"{post.body}\n\n{body}" if post.body else body
    known = {card.url for card in post.links}
    post.links.extend(card for card in _link_cards(part) if card.url not in known)
    post.images.extend(_images(part.get("embed")))


def _basics(post_data: dict) -> tuple[Person, datetime, str]:
    """Author, creation time and markdown body (links and quote inlined)."""
    author = post_data.get("author") or {}
    person = Person(
        handle=author.get("handle") or author.get("did") or "unknown",
        display_name=author.get("display_name") or "",
    )
    content = map_posts_to_content([{"post": post_data}])[0]
    return person, content.published, content.body


def _reposter(item: dict) -> Person | None:
    reason = item.get("reason")
    if not isinstance(reason, dict) or "reasonRepost" not in get_type_field(reason):
        return None
    by = reason.get("by")
    if not isinstance(by, dict) or not (by.get("handle") or by.get("did")):
        return None
    return Person(
        handle=by.get("handle") or by["did"], display_name=by.get("display_name") or ""
    )


def _link_cards(post_data: dict) -> list[LinkCard]:
    """Every outbound link in a post: text links, its card, and its quote's."""
    cards: dict[str, LinkCard] = {}

    def add(url: object, title: object = "", description: object = "") -> None:
        normalized = normalize_url(url)
        if not normalized:
            return
        card = cards.setdefault(normalized, LinkCard(url=normalized))
        if isinstance(title, str) and title and not card.title:
            card.title = title.strip()
            text = description.strip() if isinstance(description, str) else ""
            card.description = "" if _GITHUB_BOILERPLATE.match(text) else text

    for url in _facet_links(post_data.get("record")):
        add(url)
    embed = post_data.get("embed")
    for external in _externals(embed):
        add(external.get("uri"), external.get("title"), external.get("description"))

    quoted = _extract_record_view(embed) if isinstance(embed, dict) else None
    if isinstance(quoted, dict):
        for url in _facet_links(quoted.get("value")):
            add(url)
        for nested in quoted.get("embeds") or []:
            for external in _externals(nested):
                add(
                    external.get("uri"),
                    external.get("title"),
                    external.get("description"),
                )
    return list(cards.values())


def _facet_links(record: object) -> Iterator[str]:
    if not isinstance(record, dict):
        return
    for facet in record.get("facets") or []:
        if not isinstance(facet, dict):
            continue
        for feature in facet.get("features") or []:
            if (
                isinstance(feature, dict)
                and get_type_field(feature) == BSKY_LINK_FACET
                and isinstance(feature.get("uri"), str)
            ):
                yield feature["uri"]


def _externals(embed: object) -> Iterator[dict]:
    """Link cards in an embed, including the media half of a quote-with-media."""
    if not isinstance(embed, dict):
        return
    external = embed.get("external")
    if isinstance(external, dict) and external.get("uri"):
        yield external
    yield from _externals(embed.get("media"))


def _images(embed: object) -> list[ImageRef]:
    """Images in an embed; a video contributes its thumbnail.

    Covers image embeds (``images``), galleries (``items``, whose entries
    name their preview ``thumbnail`` rather than ``thumb``), videos, and the
    media half of a quote-with-media.
    """
    if not isinstance(embed, dict):
        return []
    images: list[ImageRef] = []
    for image in [*(embed.get("images") or []), *(embed.get("items") or [])]:
        if not isinstance(image, dict):
            continue
        url = image.get("fullsize") or image.get("thumb") or image.get("thumbnail")
        if url:
            images.append(ImageRef(url=url, alt=(image.get("alt") or "").strip()))
    if isinstance(embed.get("thumbnail"), str) and "playlist" in embed:
        images.append(
            ImageRef(
                url=embed["thumbnail"],
                alt=(embed.get("alt") or "").strip(),
                is_video=True,
            )
        )
    images.extend(_images(embed.get("media")))
    return images


__all__ = [
    "DigestPost",
    "ImageRef",
    "LinkCard",
    "Person",
    "SharedLink",
    "Thread",
    "ThreadPost",
    "collect_posts",
    "fetch_threads",
    "flatten_thread",
    "group_links",
    "link_sharers",
    "normalize_url",
    "post_web_url",
    "select_thread_roots",
]
