"""Builders for Bluesky digest tests, using the real atproto models.

Building feed items from atproto's own models and dumping them, rather than
writing dicts by hand, keeps the tests honest about the field names the
live API produces.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from atproto import models as m

from unhook.window import Window

WINDOW_END = datetime(2026, 11, 30, 18, tzinfo=UTC)
WINDOW = Window(start=WINDOW_END - timedelta(days=7), end=WINDOW_END)


def hours_before_end(hours: float) -> str:
    """An API timestamp ``hours`` before the test window closes."""
    moment = WINDOW_END - timedelta(hours=hours)
    return moment.isoformat().replace("+00:00", "Z")


def author(handle: str, display_name: str = "") -> m.AppBskyActorDefs.ProfileViewBasic:
    return m.AppBskyActorDefs.ProfileViewBasic(
        did=f"did:plc:{handle}",
        handle=f"{handle}.bsky.social",
        display_name=display_name or None,
    )


def strong_ref(post: m.AppBskyFeedDefs.PostView) -> m.ComAtprotoRepoStrongRef.Main:
    return m.ComAtprotoRepoStrongRef.Main(uri=post.uri, cid=post.cid)


def reply_to(
    root: m.AppBskyFeedDefs.PostView, parent: m.AppBskyFeedDefs.PostView | None = None
) -> m.AppBskyFeedPost.ReplyRef:
    return m.AppBskyFeedPost.ReplyRef(
        root=strong_ref(root), parent=strong_ref(parent or root)
    )


def post_view(
    rkey: str,
    handle: str,
    text: str = "",
    hours: float = 1,
    likes: int = 0,
    replies: int = 0,
    embed=None,
    facets=None,
    reply: m.AppBskyFeedPost.ReplyRef | None = None,
    display_name: str = "",
) -> m.AppBskyFeedDefs.PostView:
    record = m.AppBskyFeedPost.Record(
        text=text, created_at=hours_before_end(hours), facets=facets, reply=reply
    )
    return m.AppBskyFeedDefs.PostView(
        uri=f"at://did:plc:{handle}/app.bsky.feed.post/{rkey}",
        cid=f"bafy{rkey}",
        author=author(handle, display_name),
        record=record,
        indexed_at=hours_before_end(hours),
        like_count=likes,
        reply_count=replies,
        repost_count=0,
        quote_count=0,
        embed=embed,
    )


def link_card(url: str, title: str = "", description: str = ""):
    return m.AppBskyEmbedExternal.View(
        external=m.AppBskyEmbedExternal.ViewExternal(
            uri=url, title=title, description=description
        )
    )


def link_facet(url: str, text: str, anchor: str) -> m.AppBskyRichtextFacet.Main:
    """A link facet over ``anchor``, which must occur in ``text``."""
    start = text.encode().index(anchor.encode())
    return m.AppBskyRichtextFacet.Main(
        index=m.AppBskyRichtextFacet.ByteSlice(
            byte_start=start, byte_end=start + len(anchor.encode())
        ),
        features=[m.AppBskyRichtextFacet.Link(uri=url)],
    )


def images(*urls: str, alt: str = ""):
    return m.AppBskyEmbedImages.View(
        images=[
            m.AppBskyEmbedImages.ViewImage(fullsize=url, thumb=f"{url}?thumb", alt=alt)
            for url in urls
        ]
    )


def video(thumbnail: str, alt: str = ""):
    return m.AppBskyEmbedVideo.View(
        cid="bafyvideo",
        playlist="https://video.bsky.app/playlist.m3u8",
        thumbnail=thumbnail,
        alt=alt,
    )


def quote(quoted: m.AppBskyFeedDefs.PostView, embeds=None):
    return m.AppBskyEmbedRecord.View(
        record=m.AppBskyEmbedRecord.ViewRecord(
            uri=quoted.uri,
            cid=quoted.cid,
            author=quoted.author,
            value=quoted.record,
            indexed_at=quoted.indexed_at,
            embeds=embeds,
        )
    )


def item(post, reply_root=None, reposted_by: str | None = None) -> dict:
    """A dumped timeline item, as ``fetch_feed_posts`` returns it."""
    reply = (
        m.AppBskyFeedDefs.ReplyRef(root=reply_root, parent=reply_root)
        if reply_root
        else None
    )
    reason = (
        m.AppBskyFeedDefs.ReasonRepost(
            by=author(reposted_by, reposted_by.title()),
            indexed_at=hours_before_end(0.5),
        )
        if reposted_by
        else None
    )
    return m.AppBskyFeedDefs.FeedViewPost(
        post=post, reply=reply, reason=reason
    ).model_dump()


def thread_node(post, replies=()) -> m.AppBskyFeedDefs.ThreadViewPost:
    return m.AppBskyFeedDefs.ThreadViewPost(post=post, replies=list(replies))


def not_found(uri: str = "at://did:plc:gone/app.bsky.feed.post/x"):
    return m.AppBskyFeedDefs.NotFoundPost(uri=uri, not_found=True)


def thread_response(node) -> m.AppBskyFeedGetPostThread.Response:
    return m.AppBskyFeedGetPostThread.Response(thread=node)


def gallery(*urls: str, alt: str = ""):
    return m.AppBskyEmbedGallery.View(
        items=[
            m.AppBskyEmbedGallery.ViewImage(
                fullsize=url,
                thumbnail=f"{url}?thumb",
                alt=alt,
                aspect_ratio=m.AppBskyEmbedDefs.AspectRatio(width=4, height=3),
            )
            for url in urls
        ]
    )
