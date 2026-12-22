"""Tests for the weekly digest pipeline and its EPUB."""

import json
import re
from io import BytesIO
from unittest.mock import MagicMock, patch

import pytest
from ebooklib import ITEM_DOCUMENT, ITEM_IMAGE, epub
from PIL import Image

from tests.digest_factories import (
    WINDOW,
    images,
    item,
    link_card,
    post_view,
    reply_to,
    thread_node,
    thread_response,
    video,
)
from unhook.digest_collect import (
    DigestPost,
    ImageRef,
    Person,
    SharedLink,
    Thread,
    ThreadPost,
)
from unhook.digest_epub import (
    Digest,
    DigestEpubBuilder,
    DiscussionEntry,
    LinkEntry,
    _names,
)
from unhook.digest_llm import (
    Cluster,
    DigestPlan,
    DiscussionPick,
    LinkPick,
    SummaryResult,
    TokenUsage,
)
from unhook.digest_service import export_bsky_digest


def _jpeg() -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (20, 10), "red").save(buffer, "JPEG")
    return buffer.getvalue()


@pytest.fixture
def timeline():
    """A small week: an essay, a paper, a research post, a news article, a
    discussion, a workflow post and a joke the digest leaves out."""
    root = post_view(
        "root",
        "rita",
        "Is Bayesian A/B testing overrated?",
        hours=40,
        likes=30,
        replies=8,
        display_name="Rita",
    )
    answer = post_view(
        "ans",
        "bob",
        "Priors matter, see the plot",
        hours=39,
        embed=images("https://cdn/plot.jpg", alt="posterior plot"),
    )
    essay = post_view(
        "essay",
        "alice",
        "Great essay",
        hours=30,
        likes=40,
        embed=link_card("https://example.com/p", "Why p-values mislead"),
        display_name="Alice",
    )
    paper = post_view(
        "paper",
        "pat",
        "Our new preprint",
        hours=25,
        embed=link_card(
            "https://arxiv.org/abs/2611.01234",
            "Shrinkage for A/B tests",
            "We propose a hierarchical prior " + "word " * 100,
        ),
        display_name="Pat",
    )
    workflow = post_view("wf", "carol", "My notebook + coding agent setup", hours=20)
    method = post_view(
        "method",
        "dan",
        "Why you should always plot residuals",
        hours=10,
        embed=images("https://cdn/resid.jpg", alt="residual plot"),
    )
    news = post_view(
        "news",
        "erin",
        "ha, finally",
        hours=5,
        embed=link_card(
            "https://www.nytimes.com/2026/11/29/ai.html", "AI comes for spreadsheets"
        ),
        display_name="Erin",
    )
    robot = post_view(
        "robot", "frank", "robot", hours=4, likes=500, embed=video("https://cdn/v.jpg")
    )
    items = [item(p) for p in (root, essay, paper, workflow, method, news, robot)]
    items.append(item(essay, reposted_by="hank"))
    client = MagicMock()
    client.get_post_thread.return_value = thread_response(
        thread_node(root, [thread_node(answer)])
    )
    return items, client


class FakeSummarizer:
    """Returns a fixed plan, citing IDs in the order posts are collected."""

    def __init__(self) -> None:
        self.prompts: list[str] = []

    def summarize(self, prompt: str) -> SummaryResult:
        self.prompts.append(prompt)
        # Oldest first: P1 rita, P2 alice, P3 pat, P4 carol, P5 dan, P6 erin,
        # P7 frank. Links by first share: L1 essay, L2 paper, L3 news.
        plan = DigestPlan(
            clusters=[
                Cluster(
                    title="Statistics",
                    summary="People argued about p-values.",
                    post_ids=["P2", "P1"],
                    links=[LinkPick(link_id="L1", reaction="Alice called it great.")],
                )
            ],
            papers=[LinkPick(link_id="L2", reaction="")],
            research_post_ids=["P5"],
            discussions=[
                DiscussionPick(thread_id="T1", title="A/B testing", summary="Priors.")
            ],
            workflow_post_ids=["P4"],
            news=[LinkPick(link_id="L3", reaction="Erin was pleased.")],
        )
        return SummaryResult(
            plan=plan, usage=TokenUsage(1000, 200, 50), model="gemini-test"
        )


def _read_book(path):
    book = epub.read_epub(str(path))
    chapters = {
        doc.get_name(): doc.get_content().decode()
        for doc in book.get_items_of_type(ITEM_DOCUMENT)
    }
    return book, chapters


async def _fake_download(urls):
    return {url: (_jpeg(), "image/jpeg") for url in urls}


