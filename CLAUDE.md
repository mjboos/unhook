# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Unhook is a tool designed to help users reclaim their attention from social media feeds and newsletters by periodically fetching content, filtering it based on preferences, and creating digestible EPUB summaries for e-readers. The architecture:

1. **Feed fetching**: Fetch Bluesky timeline or author feed posts, with self-thread detection and consolidation, and save to parquet files
2. **EPUB creation**: Filter posts by length, deduplicate, handle reposts and quoted posts, download and compress images, and export as EPUB
3. **Newsletter digests**: Fetch newsletters from a Gmail label and export as EPUB (`gmail-to-kindle`) — this is the scheduled path. A Substack JSON API path (`substack-to-kindle`) exists for manual use, but cannot be scheduled on GitHub Actions: Cloudflare returns 403 for every `*.substack.com` publication from runner IPs
4. **Kindle delivery**: Scheduled GitHub Actions workflows email EPUBs to a Kindle address (weekly for Bluesky, four times a week for newsletters)

## Development Setup

Install dependencies using uv:
```bash
uv sync
```

Install pre-commit hooks:
```bash
uv run pre-commit install
```

Configure Bluesky credentials in `.env` file:
```bash
BLUESKY_HANDLE=your-handle.bsky.social
BLUESKY_APP_PASSWORD=your-app-password
```

Generate an app password at: https://bsky.app/settings/app-passwords

For Gmail/newsletter features, set environment variables:
```bash
NEWSLETTER_IMAP_USERNAME=your-newsletter-account@gmail.com
NEWSLETTER_IMAP_APP_PASSWORD=its-app-password
```

## Commands

### Fetching Bluesky Timeline
Fetch recent posts from your Bluesky timeline and save to parquet:
```bash
uv run unhook fetch                                  # saves to YYYY-MM-DD.parquet (100 posts, last 7 days)
uv run unhook fetch --limit 50                       # fetch 50 posts
uv run unhook fetch --since-days 3                   # only posts from last 3 days
uv run unhook fetch --since-days 0                   # disable date filtering
uv run unhook fetch --feed author                    # fetch only your own posts
uv run unhook fetch --output my-feed.parquet         # custom filename
```

### Exporting to EPUB
Export Bluesky posts as an EPUB file:
```bash
uv run unhook export-epub                            # exports to exports/ directory
uv run unhook export-epub --limit 200                # fetch up to 200 posts
uv run unhook export-epub --min-length 100           # minimum post length (characters)
uv run unhook export-epub --repost-min-length 300    # minimum repost length
uv run unhook export-epub --file-prefix my-digest    # custom filename prefix
uv run unhook export-epub --output-dir ./out         # custom output directory
```

### Exporting the Timeline for an Agent
Write one closed window of the timeline to JSON, with no model call, for an
agent or script to read:
```bash
uv run unhook bsky-export                            # last closed week, Mon 18:00 -> Mon 18:00 UTC
uv run unhook bsky-export --window-hours 84          # last closed half-week
uv run unhook bsky-export --as-of 2026-12-15         # backfill: the window last closed at that moment
uv run unhook bsky-export --since-days 7             # trailing 7 days instead
uv run unhook bsky-export --output week.json         # default: exports/bluesky-week-<end date>.json
```

The file holds the posts with full text and web URLs (reposts merged,
self-threads folded in, quoted text inlined), the links they share grouped
by normalised URL with everyone who shared each, and busy conversations
fetched in full. An `about` field in the file describes it.

`--as-of` picks the same fixed window a run at that moment would have used,
so a backfill neither overlaps nor leaves a gap. Prefer it to
`--since-days`.

