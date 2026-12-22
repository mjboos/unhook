"""Tests for collecting posts, links and conversations for the digest."""

from unittest.mock import MagicMock

import pytest

from tests.digest_factories import (
    WINDOW,
    gallery,
    images,
    item,
    link_card,
    link_facet,
    not_found,
    post_view,
    quote,
    reply_to,
    thread_node,
    thread_response,
    video,
)
from unhook.digest_collect import (
    Person,
    SharedLink,
    collect_posts,
    fetch_threads,
    flatten_thread,
    group_links,
    link_kind,
    link_sharers,
    normalize_url,
    post_web_url,
    select_thread_roots,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            "http://www.Example.com/post/?utm_source=bsky&id=3#comments",
            "https://example.com/post?id=3",
        ),
        ("https://example.com/a?ref=x&fbclid=y", "https://example.com/a"),
        (
            "https://theguardian.com/tech/2026/dec/21/a?CMP=bsky_gu",
            "https://theguardian.com/tech/2026/dec/21/a",
        ),
        (
            "https://nytimes.com/2026/a.html?smid=nytcore",
            "https://nytimes.com/2026/a.html",
        ),
        (
            "https://vanityfair.com/story/a?srsltid=AY6E",
            "https://vanityfair.com/story/a",
        ),
        # Substack share links name the sharer; custom domains too.
        (
            "https://tim.substack.com/p/thanks?r=2cpk&showWelcomeOnShare=true",
            "https://tim.substack.com/p/thanks",
        ),
        ("https://www.astralcodexten.com/p/x?r=9", "https://astralcodexten.com/p/x"),
        (
            "https://open.substack.com/pub/verysane/p/bullies?r=2otjc9",
            "https://verysane.substack.com/p/bullies",
        ),
        # Outside a Substack post, r may be the content itself.
        ("https://example.com/watch?r=7", "https://example.com/watch?r=7"),
        ("https://arxiv.org/pdf/2411.01234v2", "https://arxiv.org/abs/2411.01234"),
        ("https://arxiv.org/abs/2411.01234v1", "https://arxiv.org/abs/2411.01234"),
        ("https://arxiv.org/pdf/2411.01234.pdf", "https://arxiv.org/abs/2411.01234"),
        ("https://example.com/", "https://example.com"),
        ("https://bsky.app/profile/alice/post/1", None),
        ("https://media.tenor.com/abc/cat.gif", None),
        ("mailto:someone@example.com", None),
        ("not a url", None),
        ("http://[broken", None),
        (None, None),
    ],
)
def test_normalize_url(raw, expected):
    """It canonicalises shared URLs and drops links that aren't reading."""
    assert normalize_url(raw) == expected


@pytest.mark.parametrize(
    ("url", "kind"),
    [
        ("https://nytimes.com/2026/12/21/business/a.html", "news"),
        ("https://amp.theguardian.com/technology/x", "news"),
        ("https://science.org/content/article/we-age-in-bursts", "news"),
        ("https://nature.com/articles/d41586-026-01234-5", "news"),
        ("https://arxiv.org/abs/2612.15100", "paper"),
        ("https://papers.ssrn.com/sol3/papers.cfm?abstract_id=1", "paper"),
        ("https://science.org/doi/10.1126/science.abc", "paper"),
        ("https://nature.com/articles/s41586-023-06647-8", "paper"),
        ("https://nber.org/papers/w36135", "paper"),
        ("https://nber.org/news/something", None),
        ("https://notnytimes.com/a", None),
        ("https://xkcd.com/3338", None),
    ],
)
def test_link_kind(url, kind):
    """Papers and news coverage are told apart by their site."""
    assert link_kind(url) == kind
    assert SharedLink(id="L1", url=url).kind == kind


def test_post_web_url():
    """It turns an at:// URI into its bsky.app address."""
    uri = "at://did:plc:alice/app.bsky.feed.post/abc123"
    assert (
        post_web_url(uri, "alice.bsky.social")
        == "https://bsky.app/profile/alice.bsky.social/post/abc123"
    )
    assert post_web_url("at://did:plc:alice/app.bsky.feed.like/x", "a") == ""


