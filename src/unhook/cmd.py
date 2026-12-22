"""Command-line interface."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, date, datetime
from pathlib import Path

import pandas as pd
import typer

from unhook.digest_collect import (
    DEFAULT_LIMIT,
    DEFAULT_MAX_THREADS,
    DEFAULT_MIN_REPLIES,
)
from unhook.epub_service import export_recent_posts_to_epub
from unhook.feed import fetch_feed_posts
from unhook.window import (
    DEFAULT_ANCHOR,
    DEFAULT_WINDOW_HOURS,
    WEEK_HOURS,
    Window,
    digest_window,
    trailing_window,
)

# No local variables in tracebacks: they land in public Actions logs, and
# would print timeline posts or credentials there.
app = typer.Typer(pretty_exceptions_show_locals=False)

INSTANT_FORMATS = ["%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"]


@app.command()
def main() -> None:
    """Unhook."""


@app.command()
def fetch(
    limit: int = typer.Option(100, help="Maximum number of posts to fetch"),
    since_days: int = typer.Option(
        7, help="Only fetch posts from the last N days (use 0 to disable)"
    ),
    output: str = typer.Option(
        None, help="Output filename (default: YYYY-MM-DD.parquet)"
    ),
    feed: str = typer.Option(
        "timeline",
        help=(
            "Source feed to fetch (timeline for home feed, author for only your posts)"
        ),
    ),
) -> None:
    """
    Fetch recent posts from your Bluesky timeline and save to parquet.

    Args:
        limit: Maximum number of posts to fetch (default: 100)
        since_days: Only fetch posts from the last N days (default: 7, use 0 to disable)
        output: Output filename (default: today's date as YYYY-MM-DD.parquet)
    """
    # Fetch posts (convert 0 to None to disable date filtering)
    posts = fetch_feed_posts(
        limit=limit,
        since_days=since_days if since_days > 0 else None,
        feed=feed,
    )

    # Convert to DataFrame
    df = pd.DataFrame(posts)

    # Determine output filename
    if output is None:
        output = f"{date.today().isoformat()}.parquet"

    # Save to parquet
    output_path = Path(output)
    df.to_parquet(output_path)

    typer.echo(f"Saved {len(posts)} posts to {output}")


@app.command()
def export_epub(
    output_dir: Path = typer.Option(Path("exports"), help="Directory to save EPUBs"),
    limit: int = typer.Option(200, help="Maximum number of posts to fetch"),
    file_prefix: str = typer.Option("posts", help="Filename prefix for the EPUB"),
    min_length: int = typer.Option(
        100, help="Minimum length (in characters) a post must have to include"
    ),
    repost_min_length: int = typer.Option(
        300,
        help="Minimum length (in characters) a repost must have to include",
    ),
) -> None:
    """Fetch recent posts and export them as an EPUB file."""

    output_path = asyncio.run(
        export_recent_posts_to_epub(
            output_dir=output_dir,
            limit=limit,
            file_prefix=file_prefix,
            min_length=min_length,
            repost_min_length=repost_min_length,
        )
    )
    typer.echo(f"Saved EPUB to {output_path}")


def _as_utc(moment: datetime) -> datetime:
    """Read a CLI timestamp as UTC, whether or not it carries an offset."""
    if moment.tzinfo is None:
        return moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC)


def _resolve_window(
    since_days: float | None,
    window_hours: float,
    anchor: datetime | None,
    as_of: datetime | None = None,
) -> Window:
    """The period to digest: a closed calendar period, or a trailing backfill."""
    now = datetime.now(UTC)
    if since_days is not None:
        if as_of is not None:
            raise typer.BadParameter("--since-days and --as-of exclude each other")
        window = trailing_window(now, since_days)
        typer.echo(f"Backfill window: {window.start:%Y-%m-%d %H:%M} -> now")
        return window

    moment = _as_utc(as_of) if as_of else now
    if moment > now:
        # Its period may still be open, and would be exported as if complete.
        raise typer.BadParameter("--as-of must not be in the future")
    window = digest_window(
        moment,
        window_hours=window_hours,
        anchor=_as_utc(anchor) if anchor else DEFAULT_ANCHOR,
    )
    typer.echo(
        f"Digest window: {window.start:%a %Y-%m-%d %H:%M} -> "
        f"{window.end:%a %Y-%m-%d %H:%M} UTC ({window.hours:g}h)"
    )
    return window


@app.command()
def bsky_export(
    output: Path = typer.Option(
        None,
        help="JSON file to write (default: exports/bluesky-week-<end date>.json)",
    ),
    window_hours: float = typer.Option(
        WEEK_HOURS,
        help=(
            "Length of each period in hours, measured from a fixed anchor so "
            "consecutive runs tile exactly. 168 is weekly"
        ),
    ),
    anchor: datetime = typer.Option(
        None,
        formats=INSTANT_FORMATS,
        help="Any instant sitting on a period boundary (default: Mon 18:00 UTC)",
    ),
    as_of: datetime = typer.Option(
        None,
        formats=INSTANT_FORMATS,
        help=(
            "Export the period that had last closed at this moment (UTC unless "
            "it has an offset), to backfill exactly the window of a missed run"
        ),
    ),
    since_days: float = typer.Option(
        None,
        help="Ignore the schedule and export the last N days instead",
    ),
    limit: int = typer.Option(
        DEFAULT_LIMIT, help="Maximum number of timeline posts to fetch"
    ),
    min_replies: int = typer.Option(
        DEFAULT_MIN_REPLIES,
        help="Replies a post needs before its conversation is fetched in full",
    ),
    max_threads: int = typer.Option(
        DEFAULT_MAX_THREADS, help="Maximum number of conversations to fetch in full"
    ),
) -> None:
    """Export a week of your Bluesky timeline as JSON, for an agent to read.

    Writes every post with its full text and URL, the links people shared,
    grouped by URL with everyone who shared each, and busy conversations in
    full. Nothing is summarised and no model is called.

    Requires BLUESKY_HANDLE and BLUESKY_APP_PASSWORD.
    """
    from dotenv import load_dotenv

    from unhook.bsky_export import export_bsky_week

    load_dotenv()
    window = _resolve_window(since_days, window_hours, anchor, as_of)
    output = output or Path("exports") / f"bluesky-week-{window.end:%Y-%m-%d}.json"

    result = export_bsky_week(
        output,
        window,
        limit=limit,
        min_replies=min_replies,
        max_threads=max_threads,
    )
    for line in result.summary_lines():
        typer.echo(line)

    if result.output_path:
        typer.echo(f"Wrote {result.output_path}")
    else:
        typer.echo("No posts found in the window. Skipping.", err=True)


@app.command()
def gmail_to_kindle(
    output_dir: Path = typer.Option(Path("exports"), help="Directory to save EPUBs"),
    window_hours: float = typer.Option(
        DEFAULT_WINDOW_HOURS,
        help=(
            "Length of each digest period in hours. Periods are measured "
            "from a fixed anchor, so consecutive runs tile exactly. 42 "
            "gives four evenly spaced runs per week"
        ),
    ),
    anchor: datetime = typer.Option(
        None,
        formats=INSTANT_FORMATS,
        help="Any instant sitting on a period boundary (default: Mon 18:00 UTC)",
    ),
    since_days: float = typer.Option(
        None,
        help=(
            "Ignore the schedule and include the last N days. For manually "
            "backfilling a missed run; repeated use re-sends content"
        ),
    ),
    file_prefix: str = typer.Option("newsletters", help="Filename prefix for the EPUB"),
    label: str = typer.Option(
        "newsletters-kindle", help="Gmail label to fetch emails from"
    ),
    gmail_address: str = typer.Option(
        None,
        envvar="NEWSLETTER_IMAP_USERNAME",
        help=(
            "Address of the newsletter mailbox (or set NEWSLETTER_IMAP_USERNAME). "
            "Use a dedicated account, not your primary one"
        ),
    ),
    gmail_app_password: str = typer.Option(
        None,
        envvar="NEWSLETTER_IMAP_APP_PASSWORD",
        help="Its app password (or set NEWSLETTER_IMAP_APP_PASSWORD)",
    ),
) -> None:
    """Fetch emails from Gmail by label and export as EPUB.

    By default the window is the most recently closed period of
    ``--window-hours``, measured from a fixed anchor rather than from the
    moment this runs. Consecutive digests therefore tile the calendar
    exactly: no newsletter is sent twice, and none is skipped, even when a
    scheduled run starts late.

    Requires Gmail IMAP access with an app password.
    Set NEWSLETTER_IMAP_USERNAME and NEWSLETTER_IMAP_APP_PASSWORD, or pass
    them as options. An app password opens the whole mailbox, so use an
    account that holds nothing but newsletters.
    """
    from unhook.gmail_epub_service import export_gmail_to_epub
    from unhook.gmail_service import GmailConfig, LabelNotFoundError

    # Validate required credentials
    if not gmail_address:
        typer.echo(
            "Error: Gmail address required. Set NEWSLETTER_IMAP_USERNAME env var",
            err=True,
        )
        raise typer.Exit(1)
    if not gmail_app_password:
        typer.echo(
            "Error: App password required. Set NEWSLETTER_IMAP_APP_PASSWORD env var",
            err=True,
        )
        raise typer.Exit(1)

    config = GmailConfig(
        email_address=gmail_address,
        app_password=gmail_app_password,
        label=label,
    )

    window = _resolve_window(since_days, window_hours, anchor)

    try:
        output_path = asyncio.run(
            export_gmail_to_epub(
                config=config,
                output_dir=output_dir,
                window=window,
                file_prefix=file_prefix,
            )
        )
    except LabelNotFoundError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(1) from exc

    if output_path:
        typer.echo(f"Saved EPUB to {output_path}")
    else:
        typer.echo("No emails found matching criteria. Skipping.", err=True)
        raise typer.Exit(0)


@app.command()
def substack_to_kindle(
    publications: str = typer.Option(
        None,
        envvar="SUBSTACK_PUBLICATIONS",
        help=(
            "Comma-separated publications to fetch: subdomain (thezvi), "
            "domain (www.astralcodexten.com), or full URL"
        ),
    ),
    output_dir: Path = typer.Option(Path("exports"), help="Directory to save EPUBs"),
    since_days: int = typer.Option(4, help="Only include posts from the last N days"),
    file_prefix: str = typer.Option("substack", help="Filename prefix for the EPUB"),
    substack_sid: str = typer.Option(
        None,
        envvar="SUBSTACK_SID",
        help="substack.sid session cookie to unlock paywalled posts (optional)",
    ),
    report_json: Path = typer.Option(
        None,
        help="Write a per-publication run report as JSON to this path",
    ),
) -> None:
    """Fetch recent posts from Substack publications and export as EPUB.

    Uses Substack's JSON API directly instead of newsletter emails.
    Set SUBSTACK_PUBLICATIONS to a comma-separated list of publications,
    and optionally SUBSTACK_SID to include paywalled posts you subscribe to.
    """
    from unhook.substack_service import export_substack_to_epub, parse_publications

    if not publications:
        typer.echo(
            "Error: publications required. Set SUBSTACK_PUBLICATIONS env var",
            err=True,
        )
        raise typer.Exit(1)

    publication_urls = parse_publications(publications)
    if not publication_urls:
        typer.echo("Error: no valid publications in list", err=True)
        raise typer.Exit(1)

    result = asyncio.run(
        export_substack_to_epub(
            publications=publication_urls,
            output_dir=output_dir,
            since_days=since_days,
            file_prefix=file_prefix,
            sid=substack_sid,
        )
    )

    for line in result.summary_lines():
        typer.echo(line)

    if report_json:
        report_json.parent.mkdir(parents=True, exist_ok=True)
        report_json.write_text(json.dumps(result.to_dict(), indent=2))
        typer.echo(f"Wrote run report to {report_json}")

    if result.output_path:
        typer.echo(f"Saved EPUB to {result.output_path}")
    else:
        typer.echo("No posts found matching criteria. Skipping.", err=True)
        raise typer.Exit(0)


@app.command()
def list_subscriptions(
    handle: str = typer.Option(
        None,
        help="Substack handle or profile URL (public subscriptions only)",
    ),
    substack_sid: str = typer.Option(
        None,
        envvar="SUBSTACK_SID",
        help=(
            "substack.sid session cookie (or set SUBSTACK_SID). Returns the "
            "full list, including subscriptions hidden from your profile"
        ),
    ),
    paid_tier_only: bool = typer.Option(
        False,
        "--paid-tier-only",
        help="Only list memberships with subscriber-only access",
    ),
) -> None:
    """List your Substack subscriptions to build SUBSTACK_PUBLICATIONS.

    With SUBSTACK_SID set this reads your full subscription list. With only
    a handle it reads the publicly visible subscriptions from that profile.

    The tier column reports whether subscriber-only posts are readable:
    ``paid`` for paid-tier access, ``comp`` when that access was comped
    rather than purchased, and ``free`` for free list members.
    """
    from unhook.substack_service import format_publications_value
    from unhook.substack_service import list_subscriptions as fetch_subscriptions

    if not handle and not substack_sid:
        typer.echo(
            "Error: pass --handle, or set SUBSTACK_SID for the full list",
            err=True,
        )
        raise typer.Exit(1)

    subscriptions = asyncio.run(fetch_subscriptions(handle=handle, sid=substack_sid))

    if paid_tier_only:
        subscriptions = [sub for sub in subscriptions if sub.has_paid_tier_access]

    if not subscriptions:
        typer.echo("No subscriptions found.", err=True)
        raise typer.Exit(0)

    for subscription in subscriptions:
        if subscription.has_paid_tier_access:
            tier = "comp" if subscription.is_comped else "paid"
        else:
            tier = "free"
        host = subscription.base_url.removeprefix("https://")
        typer.echo(f"  {tier:5}  {subscription.name:<34.34}  {host}")

    typer.echo(f"\n{len(subscriptions)} subscription(s).")
    typer.echo("\nSUBSTACK_PUBLICATIONS value:")
    typer.echo(format_publications_value(subscriptions))


if __name__ == "__main__":
    app()  # pragma: no cover