### Gmail to Kindle EPUB
Fetch emails from a Gmail label and export as EPUB. This is the scheduled
newsletter path (`gmail-kindle.yml`, four times a week), since Substack
emails reach the inbox without passing Cloudflare's bot challenge:
```bash
uv run unhook gmail-to-kindle                        # current 42h digest period
uv run unhook gmail-to-kindle --label newsletters    # custom Gmail label
uv run unhook gmail-to-kindle --window-hours 84      # twice-weekly period instead
uv run unhook gmail-to-kindle --since-days 4         # backfill a missed run
uv run unhook gmail-to-kindle --output-dir ./out     # custom output directory
```

The window is the most recently closed period of `--window-hours`,
measured from a fixed anchor (`window.py`) rather than from the moment the
job runs. Consecutive digests therefore tile the calendar exactly — no
newsletter is sent twice and none is skipped — with no record kept of what
was already sent, and without drifting when a scheduled run starts late.
At the default 42 hours the boundaries fall on Monday 18:00, Wednesday
12:00, Friday 06:00 and Sunday 00:00 UTC in perpetuity, since four periods
make exactly one week.

The period is kept short because of size: Gmail rejects a message over
25 MB (`552 5.3.4`), which is about 18 MB of base64-encoded EPUB, and a
half-week of image-heavy newsletters exceeded that. As a safety net,
`export_gmail_to_epub` rebuilds any EPUB over `MAX_EPUB_BYTES` without
images, so an unusually heavy period arrives text-only instead of not at
all.

`--since-days` overrides the schedule with a plain trailing window. It is
for backfilling a window a missed run left behind; repeated use re-sends
content. A run that never happens is the one case this design cannot
recover on its own — that is the price of keeping no state.

### Substack to Kindle EPUB
Fetch recent posts from Substack publications via their JSON API and export
as EPUB. Manual use only — see the workflow note below on why this cannot
run on GitHub Actions:
```bash
uv run unhook substack-to-kindle --publications "thezvi, www.astralcodexten.com"
uv run unhook substack-to-kindle --since-days 7      # posts from last 7 days
uv run unhook substack-to-kindle --output-dir ./out  # custom output directory
uv run unhook substack-to-kindle --report-json run.json  # per-publication report
```
Every run prints how many publications were reached, by which route
(JSON API or RSS feed), and names any that contributed nothing.
Publications accept a bare subdomain (`thezvi`), domain, or full URL.
Set `SUBSTACK_PUBLICATIONS` (comma-separated list) and optionally
`SUBSTACK_SID` (the `substack.sid` browser cookie, to include paywalled
posts from subscribed publications) instead of passing options.

`SUBSTACK_SID` only unlocks paywalled posts on the JSON API path. It does
not affect Cloudflare's bot challenge (verified: the challenge is decided
before the cookie is read), and it does not unlock the RSS fallback, where
Substack serves subscriber-only posts as a "Read more" teaser and gates
full text behind a per-user private feed URL. Those teasers are detected
and dropped rather than published as near-empty chapters.

### Listing Substack Subscriptions
Discover subscriptions to build the `SUBSTACK_PUBLICATIONS` value:
```bash
uv run unhook list-subscriptions --handle @yourhandle   # public subscriptions only
SUBSTACK_SID=... uv run unhook list-subscriptions       # full list, including hidden
uv run unhook list-subscriptions --handle @you --paid-tier-only
```
Prints each subscription with its tier plus a ready-to-paste
`SUBSTACK_PUBLICATIONS` value. The authenticated path is preferred when
`SUBSTACK_SID` is set, since the public profile omits subscriptions hidden
from the profile.

The tier column reports whether subscriber-only posts are readable, not
whether money changed hands: `paid` for paid-tier access, `comp` when that
access was comped, and `free` for free list members.

### Testing
Run all tests with coverage:
```bash
uv run pytest --cov src
```

Run tests excluding integration tests (faster):
```bash
uv run pytest --cov src -m "not integration"
```

Run only integration tests (requires credentials):
```bash
uv run pytest -m integration
```

Run tests via tox:
```bash
uv run tox
```

Run a single test file:
```bash
uv run pytest tests/test_cmd.py
```

Run a specific test:
```bash
uv run pytest tests/test_cmd.py::test_main_succeeds
```

