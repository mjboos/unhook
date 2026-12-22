# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Unhook is a tool designed to help users reclaim their attention from social media feeds and newsletters by periodically fetching content, filtering it based on preferences, and creating digestible EPUB summaries for e-readers. The architecture:

1. **Feed fetching**: Fetch Bluesky timeline or author feed posts, with self-thread detection and consolidation, and save to parquet files
2. **EPUB creation**: Filter posts by length, deduplicate, handle reposts and quoted posts, download and compress images, and export as EPUB
3. **Weekly Bluesky digest**: One Gemini call sorts a week of timeline posts on AI and research into topics with short summaries, and picks papers and research posts, in-depth conversations, AI/ML workflow posts and news articles (links with their sharers and one sentence on what they said, if anything); `bsky-digest` builds a sectioned EPUB from the answer. This replaced the plain Bluesky EPUB in the scheduled workflow
4. **Newsletter digests**: Fetch newsletters from a Gmail label and export as EPUB (`gmail-to-kindle`) — this is the scheduled path. A Substack JSON API path (`substack-to-kindle`) exists for manual use, but cannot be scheduled on GitHub Actions: Cloudflare returns 403 for every `*.substack.com` publication from runner IPs
5. **Kindle delivery**: Scheduled GitHub Actions workflows email EPUBs to a Kindle address (weekly for the Bluesky digest, four times a week for newsletters)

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

For the weekly Bluesky digest, also set a Gemini API key (Google AI Studio):
```bash
GEMINI_API_KEY=your-gemini-api-key
GEMINI_MODEL=gemini-3.8-flash          # optional; this is the default
```