def test_person_name_and_label():
    """It prefers the display name and shows the handle once."""
    assert Person("a.bsky.social", "Alice").name == "Alice"
    assert Person("a.bsky.social", "Alice").label == "Alice (@a.bsky.social)"
    assert Person("a.bsky.social").name == "@a.bsky.social"
    assert Person("a.bsky.social").label == "@a.bsky.social"


def test_collect_posts_filters_window_and_assigns_ids():
    """It keeps the window's top-level posts, oldest first, as P1, P2, ..."""
    newer = post_view("n", "alice", "newer", hours=1)
    older = post_view("o", "bob", "older", hours=100)
    before = post_view("b", "carol", "last week", hours=24 * 8)
    after = post_view("x", "dan", "next week", hours=-1)

    posts = collect_posts([item(p) for p in (newer, older, before, after)], WINDOW)

    assert [(p.id, p.body) for p in posts] == [("P1", "older"), ("P2", "newer")]
    assert posts[0].author == Person("bob.bsky.social")


def test_collect_posts_merges_reposts_and_counts():
    """It records every reposter once and keeps engagement counts."""
    original = post_view("a", "alice", "worth reading", likes=42, replies=7)
    items = [
        item(original),
        item(original, reposted_by="hank"),
        item(original, reposted_by="hank"),
        item(original, reposted_by="ivy"),
    ]

    [post] = collect_posts(items, WINDOW)

    assert [p.handle for p in post.reposted_by] == [
        "hank.bsky.social",
        "ivy.bsky.social",
    ]
    assert (post.likes, post.replies) == (42, 7)
    assert post.web_url.endswith("/profile/alice.bsky.social/post/a")


def test_collect_posts_merges_self_threads_and_drops_replies():
    """A self-thread becomes one post; replies to others are left out."""
    root = post_view("r", "carol", "My setup, a thread", hours=10)
    second = post_view(
        "s",
        "carol",
        "Part two, see https://blog.example.com/setup",
        hours=9,
        reply=reply_to(root),
        embed=link_card("https://blog.example.com/setup", "Setup"),
    )
    third = post_view(
        "t",
        "carol",
        "Part three",
        hours=8,
        reply=reply_to(root, second),
        embed=images("https://cdn/x.jpg"),
    )
    other = post_view("o", "bob", "Nice thread!", hours=7, reply=reply_to(root))

    posts = collect_posts(
        [
            item(root),
            item(second, reply_root=root),
            item(third, reply_root=root),
            item(other, reply_root=root),
        ],
        WINDOW,
    )

    assert len(posts) == 1
    assert posts[0].body.split("\n\n") == [
        "My setup, a thread",
        "Part two, see https://blog.example.com/setup",
        "Part three",
    ]
    assert [card.url for card in posts[0].links] == ["https://blog.example.com/setup"]
    assert [image.url for image in posts[0].images] == ["https://cdn/x.jpg"]


def test_collect_posts_skips_empty_posts():
    """It drops posts with no text, links or images."""
    assert collect_posts([item(post_view("e", "alice", ""))], WINDOW) == []


def test_collect_posts_extracts_links_from_text_card_and_quote():
    """It finds links in text facets, link cards and quoted posts."""
    quoted = post_view(
        "q",
        "gina",
        "Our paper",
        embed=link_card("https://arxiv.org/abs/2411.01234", "A paper"),
    )
    text = "Two reads: example.org/one and this card"
    post = post_view(
        "p",
        "alice",
        text,
        facets=[link_facet("https://example.org/one", text, "example.org/one")],
        embed=m_record_with_media(quoted, link_card("https://two.example", "Two")),
    )

    [collected] = collect_posts([item(post)], WINDOW)

    assert [(c.url, c.title) for c in collected.links] == [
        ("https://example.org/one", ""),
        ("https://two.example", "Two"),
    ]
    quoting = post_view(
        "z",
        "bob",
        "Look",
        embed=quote(quoted, embeds=[link_card("https://arxiv.org/pdf/2411.01234v3")]),
    )
    [collected] = collect_posts([item(quoting)], WINDOW)
    assert [c.url for c in collected.links] == ["https://arxiv.org/abs/2411.01234"]
    assert "Quoted from gina.bsky.social" in collected.body