### Linting and Formatting
Format code:
```bash
uv run ruff format
```

Lint code:
```bash
uv run ruff check
```

Auto-fix linting issues:
```bash
uv run ruff check --fix
```

Run all pre-commit checks:
```bash
uv run pre-commit run -a
```

Or via tox:
```bash
uv run tox -e pre-commit
```

## Code Architecture

### Entry Point
- CLI entry point: `src/unhook/cmd.py` using Typer framework
- Console script: `unhook` command defined in `pyproject.toml`
- Commands:
  - `fetch`: Fetch Bluesky timeline posts and save to parquet
  - `export-epub`: Fetch posts and export as EPUB with images
  - `bsky-export`: One closed window of the timeline as JSON, for an agent to read
  - `gmail-to-kindle`: Fetch Gmail emails by label and export as EPUB
  - `substack-to-kindle`: Fetch Substack posts via JSON API and export as EPUB
  - `list-subscriptions`: List Substack subscriptions to build `SUBSTACK_PUBLICATIONS`

### Project Structure
- `src/unhook/`: Main source code
  - `cmd.py`: CLI commands using Typer
  - `feed.py`: Bluesky feed fetching, self-thread detection, and thread consolidation
  - `post_content.py`: Post content extraction, deduplication, link facet handling, and quote post inlining
  - `constants.py`: Bluesky API type constants and helpers
  - `epub_builder.py`: EPUB file builder for Bluesky posts (markdown to HTML, image embedding)
  - `epub_service.py`: Orchestrates feed fetching, image downloading/compression, repost handling, and EPUB export
  - `digest_collect.py`: Posts with IDs (reposts merged, self-threads folded in), shared links grouped by normalised URL, and full conversations from `get_post_thread`
  - `bsky_export.py`: What `digest_collect` gathers for a window, as JSON
  - `gmail_service.py`: Gmail IMAP client for fetching emails by label, filtered to an exact `Window` (IMAP `SINCE` is only date-granular, so it serves as a coarse prefilter)
  - `window.py`: Digest windows that tile the calendar from a fixed anchor, so a stateless digest neither repeats nor skips content
  - `email_content.py`: Email content parsing (HTML/text bodies, inline images, external image extraction)
  - `gmail_epub_service.py`: Gmail-to-EPUB pipeline (HTML sanitization, boilerplate stripping, image handling, EPUB building)
  - `substack_service.py`: Substack JSON API client (archive + post fetching, paywall detection, subscription discovery) reusing the email EPUB pipeline. Falls back to a publication's RSS feed (`/feed`) when the JSON API is blocked, and returns a `DigestResult` naming which publications were reached and which contributed nothing
- `tests/`: Test files mirroring source structure
  - `conftest.py`: Shared fixtures (`make_post`, `make_repost`, `make_post_mock`, `mock_env_vars`, etc.)
- `docs/`: Documentation
  - `email_setup.md`: Which account and secret each workflow uses, how to switch accounts, and what the reader of the Bluesky export can rely on
  - `self_thread_research.md`: Research notes on Bluesky reply metadata for thread detection
