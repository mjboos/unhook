"""Tests for the weekly digest pipeline and its EPUB."""

import json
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
from unhook.digest_collect import DigestPost, ImageRef, Person, Thread, ThreadPost
from unhook.digest_epub import Digest, DigestEpubBuilder, DiscussionEntry, _names
from unhook.digest_llm import (
    Cluster,
    DigestPlan,
    DiscussionPick,
    LinkPick,
    SummaryResult,
    TokenUsage,
)
from unhook.digest_service import export_bsky_digest, popular_memes


def _jpeg() -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (20, 10), "red").save(buffer, "JPEG")
    return buffer.getvalue()


@pytest.fixture
def timeline():
    """A small week: a shared essay, a discussion, a workflow post, memes."""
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
    workflow = post_view("wf", "carol", "My notebook + coding agent setup", hours=20)
    meme = post_view(
        "meme",
        "dan",
        "converged",
        hours=10,
        likes=900,
        embed=images("https://cdn/m.jpg"),
    )
    dud = post_view("dud", "erin", "a joke nobody liked", hours=5, likes=0)
    robot = post_view(
        "robot", "frank", "robot", hours=4, likes=500, embed=video("https://cdn/v.jpg")
    )
    items = [item(p) for p in (root, essay, workflow, meme, dud, robot)]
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
        # Oldest first: P1 rita, P2 alice, P3 carol, P4 dan, P5 erin, P6 frank.
        plan = DigestPlan(
            clusters=[
                Cluster(
                    title="Statistics",
                    summary="People argued about p-values.",
                    post_ids=["P2", "P1"],
                    links=[
                        LinkPick(
                            link_id="L1",
                            summary="An essay on p-values.",
                            sentiment="Approving, with caveats about priors.",
                        )
                    ],
                )
            ],
            discussions=[
                DiscussionPick(thread_id="T1", title="A/B testing", summary="Priors.")
            ],
            workflow_post_ids=["P3"],
            meme_post_ids=["P5", "P6", "P4"],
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
    # Erin's unliked joke is not a meme; the rest sort by likes.
    assert result.plan.meme_post_ids == ["P4", "P6"]
    assert result.summary_lines() == [
        "Fetched 7 timeline items; collected 6 posts, 1 shared links "
        "and 1 conversations",
        "gemini-test: 1,000 prompt tokens, 200 output tokens, 50 thinking tokens",
        "Digest: 1 topics, 1 links, 1 discussions, 1 workflow posts, 2 memes",
    ]

    book, chapters = _read_book(result.output_path)
    assert book.title == "Bluesky digest 23 Nov - 30 Nov 2026"
    assert list(chapters) == [
        "overview.xhtml",
        "topics.xhtml",
        "discussions.xhtml",
        "workflows.xhtml",
        "memes.xhtml",
        "nav.xhtml",
    ]
    assert "<li>1 topic</li>" in chapters["overview.xhtml"]
    assert "<li>2 memes</li>" in chapters["overview.xhtml"]
    topics = chapters["topics.xhtml"]
    assert "From Alice and Rita" in topics
    assert 'href="https://example.com/p">Why p-values mislead</a>' in topics
    assert "Shared by Alice and Hank" in topics
    discussions = chapters["discussions.xhtml"]
    assert "<h2>A/B testing</h2>" in discussions
    assert "Priors matter, see the plot" in discussions
    assert 'class="reply depth-1"' in discussions
    assert "My notebook + coding agent setup" in chapters["workflows.xhtml"]
    memes = chapters["memes.xhtml"]
    assert memes.index("converged") < memes.index("robot")
    assert "a joke nobody liked" not in memes
    assert ">Video<" in memes
    assert len(list(book.get_items_of_type(ITEM_IMAGE))) == 3

    report = result.to_dict()
    json.dumps(report)
    assert report["posts"]["P1"]["author"] == "rita.bsky.social"
    assert report["posts"]["P1"]["created_at"].startswith("2026-11-")
    assert report["threads"]["T1"]["root_post"] == "P1"
    assert report["links"]["L1"]["posts"] == ["P2"]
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
    assert "<img" not in chapters["memes.xhtml"]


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
        "Fetched 7 timeline items; collected 6 posts, 1 shared links "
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


def test_popular_memes_keeps_well_liked_candidates():
    """Memes must beat the week's like threshold; at most MAX_MEMES."""
    week = [_post(f"P{i}", likes=i) for i in range(1, 9)]
    candidates = [week[0], week[6], week[7]]

    assert [p.id for p in popular_memes(candidates, week)] == ["P8", "P7"]
    assert popular_memes([], week) == []
    with patch("unhook.digest_service.MAX_MEMES", 1):
        assert [p.id for p in popular_memes(candidates, week)] == ["P8"]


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
        memes=[lonely],
    )

    path = DigestEpubBuilder().build(digest, {}, tmp_path / "d.epub")

    _, chapters = _read_book(path)
    assert "<h2>Started by Rita</h2>" in chapters["discussions.xhtml"]
    assert 'class="reply depth-5"' in chapters["discussions.xhtml"]
    assert "<img" not in chapters["memes.xhtml"]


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