@pytest.mark.asyncio
async def test_export_bsky_digest_builds_sectioned_epub(tmp_path, timeline):
    """It fetches, summarises once and builds one chapter per section."""
    items, client = timeline
    summarizer = FakeSummarizer()

    with (
        patch("unhook.digest_service.fetch_feed_posts", return_value=items) as fetch,
        patch("unhook.digest_service.download_images", side_effect=_fake_download),
    ):
        result = await export_bsky_digest(
            tmp_path, WINDOW, summarizer, client=client, limit=50
        )

    fetch.assert_called_once_with(
        limit=50, since=WINDOW.start, until=WINDOW.end, client=client
    )
    assert len(summarizer.prompts) == 1
    assert result.output_path.exists()
    assert result.summary_lines() == [
        "Fetched 8 timeline items; collected 7 posts, 3 shared links "
        "and 1 conversations",
        "gemini-test: 1,000 prompt tokens, 200 output tokens, 50 thinking tokens",
        "Digest: 1 topics, 1 links, 1 papers, 1 research posts, 1 discussions, "
        "1 workflow posts, 1 news articles",
    ]

    book, chapters = _read_book(result.output_path)
    assert book.title == "Bluesky digest 23 Nov - 30 Nov 2026"
    assert list(chapters) == [
        "overview.xhtml",
        "topics.xhtml",
        "research.xhtml",
        "discussions.xhtml",
        "workflows.xhtml",
        "news.xhtml",
        "nav.xhtml",
    ]
    overview = chapters["overview.xhtml"]
    assert "<li>1 topic</li>" in overview
    assert "<li>1 paper</li>" in overview
    assert "<li>1 research post</li>" in overview
    assert "<li>1 news article</li>" in overview
    topics = chapters["topics.xhtml"]
    assert "From Alice and Rita" in topics
    assert 'href="https://example.com/p">Why p-values mislead</a>' in topics
    assert '<span class="meta">example.com</span>' in topics
    assert "<p>Alice called it great.</p>" in topics
    assert "Shared by Alice and Hank" in topics
    research = chapters["research.xhtml"]
    assert ">Shrinkage for A/B tests</a>" in research
    # The paper's own blurb, shortened; no comment, since Pat said nothing.
    assert "We propose a hierarchical prior word" in research
    assert "word ...</p>" not in research and "word...</p>" in research
    assert "Shared by Pat" in research
    assert research.index("Shrinkage") < research.index("<h2>Research posts</h2>")
    assert "Why you should always plot residuals" in research
    news = chapters["news.xhtml"]
    assert ">AI comes for spreadsheets</a>" in news
    assert "nytimes.com · shared by Erin</span> Erin was pleased.</li>" in news
    discussions = chapters["discussions.xhtml"]
    assert "<h2>A/B testing</h2>" in discussions
    assert "Priors matter, see the plot" in discussions
    assert 'class="reply depth-1"' in discussions
    assert "My notebook + coding agent setup" in chapters["workflows.xhtml"]
    assert not any(">robot<" in html for html in chapters.values())
    assert len(list(book.get_items_of_type(ITEM_IMAGE))) == 2

    report = result.to_dict()
    json.dumps(report)
    assert report["posts"]["P1"]["author"] == "rita.bsky.social"
    assert report["posts"]["P1"]["created_at"].startswith("2026-11-")
    assert report["threads"]["T1"]["root_post"] == "P1"
    assert report["links"]["L1"]["posts"] == ["P2"]
    assert report["plan"]["papers"] == [{"link_id": "L2", "reaction": ""}]
    assert report["usage"]["prompt_tokens"] == 1000


@pytest.mark.asyncio
async def test_export_bsky_digest_drops_images_when_too_big(tmp_path, timeline):
    """An EPUB over the email limit is rebuilt without images."""
    items, client = timeline

    with (
        patch("unhook.digest_service.fetch_feed_posts", return_value=items),
        patch("unhook.digest_service.download_images", side_effect=_fake_download),
        patch("unhook.digest_service.MAX_EPUB_BYTES", 1),
    ):
        result = await export_bsky_digest(
            tmp_path, WINDOW, FakeSummarizer(), client=client
        )

    book, chapters = _read_book(result.output_path)
    assert list(book.get_items_of_type(ITEM_IMAGE)) == []
    assert "<img" not in chapters["research.xhtml"]


@pytest.mark.asyncio
async def test_export_bsky_digest_dry_run_writes_prompt(tmp_path, timeline):
    """Without a summarizer it writes the prompt and builds nothing."""
    items, client = timeline

    with patch("unhook.digest_service.fetch_feed_posts", return_value=items):
        result = await export_bsky_digest(
            tmp_path, WINDOW, None, client=client, file_prefix="dry"
        )

    assert result.output_path is None
    assert result.prompt_path == tmp_path / "dry-prompt.txt"
    assert "[T1]" in result.prompt_path.read_text()
    assert result.summary_lines() == [
        "Fetched 8 timeline items; collected 7 posts, 3 shared links "
        "and 1 conversations"
    ]
    assert result.to_dict()["plan"] is None


@pytest.mark.asyncio
async def test_export_bsky_digest_without_posts_logs_in_and_stops(tmp_path):
    """An empty week produces no EPUB and calls no model."""
    summarizer = MagicMock()
    client = MagicMock()

    with (
        patch("unhook.digest_service.create_client", return_value=client) as login,
        patch("unhook.digest_service.fetch_feed_posts", return_value=[]),
    ):
        result = await export_bsky_digest(tmp_path, WINDOW, summarizer)

    login.assert_called_once_with()
    assert result.output_path is None
    summarizer.summarize.assert_not_called()