- `.github/workflows/`: CI/CD workflows
  - `test.yml`: Runs tests and pre-commit on push/PR to main (Ubuntu + Windows, Python 3.12)
  - `integration.yml`: Manual dispatch for Bluesky integration test with EPUB export
  - `kindle.yml`: Weekly Bluesky EPUB to Kindle (Saturday 18:00 UTC)
  - `bsky-export.yml`: Emails the last closed 84-hour window of the timeline as JSON to `EXPORT_RECIPIENT`. Manual dispatch only until a schedule is agreed. It keeps no state: before sending, it asks the Actions API whether a green run already sent the window. The repository is public, so the export is mailed, never uploaded as an artifact, and the log shows only counts
  - `email-check.yml`: Tries the mail credentials with made-up files. Also runs on a push to any branch but `main` that changes the file, since dispatch only works for files on `main`
  - `gmail-kindle.yml`: Newsletter EPUB to Kindle from a Gmail label. The scheduled newsletter path. Its four cron entries (Monday 18:00, Wednesday 12:00, Friday 06:00 and Sunday 00:00 UTC) are exactly 42 hours apart all the way round the week, matching `WINDOW_HOURS`, so the digest windows tile the week without overlap or gaps. Change one and you must change the others; a `concurrency` group keeps a manual dispatch from racing the cron
  - `substack-kindle.yml`: Substack API EPUB to Kindle, **manual dispatch only**. Cloudflare returns 403 for every `*.substack.com` publication from GitHub-hosted runner IPs, which silently dropped 68 of 104 publications. Measured from a runner: no client-side mitigation changes this — not cipher ordering, browser headers, Chrome TLS/HTTP2 impersonation via `curl_cffi`, nor the RSS feed, which is challenged identically. Custom-domain publications (~34 of the list) are served from their own Cloudflare zones and still work, so dispatch remains useful for those. The run writes a per-publication report, prints it to the job summary, and fails when fewer than `MIN_REACHED_FRACTION` of publications were reachable. `SINCE_DAYS` must match the cadence — the pipeline keeps no record of what it already sent, so a wider window re-sends posts
- `.env`: Credentials (not committed to git)
- Minimum Python version: 3.12

### Key Dependencies
- `atproto`: Official AT Protocol/Bluesky Python SDK for API access
- `python-dotenv`: Environment variable management
- `pandas`: Data manipulation and parquet file I/O
- `pyarrow`: Parquet format support
- `typer`: CLI framework
- `ebooklib`: EPUB file generation
- `bleach`: HTML sanitization for EPUB content
- `markdown2`: Markdown to HTML conversion for post text
- `httpx`: Async HTTP client for image downloading
- `pillow`: Image compression and format conversion for EPUB

### Authentication
- Bluesky: Uses app passwords (not main account password), loaded from `.env` via `python-dotenv`
- Gmail: Uses app passwords via IMAP (`NEWSLETTER_IMAP_USERNAME` + `NEWSLETTER_IMAP_APP_PASSWORD`)
- Workflows never hold a credential of the primary email account; it only receives. Reading and sending have separate secrets (`NEWSLETTER_IMAP_*`, `OUTBOUND_*`), each passed only to the step that needs it. Third-party actions are pinned to commit SHAs. See `docs/email_setup.md`
- `fetch_feed_posts()` in `feed.py` handles Bluesky authentication and API calls
- `GmailService` in `gmail_service.py` handles Gmail IMAP connection

### Data Flow
- **Bluesky → EPUB**: `fetch_feed_posts()` → self-thread detection → thread consolidation → repost separation → `map_posts_to_content()` → length filtering → image download/compression → `EpubBuilder.build()`
- **Gmail → EPUB**: `GmailService.fetch_emails_by_label()` → `parse_raw_email()` → HTML sanitization (strip styles/scripts/boilerplate/tracking pixels) → image download → CID/URL replacement → `EmailEpubBuilder.build()`
- Posts saved as parquet files with nested post data (one row per feed item)

### Code Quality Requirements
- Coverage requirement: 90% minimum (configured in pyproject.toml)
- Ruff for linting and formatting (line length: 88, target: py312)
- Ruff lint rules: E, F, W, I, N, UP
- Pre-commit hooks enforce: formatting, linting, secret detection (gitleaks), large file check, TOML/YAML validation, trailing whitespace, end-of-file newlines
- Integration tests marked with `@pytest.mark.integration` (can be skipped)
- All commands use `uv run` to ensure proper virtual environment activation
- Build system: hatchling

## Agent Instructions

- **Always use `uv run` to run Python commands** — never invoke `python`, `pytest`, `ruff`, or other Python tools directly. Use `uv run python`, `uv run pytest`, `uv run ruff`, etc. This ensures the correct virtual environment and dependencies are used.
