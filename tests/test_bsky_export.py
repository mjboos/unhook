"""Tests for the JSON export of a week of the timeline."""

import json
from datetime import timedelta
from unittest.mock import MagicMock, patch

import pytest

from tests.digest_factories import (
    WINDOW,
    images,
    item,
    link_card,
    post_view,
    quote,
    thread_node,
    thread_response,
)
from unhook.bsky_export import ABOUT, EXPORT_VERSION, export_bsky_week


@pytest.fixture
def timeline():
    """A conversation, a paper shared twice (once via a quote) and a news link."""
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
        likes=4,
        embed=images("https://cdn/plot.jpg", alt="posterior plot"),
    )
    paper = post_view(
        "paper",
        "pat",
        "Our new preprint",
        hours=25,
        embed=link_card(
            "https://arxiv.org/abs/2611.01234?utm_source=bsky",
            "Shrinkage for A/B tests",
            "We propose a hierarchical prior.",
        ),
        display_name="Pat",
    )
    take = post_view(
        "take",
        "dan",
        "This one is worth reading",
        hours=20,
        embed=quote(paper, embeds=[paper.embed]),
    )
    news = post_view(
        "news",
        "erin",
        "ha, finally",
        hours=5,
        embed=link_card(
            "https://www.nytimes.com/2026/11/29/ai.html", "AI comes for spreadsheets"
        ),
    )
    items = [item(p) for p in (root, paper, take, news)]
    items.append(item(paper, reposted_by="hank"))
    client = MagicMock()
    client.get_post_thread.return_value = thread_response(
        thread_node(root, [thread_node(answer)])
    )
    return items, client


def _export(tmp_path, timeline, limit=10_000):
    items, client = timeline
    output = tmp_path / "out" / "week.json"
    with patch("unhook.bsky_export.fetch_feed_posts", return_value=items) as fetch:
        result = export_bsky_week(output, WINDOW, limit=limit, client=client)
    return result, fetch, json.loads(output.read_text(encoding="utf-8"))


def test_export_writes_posts_links_and_conversations(tmp_path, timeline):
    result, fetch, data = _export(tmp_path, timeline)

    fetch.assert_called_once_with(
        limit=10_000, since=WINDOW.start, until=WINDOW.end, client=timeline[1]
    )
    assert result.output_path == tmp_path / "out" / "week.json"
    assert data["about"] == ABOUT
    assert data["version"] == EXPORT_VERSION
    assert data["window"] == {
        "start": WINDOW.start.isoformat(),
        "end": WINDOW.end.isoformat(),
    }
    assert data["complete"] is True
    assert data["covers_from"] == WINDOW.start.isoformat()

    posts = {post["author"]["handle"]: post for post in data["posts"]}
    assert list(posts) == [
        "rita.bsky.social",
        "pat.bsky.social",
        "dan.bsky.social",
        "erin.bsky.social",
    ]
    rita = posts["rita.bsky.social"]
    assert rita["url"] == "https://bsky.app/profile/rita.bsky.social/post/root"
    assert rita["author"] == {"name": "Rita", "handle": "rita.bsky.social"}
    assert rita["text"] == "Is Bayesian A/B testing overrated?"
    assert rita["likes"] == 30
    assert rita["replies"] == 8
    assert rita["conversation"] == "T1"
    assert posts["pat.bsky.social"]["reposted_by"] == [
        {"name": "Hank", "handle": "hank.bsky.social"}
    ]
    # A quoting post carries the quoted text and shares the quoted link.
    assert "Our new preprint" in posts["dan.bsky.social"]["text"]

    paper, news = data["links"]
    assert paper["url"] == "https://arxiv.org/abs/2611.01234"
    assert paper["kind"] == "paper"
    assert paper["title"] == "Shrinkage for A/B tests"
    assert paper["description"] == "We propose a hierarchical prior."
    assert paper["posts"] == [
        posts["pat.bsky.social"]["id"],
        posts["dan.bsky.social"]["id"],
    ]
    # Reposters count as sharers too.
    assert [p["handle"] for p in paper["shared_by"]] == [
        "pat.bsky.social",
        "hank.bsky.social",
        "dan.bsky.social",
    ]
    assert posts["dan.bsky.social"]["links"] == [paper["id"]]
    assert news["kind"] == "news"
    assert posts["erin.bsky.social"]["links"] == [news["id"]]

    (conversation,) = data["conversations"]
    assert conversation["id"] == "T1"
    assert conversation["url"] == rita["url"]
    assert conversation["replies"] == 8
    assert conversation["root_post"] == rita["id"]
    root, answer = conversation["posts"]
    assert root["depth"] == 0
    assert answer == {
        "url": "https://bsky.app/profile/bob.bsky.social/post/ans",
        "author": {"name": "", "handle": "bob.bsky.social"},
        "created_at": (WINDOW.end - timedelta(hours=39)).isoformat(),
        "depth": 1,
        "likes": 4,
        "text": "Priors matter, see the plot",
        "images": [
            {"url": "https://cdn/plot.jpg", "alt": "posterior plot", "video": False}
        ],
    }
    assert result.summary_lines() == [
        "Fetched 5 timeline items; collected 4 posts, 2 shared links "
        "and 1 conversations"
    ]


def test_export_notes_when_the_limit_cut_the_week_short(tmp_path, timeline):
    result, _, data = _export(tmp_path, timeline, limit=5)

    assert result.limit_reached
    assert data["complete"] is False
    assert data["covers_from"] == data["posts"][0]["created_at"]
    assert "Reached the --limit of 5" in result.summary_lines()[1]


def test_empty_window_writes_nothing(tmp_path):
    client = MagicMock()
    output = tmp_path / "week.json"
    with (
        patch("unhook.bsky_export.create_client", return_value=client) as login,
        patch("unhook.bsky_export.fetch_feed_posts", return_value=[]),
    ):
        result = export_bsky_week(output, WINDOW)

    login.assert_called_once_with()
    assert result.output_path is None
    assert not output.exists()
    client.get_post_thread.assert_not_called()