def m_record_with_media(quoted, media):
    from atproto import models as m

    return m.AppBskyEmbedRecordWithMedia.View(record=quote(quoted), media=media)


def test_collect_posts_keeps_first_card_title_and_ignores_gifs():
    """It keeps the card's title for a URL also linked in text, and skips GIFs."""
    text = "read blog.example.com"
    post = post_view(
        "p",
        "alice",
        text,
        facets=[link_facet("https://blog.example.com", text, "blog.example.com")],
        embed=link_card("https://blog.example.com/", "The Blog", "About things"),
    )
    gif = post_view("g", "bob", "lol", embed=link_card("https://media.tenor.com/x.gif"))

    posts = collect_posts([item(post), item(gif)], WINDOW)

    assert [(c.url, c.title, c.description) for c in posts[0].links] == [
        ("https://blog.example.com", "The Blog", "About things")
    ]
    assert posts[1].links == []


def test_collect_posts_drops_githubs_placeholder_description():
    """GitHub's card text for repositories without a description says nothing."""
    post = post_view(
        "p",
        "alice",
        "neat",
        embed=link_card(
            "https://github.com/openai/math",
            "openai/math",
            "Contribute to openai/math development by creating an account on GitHub.",
        ),
    )

    (collected,) = collect_posts([item(post)], WINDOW)

    assert (collected.links[0].title, collected.links[0].description) == (
        "openai/math",
        "",
    )


def test_collect_posts_extracts_images_and_video_thumbnails():
    """Images keep their alt text; a video contributes its thumbnail."""
    pictured = post_view(
        "i", "alice", "pic", embed=images("https://cdn/a.jpg", alt="a cat")
    )
    filmed = post_view("v", "bob", "clip", embed=video("https://cdn/t.jpg", "a dance"))
    swiped = post_view(
        "g", "carol", "set", embed=gallery("https://cdn/g1.jpg", "https://cdn/g2.jpg")
    )

    first, second, third = collect_posts(
        [item(pictured), item(filmed), item(swiped)], WINDOW
    )

    assert [(i.url, i.alt, i.is_video) for i in first.images] == [
        ("https://cdn/a.jpg", "a cat", False)
    ]
    assert [(i.url, i.alt, i.is_video) for i in second.images] == [
        ("https://cdn/t.jpg", "a dance", True)
    ]
    assert [i.url for i in third.images] == ["https://cdn/g1.jpg", "https://cdn/g2.jpg"]


def test_group_links_orders_by_shares_and_names_sharers():
    """It groups posts by URL, most-shared first, and lists who shared it."""
    once = post_view("a", "alice", "x", hours=3, embed=link_card("https://one.example"))
    twice_a = post_view(
        "b", "bob", "y", hours=2, embed=link_card("https://two.example", "Two")
    )
    twice_b = post_view(
        "c", "carol", "z", hours=1, embed=link_card("https://two.example")
    )
    posts = collect_posts(
        [item(once), item(twice_a), item(twice_b), item(twice_b, reposted_by="dan")],
        WINDOW,
    )

    links = group_links(posts)

    assert [(link.id, link.url, link.post_ids) for link in links] == [
        ("L1", "https://two.example", ["P2", "P3"]),
        ("L2", "https://one.example", ["P1"]),
    ]
    assert links[0].title == "Two"
    by_id = {post.id: post for post in posts}
    sharers = link_sharers(links[0], by_id)
    assert [p.handle for p in sharers] == [
        "bob.bsky.social",
        "carol.bsky.social",
        "dan.bsky.social",
    ]
    assert link_sharers(SharedLink(id="L9", url="u", post_ids=["P99"]), by_id) == []


def test_shared_link_display_title():
    """It falls back to a shortened URL when there is no title."""
    assert (
        SharedLink(id="L1", url="https://a.example/x", title="T").display_title == "T"
    )
    assert SharedLink(id="L1", url="https://a.example/x").display_title == "a.example/x"
    long = SharedLink(id="L1", url="https://a.example/" + "x" * 100)
    assert len(long.display_title) == 80
    assert long.display_title.endswith("...")


