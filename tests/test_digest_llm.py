"""Tests for the digest prompt, plan cleaning and the Gemini wrapper."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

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
    SharedLink,
    collect_posts,
    fetch_threads,
    group_links,
)
from unhook.digest_llm import (
    MAX_POST_CHARS,
    SYSTEM_INSTRUCTION,
    Cluster,
    DigestModelError,
    DigestPlan,
    DiscussionPick,
    GeminiSummarizer,
    LinkPick,
    build_prompt,
    clean_plan,
)


@pytest.fixture
def week():
    """Posts, links and one conversation, as the service would collect them."""
    root = post_view(
        "root",
        "rita",
        "Is Bayesian A/B testing overrated?",
        hours=30,
        likes=30,
        replies=6,
        display_name="Rita",
    )
    answer = post_view("ans", "bob", "No,\nbut priors matter", hours=29, likes=4)
    sharer = post_view(
        "share",
        "alice",
        "Great essay",
        hours=20,
        likes=40,
        embed=link_card("https://example.com/p", "Why p-values mislead", "On NHST"),
    )
    paper = post_view(
        "paper",
        "pat",
        "New preprint",
        hours=15,
        embed=link_card("https://arxiv.org/abs/2611.01234", "Shrinkage priors"),
    )
    meme = post_view("meme", "dan", "", hours=5, likes=900, embed=images("https://i/1"))
    clip = post_view("clip", "erin", "lol", hours=4, embed=video("https://i/t.jpg"))
    long_post = post_view("long", "carol", "x" * 300, hours=3)
    items = [
        item(root),
        item(sharer),
        item(sharer, reposted_by="hank"),
        item(paper),
        item(meme),
        item(clip),
        item(long_post),
    ]
    posts = collect_posts(items, WINDOW)
    # Make a merged self-thread long enough to be clipped.
    posts[-1].body = "y" * (MAX_POST_CHARS + 50)
    links = group_links(posts)
    client = MagicMock()
    client.get_post_thread.return_value = thread_response(
        thread_node(root, [thread_node(answer)])
    )
    threads = fetch_threads(client, [root.uri], posts)
    return posts, links, threads


def test_build_prompt_lists_posts_links_and_threads(week):
    """The prompt carries every ID the model may cite."""
    posts, links, threads = week

    prompt = build_prompt(posts, links, threads, WINDOW)

    assert prompt.startswith("Timeline from Mon 23 Nov 2026 18:00 to Mon 30 Nov")
    assert "[P1] Rita (@rita.bsky.social) · 30 likes · 0 reposts · 6 replies" in prompt
    assert "Full conversation: T1" in prompt
    assert "reposted by Hank" in prompt
    assert "Links: L1" in prompt
    assert "Image: (no description)" in prompt
    assert "Video: (no description)" in prompt
    assert "y" * (MAX_POST_CHARS - 3) + "..." in prompt
    assert "[L1] https://example.com/p\nTitle: Why p-values mislead" in prompt
    assert "[L2] https://arxiv.org/abs/2611.01234\nKind: paper\nTitle:" in prompt
    assert "Description: On NHST\nShared in: P2" in prompt
    assert "[T1] 6 replies, started by Rita (post P1); showing 2 posts" in prompt
    assert "  - @bob.bsky.social (4 likes): No, but priors matter" in prompt


def _plan(**fields) -> DigestPlan:
    empty = {
        "clusters": [],
        "papers": [],
        "research_post_ids": [],
        "discussions": [],
        "workflow_post_ids": [],
        "news": [],
    }
    return DigestPlan(**(empty | fields))


def test_clean_plan_drops_unknown_and_duplicate_ids(week):
    """It keeps only real IDs, each link once, and no double reprints."""
    posts, links, threads = week
    assert [link.url for link in links] == [
        "https://example.com/p",
        "https://arxiv.org/abs/2611.01234",
    ]
    plan = _plan(
        clusters=[
            Cluster(
                title="Stats",
                summary="P-values again.",
                post_ids=["p2", "[P1]", "P99", "P2"],
                links=[
                    LinkPick(link_id="l1", reaction="  Alice liked it. "),
                    LinkPick(link_id="L2", reaction="Also listed as a paper."),
                    LinkPick(link_id="L7", reaction="?"),
                ],
            ),
            Cluster(
                title="Repeat",
                summary="",
                post_ids=[],
                links=[LinkPick(link_id="L1", reaction="dup")],
            ),
        ],
        papers=[LinkPick(link_id="[L2]", reaction="")],
        research_post_ids=["P3", "P1", "P6", "P42"],
        discussions=[
            DiscussionPick(thread_id="t1", title="A/B", summary="Priors."),
            DiscussionPick(thread_id="T1", title="dup", summary="dup"),
            DiscussionPick(thread_id="T9", title="?", summary="?"),
        ],
        workflow_post_ids=["P1", "P6"],
        news=[
            LinkPick(link_id="L1", reaction="dup"),
            LinkPick(link_id="L9", reaction=""),
        ],
    )

    cleaned = clean_plan(plan, posts, links, threads)

    assert len(cleaned.clusters) == 1
    assert cleaned.clusters[0].post_ids == ["P2", "P1"]
    # The paper stays with the papers; the essay with its topic, once.
    assert [(p.link_id, p.reaction) for p in cleaned.clusters[0].links] == [
        ("L1", "Alice liked it.")
    ]
    assert [pick.link_id for pick in cleaned.papers] == ["L2"]
    assert cleaned.news == []
    assert [(d.thread_id, d.title) for d in cleaned.discussions] == [("T1", "A/B")]
    # P1 is reprinted with its conversation; P6 is already a workflow post.
    assert cleaned.workflow_post_ids == ["P6"]
    assert cleaned.research_post_ids == ["P3"]


def test_clean_plan_moves_news_coverage_to_the_news(week):
    """A news outlet's article goes in the one-line news list, wherever filed."""
    posts, _, threads = week
    links = [
        SharedLink(id="L1", url="https://theatlantic.com/ideas/2026/12/a"),
        SharedLink(id="L2", url="https://arxiv.org/abs/2611.01234"),
        SharedLink(id="L3", url="https://nytimes.com/2026/12/21/b.html"),
        SharedLink(id="L4", url="https://reuters.com/c"),
        SharedLink(id="L5", url="https://example.com/essay"),
    ]
    plan = _plan(
        clusters=[
            Cluster(
                title="Pangram",
                summary="Detectors.",
                post_ids=["P1"],
                links=[
                    LinkPick(link_id="L1", reaction="Vauhini Vara regrets it."),
                    LinkPick(link_id="L5", reaction=""),
                ],
            )
        ],
        papers=[
            LinkPick(link_id="L2", reaction=""),
            LinkPick(link_id="L3", reaction=""),
        ],
        news=[LinkPick(link_id="L4", reaction="")],
    )

    cleaned = clean_plan(plan, posts, links, threads)

    assert [p.link_id for p in cleaned.clusters[0].links] == ["L5"]
    assert [p.link_id for p in cleaned.papers] == ["L2"]
    assert [(p.link_id, p.reaction) for p in cleaned.news] == [
        ("L4", ""),
        ("L3", ""),
        ("L1", "Vauhini Vara regrets it."),
    ]