def _post(post_id: str, likes: int) -> DigestPost:
    return DigestPost(
        id=post_id,
        uri=f"at://did:plc:x/app.bsky.feed.post/{post_id}",
        author=Person("x.bsky.social"),
        created_at=WINDOW.start,
        body=post_id,
        likes=likes,
    )


def test_links_without_title_comment_or_sharers(tmp_path):
    """A bare link shows just its address, in full sections and in the news."""
    bare = SharedLink(id="L1", url="https://example.org/report.pdf")
    entry = LinkEntry(link=bare, reaction="", sharers=[])
    digest = Digest(window=WINDOW, papers=[entry], news=[entry])

    path = DigestEpubBuilder().build(digest, {}, tmp_path / "d.epub")

    _, chapters = _read_book(path)
    # ebooklib may indent short chapters; compare without that whitespace.
    research, news = (
        re.sub(r">\s+<", "><", chapters[name])
        for name in ("research.xhtml", "news.xhtml")
    )
    assert "example.org/report.pdf</a></strong></p></div>" in research
    assert "<h2>Research posts</h2>" not in research
    assert "example.org/report.pdf</a></li>" in news


def test_empty_digest_has_only_an_overview(tmp_path):
    """Sections with nothing in them are left out of the book."""
    path = DigestEpubBuilder().build(Digest(window=WINDOW), {}, tmp_path / "d.epub")

    _, chapters = _read_book(path)
    assert list(chapters) == ["overview.xhtml", "nav.xhtml"]
    assert "<li>0 topics</li>" in chapters["overview.xhtml"]
    assert "Your timeline from Mon 23 Nov 18:00 to" in chapters["overview.xhtml"]


def test_discussion_without_title_and_missing_images(tmp_path):
    """A discussion falls back to its starter; unknown images are skipped."""
    root = ThreadPost(
        uri="at://did:plc:r/app.bsky.feed.post/1",
        author=Person("rita.bsky.social", "Rita"),
        created_at=WINDOW.start,
        body="Question",
        likes=1,
        depth=0,
        images=[],
    )
    deep = ThreadPost(
        uri="at://did:plc:b/app.bsky.feed.post/2",
        author=Person("bob.bsky.social"),
        created_at=WINDOW.start,
        body="Deep reply",
        likes=0,
        depth=9,
        images=[],
    )
    thread = Thread(id="T1", root_uri=root.uri, reply_count=1, posts=[root, deep])
    lonely = _post("P1", 3)
    lonely.images = [ImageRef(url="https://cdn/missing.jpg")]
    digest = Digest(
        window=WINDOW,
        discussions=[DiscussionEntry(thread=thread, title="", summary="Short.")],
        research_posts=[lonely],
    )

    path = DigestEpubBuilder().build(digest, {}, tmp_path / "d.epub")

    _, chapters = _read_book(path)
    assert "<h2>Started by Rita</h2>" in chapters["discussions.xhtml"]
    assert 'class="reply depth-5"' in chapters["discussions.xhtml"]
    assert "<img" not in chapters["research.xhtml"]


def test_names_lists_and_truncates():
    """Names read naturally and long lists are cut short."""
    people = [Person(f"p{i}.bsky.social", f"P{i}") for i in range(10)]
    assert _names(people[:1]) == "P0"
    assert _names(people[:3]) == "P0, P1 and P2"
    assert _names(people) == "P0, P1, P2, P3, P4, P5, P6, P7 and 2 more"


def test_reply_to_factory_parent_defaults_to_root():
    """Guard for the factory used in these tests."""
    root = post_view("r", "rita", "root")
    assert reply_to(root).parent.uri == root.uri


@pytest.mark.asyncio
async def test_export_bsky_digest_warns_when_limit_reached(tmp_path, timeline):
    """Filling the limit says the start of the window may be missing."""
    items, client = timeline

    with patch("unhook.digest_service.fetch_feed_posts", return_value=items):
        result = await export_bsky_digest(
            tmp_path, WINDOW, None, client=client, limit=7
        )

    assert "Reached the --limit of 7" in result.summary_lines()[1]


@pytest.mark.asyncio
async def test_export_bsky_digest_names_coverage_when_limit_reached(tmp_path, timeline):
    """A digest cut short by the limit says from when it really covers."""
    items, client = timeline

    with (
        patch("unhook.digest_service.fetch_feed_posts", return_value=items),
        patch("unhook.digest_service.download_images", side_effect=_fake_download),
    ):
        result = await export_bsky_digest(
            tmp_path, WINDOW, FakeSummarizer(), client=client, limit=7
        )

    oldest = result.posts[0].created_at
    _, chapters = _read_book(result.output_path)
    overview = chapters["overview.xhtml"]
    assert f"Your timeline from {oldest:%a %d %b %H:%M} to" in overview
    assert "The fetch limit was reached before the start of the week" in overview