def test_select_thread_roots_prefers_conversations_in_your_network():
    """Roots your network replied in rank first, then by reply count."""
    busy = post_view("busy", "alice", "viral", replies=50)
    quiet = post_view("quiet", "bob", "few replies", replies=2)
    discussed = post_view(
        "disc", "rita", "Is Bayesian A/B testing overrated?", replies=8
    )
    old_root = post_view("old", "sam", "old", hours=24 * 10, replies=30)
    small_root = post_view("small", "tom", "tiny", replies=1)
    replies = [
        item(
            post_view("r1", "bob", "No", reply=reply_to(discussed)),
            reply_root=discussed,
        ),
        item(
            post_view("r2", "carol", "Yes", reply=reply_to(discussed)),
            reply_root=discussed,
        ),
        item(
            post_view("r3", "dan", "Hm", reply=reply_to(old_root)), reply_root=old_root
        ),
        item(
            post_view("r4", "eve", "Ok", reply=reply_to(small_root)),
            reply_root=small_root,
        ),
    ]
    items = [item(busy), item(quiet), *replies]
    posts = collect_posts(items, WINDOW)

    roots = select_thread_roots(items, posts, WINDOW, min_replies=5, max_threads=10)

    assert roots == [discussed.uri, busy.uri]
    assert select_thread_roots(items, posts, WINDOW, min_replies=5, max_threads=1) == [
        discussed.uri
    ]


def test_flatten_thread_orders_replies_and_skips_missing():
    """The OP's replies come first, then the most-liked; missing ones drop."""
    root = post_view("root", "rita", "Question?", hours=10)
    liked = post_view("liked", "bob", "Popular answer", hours=9, likes=20)
    unliked = post_view("meh", "carol", "Other answer", hours=8, likes=1)
    op = post_view("op", "rita", "Clarification", hours=7)
    nested = post_view("nest", "dan", "Reply to bob", hours=6)
    tree = thread_node(
        root,
        [
            thread_node(unliked),
            thread_node(liked, [thread_node(nested)]),
            not_found(),
            thread_node(op),
        ],
    ).model_dump()

    flattened = flatten_thread(tree, max_posts=10)

    assert [(p.body, p.depth) for p in flattened] == [
        ("Question?", 0),
        ("Clarification", 1),
        ("Popular answer", 1),
        ("Reply to bob", 2),
        ("Other answer", 1),
    ]
    assert [p.body for p in flatten_thread(tree, max_posts=2)] == [
        "Question?",
        "Clarification",
    ]
    assert flatten_thread(not_found().model_dump(), max_posts=10) == []
    assert flatten_thread(None, max_posts=10) == []


def test_fetch_threads_links_roots_and_skips_failures():
    """It numbers fetched conversations and marks the posts that root them."""
    root = post_view("root", "rita", "Question?", replies=6)
    answer = post_view("ans", "bob", "Answer", reply=reply_to(root))
    lonely = post_view("lone", "sam", "No replies loaded", replies=5)
    posts = collect_posts([item(root), item(lonely)], WINDOW)

    responses = {
        root.uri: thread_response(thread_node(root, [thread_node(answer)])),
        lonely.uri: thread_response(thread_node(lonely)),
    }

    def get_post_thread(uri, depth, parent_height):
        if uri == "at://did:plc:gone/app.bsky.feed.post/deleted":
            raise RuntimeError("Post not found")
        return responses[uri]

    client = MagicMock()
    client.get_post_thread.side_effect = get_post_thread

    threads = fetch_threads(
        client,
        ["at://did:plc:gone/app.bsky.feed.post/deleted", root.uri, lonely.uri],
        posts,
    )

    assert [(t.id, t.root_uri, t.reply_count, len(t.posts)) for t in threads] == [
        ("T1", root.uri, 6, 2)
    ]
    root_post = next(p for p in posts if p.uri == root.uri)
    assert threads[0].root_post_id == root_post.id
    assert root_post.thread_id == "T1"
    assert threads[0].root.author.handle == "rita.bsky.social"
    assert threads[0].web_url.endswith("/profile/rita.bsky.social/post/root")
    client.get_post_thread.assert_any_call(uri=root.uri, depth=6, parent_height=0)