def test_system_instruction_asks_for_research_and_no_memes():
    """The reader's priorities, as the prompt states them."""
    assert "Papers and research" in SYSTEM_INSTRUCTION
    assert "Leave out jokes and memes" in SYSTEM_INSTRUCTION
    assert "Leave the reaction empty when they shared it" in SYSTEM_INSTRUCTION
    assert 'never write "X shared..."' in SYSTEM_INSTRUCTION


def _response(text, finish_reason="STOP", usage=True):
    metadata = (
        SimpleNamespace(
            prompt_token_count=1200,
            candidates_token_count=300,
            thoughts_token_count=None,
        )
        if usage
        else None
    )
    return SimpleNamespace(
        text=text,
        usage_metadata=metadata,
        candidates=[SimpleNamespace(finish_reason=finish_reason)],
    )


def test_gemini_summarizer_parses_structured_output():
    """It requests the plan schema and returns the parsed plan with usage."""
    plan = _plan(workflow_post_ids=["P1"])
    client = MagicMock()
    client.models.generate_content.return_value = _response(plan.model_dump_json())

    result = GeminiSummarizer(model="gemini-test", client=client).summarize("prompt")

    assert result.plan == plan
    assert result.model == "gemini-test"
    assert (result.usage.prompt_tokens, result.usage.output_tokens) == (1200, 300)
    assert result.usage.thinking_tokens == 0
    kwargs = client.models.generate_content.call_args.kwargs
    assert kwargs["model"] == "gemini-test"
    assert kwargs["contents"] == "prompt"
    assert kwargs["config"].response_schema is DigestPlan
    assert kwargs["config"].response_mime_type == "application/json"
    assert kwargs["config"].system_instruction == SYSTEM_INSTRUCTION


def test_gemini_summarizer_without_usage_metadata():
    """Missing usage metadata counts as zero tokens."""
    plan = _plan()
    client = MagicMock()
    client.models.generate_content.return_value = _response(
        plan.model_dump_json(), usage=False
    )

    result = GeminiSummarizer(client=client).summarize("prompt")

    assert result.usage.prompt_tokens == 0


@pytest.mark.parametrize(
    ("text", "match"),
    [
        (None, r"returned no text \(finish reason: SAFETY\)"),
        ('{"clusters": [', r"invalid plan \(finish reason: SAFETY\)"),
    ],
)
def test_gemini_summarizer_rejects_unusable_answers(text, match):
    """Empty or truncated answers raise a clear error."""
    client = MagicMock()
    client.models.generate_content.return_value = _response(text, "SAFETY")

    with pytest.raises(DigestModelError, match=match):
        GeminiSummarizer(client=client).summarize("prompt")


def test_gemini_summarizer_reports_missing_finish_reason():
    """It says so when the response carries no candidates."""
    client = MagicMock()
    client.models.generate_content.return_value = SimpleNamespace(
        text="", usage_metadata=None, candidates=[]
    )

    with pytest.raises(DigestModelError, match="no finish reason"):
        GeminiSummarizer(client=client).summarize("prompt")


def test_gemini_summarizer_builds_client_with_retries():
    """Without a client it creates one with a long timeout and retries."""
    with patch("unhook.digest_llm.genai.Client") as client_class:
        GeminiSummarizer()

    http_options = client_class.call_args.kwargs["http_options"]
    assert http_options.timeout == 600_000
    assert http_options.retry_options.attempts == 4


def test_reply_to_helper_builds_reply_refs():
    """Guard for the factory used across these tests."""
    root = post_view("r", "rita", "root")
    assert reply_to(root).root.uri == root.uri