For Gmail/newsletter features, set environment variables:
```bash
SMTP_USERNAME=your-gmail@gmail.com
GAPPPWD=your-gmail-app-password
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

### Exporting a Week for an Agent
Write a week of the timeline to JSON, with no model call, for an agent or
script to read:
```bash
uv run unhook bsky-export                            # last closed week, Mon 18:00 -> Mon 18:00 UTC
uv run unhook bsky-export --since-days 7             # trailing 7 days instead
uv run unhook bsky-export --output week.json         # default: exports/bluesky-week-<end date>.json
```

The file holds the posts with full text and web URLs (reposts merged,
self-threads folded in, quoted text inlined), the links they share grouped
by normalised URL with everyone who shared each (`kind` is `paper` or
`news` when the site makes that plain), and busy conversations fetched in
full. It is `digest_collect`'s output written out as plain data
(`bsky_export.py`); an `about` field in the file describes it.

### Weekly Bluesky Digest
Summarise the week's timeline with one Gemini call and export a sectioned
EPUB. This is what `kindle.yml` sends every Monday:
```bash
uv run unhook bsky-digest                            # last closed week, Mon 18:00 -> Mon 18:00 UTC
uv run unhook bsky-digest --since-days 3             # backfill a missed run
uv run unhook bsky-digest --dry-run                  # write the prompt to exports/, no model call
uv run unhook bsky-digest --report-json run.json     # model's plan + what each ID refers to
uv run unhook bsky-digest --model gemini-3.5-flash-lite
uv run unhook bsky-digest --min-replies 5 --max-threads 25   # which conversations are fetched
```

The window uses the same fixed-anchor tiling as the newsletter digest
(`window.py`), with 168-hour periods, so each post is sent exactly once.

The model never reproduces content. Every post, link and conversation gets
a short ID (`P12`, `L3`, `T2`); the model answers with a `DigestPlan` that
cites IDs and adds only the texts it must write, kept short on purpose:
topic summaries of a sentence or two, a link's `reaction` (what its sharers
think of it, in one sentence, never what it says; empty if they gave no
opinion), discussion titles and one-sentence summaries. A link's
description is the site's own blurb, shown for papers only. The prompt
tags links whose site gives them away (`link_kind`: `NEWS_HOSTS`,
`PAPER_HOSTS` and path rules) as `Kind: paper` or `Kind: news`.
`clean_plan` drops IDs the model invented, places each link once, papers
first, and moves news-outlet links into the news list wherever the model
filed them. Names, quotes, links and full conversations in the EPUB come
from Bluesky's data.

The digest focuses on AI and on research. Sections: topics (with blog
posts, essays and tools), papers and research (papers, then research
posts reprinted in full), discussions, AI/ML workflow posts, and news
articles at one line each. Jokes, memes and personal posts are left out.

Conversations are fetched in full with `get_post_thread`, because the
timeline only shows replies from people you follow. Candidates are window
posts with at least `--min-replies` replies plus roots of conversations
your network replied in; the latter rank first.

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
  - `bsky-digest`: Weekly Bluesky digest, clustered and summarised by Gemini
  - `bsky-export`: A week of the timeline as JSON, for an agent to read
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
  - `digest_collect.py`: Bluesky digest inputs: posts with IDs (reposts merged, self-threads folded in), shared links grouped by normalised URL (link cards, text links and quoted posts), and full conversations from `get_post_thread`
  - `digest_llm.py`: The single Gemini call (`google-genai`, structured output into the `DigestPlan` pydantic schema), the prompt, and `clean_plan`
  - `digest_epub.py`: Sectioned digest EPUB (overview, topics, papers and research, discussions, AI/ML workflows, news)
  - `digest_service.py`: Digest orchestration, size fallback, run report
  - `bsky_export.py`: The week's posts, links and conversations as JSON, with no model call
  - `gmail_service.py`: Gmail IMAP client for fetching emails by label, filtered to an exact `Window` (IMAP `SINCE` is only date-granular, so it serves as a coarse prefilter)
  - `window.py`: Digest windows that tile the calendar from a fixed anchor, so a stateless digest neither repeats nor skips content
  - `email_content.py`: Email content parsing (HTML/text bodies, inline images, external image extraction)
  - `gmail_epub_service.py`: Gmail-to-EPUB pipeline (HTML sanitization, boilerplate stripping, image handling, EPUB building)
  - `substack_service.py`: Substack JSON API client (archive + post fetching, paywall detection, subscription discovery) reusing the email EPUB pipeline. Falls back to a publication's RSS feed (`/feed`) when the JSON API is blocked, and returns a `DigestResult` naming which publications were reached and which contributed nothing
- `tests/`: Test files mirroring source structure
  - `conftest.py`: Shared fixtures (`make_post`, `make_repost`, `make_post_mock`, `mock_env_vars`, etc.)
- `docs/`: Documentation
  - `self_thread_research.md`: Research notes on Bluesky reply metadata for thread detection
- `.github/workflows/`: CI/CD workflows
  - `test.yml`: Runs tests and pre-commit on push/PR to main (Ubuntu + Windows, Python 3.12)
  - `integration.yml`: Manual dispatch for Bluesky integration test with EPUB export
  - `kindle.yml`: Weekly Bluesky digest to Kindle, Monday 18:00 UTC, the boundary of the 168-hour digest window. Needs the `GAPI` secret (passed to the CLI as `GEMINI_API_KEY`); an optional `GEMINI_MODEL` repository variable overrides the model. A failed run can be re-dispatched any time before the next Monday and rebuilds the same week
  - `bsky-export-test.yml`: Test run of `bsky-export` on real data. Runs on a push to any branch but `main` that changes the workflow file itself or `bsky_export.py` (dispatch only works for files on `main`), and emails the JSON to the sender's own address. The repository is public, so the export is mailed, never uploaded as an artifact, and the log shows only counts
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
- `google-genai`: Gemini API client for the Bluesky digest

### Authentication
- Bluesky: Uses app passwords (not main account password), loaded from `.env` via `python-dotenv`
- Gmail: Uses app passwords via IMAP (SMTP_USERNAME + GAPPPWD environment variables)
- Gemini: `GEMINI_API_KEY`, read by `google-genai` itself (the GitHub secret is named `GAPI`)
- `fetch_feed_posts()` in `feed.py` handles Bluesky authentication and API calls
- `GmailService` in `gmail_service.py` handles Gmail IMAP connection

### Data Flow
- **Bluesky → EPUB**: `fetch_feed_posts()` → self-thread detection → thread consolidation → repost separation → `map_posts_to_content()` → length filtering → image download/compression → `EpubBuilder.build()`
- **Bluesky → digest**: `fetch_feed_posts(since=window.start)` → `collect_posts()` → `group_links()` → `select_thread_roots()` → `fetch_threads()` → `build_prompt()` → `GeminiSummarizer.summarize()` → `clean_plan()` → `assemble_digest()` → image download → `DigestEpubBuilder.build()`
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
