# Unhook

Information on the internet often comes via a trade: give away your attentional agency and get interesting info. But you get hooked on feeds. Attention is your scarcest resource.

Unhook helps you reclaim your attention from social media and newsletters by periodically fetching content, filtering it, and compiling it into digestible EPUB digests you can read on your e-reader — on your own terms, without the endless scroll.

## How it works

1. **Feed fetching** — Fetch your Bluesky timeline (or author feed) and save posts to parquet files. Self-threads by the same author are detected and consolidated automatically.
2. **EPUB creation** — Convert fetched posts into an EPUB file, with images compressed and embedded. Posts are filtered by minimum length and sorted by date. Reposts are included separately with a higher length threshold. Quoted posts are inlined.
3. **Weekly Bluesky digest** — One call to a cheap Gemini model gathers a week of your timeline on AI and research: topics with a sentence or two each, the papers people shared, and posts on research methods and statistics. In-depth conversations and posts about people's own AI/ML/data-science workflows are reprinted in full, and news articles get one line each. Every link comes with who shared it and, if they gave an opinion, one sentence on what they think of it. Personal posts, jokes and memes are left out.
4. **Newsletter digests** — Fetch emails from a Gmail label via IMAP and export them as an EPUB, with inline and external images embedded. Newsletter boilerplate and tracking pixels are stripped.
5. **Kindle delivery** — Scheduled GitHub Actions workflows email EPUB digests to your Kindle address.

## Installation

Requires Python 3.12 or newer. Install dependencies using [uv](https://docs.astral.sh/uv/):

```console
$ pipx install uv
$ uv sync
```

## Configuration

### Bluesky credentials

Create a `.env` file with your Bluesky credentials:

```
BLUESKY_HANDLE=your-handle.bsky.social
BLUESKY_APP_PASSWORD=your-app-password
```

Generate an app password at: https://bsky.app/settings/app-passwords

### Gmail credentials (for newsletter digests)

Set these environment variables (or pass them as CLI options):

```
SMTP_USERNAME=your-gmail@gmail.com
GAPPPWD=your-gmail-app-password
```

## Usage

### Fetch Bluesky timeline

```console
$ uv run unhook fetch                                  # saves to YYYY-MM-DD.parquet (100 posts, last 7 days)
$ uv run unhook fetch --limit 50                       # fetch 50 posts
$ uv run unhook fetch --since-days 3                   # only posts from last 3 days
$ uv run unhook fetch --since-days 0                   # disable date filtering
$ uv run unhook fetch --feed author                    # fetch only your own posts
$ uv run unhook fetch --output my-feed.parquet         # custom filename
```

### Export Bluesky posts to EPUB

```console
$ uv run unhook export-epub                            # exports to exports/ directory
$ uv run unhook export-epub --limit 200                # fetch up to 200 posts
$ uv run unhook export-epub --min-length 100           # minimum post length (characters)
$ uv run unhook export-epub --repost-min-length 300    # minimum repost length
$ uv run unhook export-epub --file-prefix my-digest    # custom filename prefix
$ uv run unhook export-epub --output-dir ./out         # custom output directory
```

### Export a week for an agent

Writes a week of your timeline to JSON, with no model call: every post with its full text and URL, the links people shared grouped by URL with everyone who shared each, and busy conversations in full. Meant for an agent (or a script) that writes its own report.

```console
$ uv run unhook bsky-export                            # last closed week, Mon 18:00 -> Mon 18:00 UTC
$ uv run unhook bsky-export --since-days 7             # trailing 7 days instead
$ uv run unhook bsky-export --output week.json         # default: exports/bluesky-week-<end date>.json
```

### Weekly Bluesky digest

Needs a Gemini API key (from Google AI Studio) in `GEMINI_API_KEY`, in addition to the Bluesky credentials.

```console
$ uv run unhook bsky-digest                            # last closed week (Mon 18:00 to Mon 18:00 UTC)
$ uv run unhook bsky-digest --since-days 3             # backfill: the last 3 days instead
$ uv run unhook bsky-digest --dry-run                  # write the prompt to exports/, call no model
$ uv run unhook bsky-digest --report-json run.json     # save the model's choices, to tune the prompt
$ uv run unhook bsky-digest --model gemini-3.5-flash-lite   # or set GEMINI_MODEL
```

The digest has a chapter each for topics (with blog posts and tools), papers and research, discussions, AI/ML workflow posts and news. The model only picks posts by ID and writes the short summaries; every post, conversation, name and link in the book is copied from Bluesky's data.

### Export Gmail newsletters to EPUB

```console
$ uv run unhook gmail-to-kindle                        # fetch from "newsletters-kindle" label
$ uv run unhook gmail-to-kindle --label newsletters    # custom Gmail label
$ uv run unhook gmail-to-kindle --since-days 4         # emails from last 4 days
$ uv run unhook gmail-to-kindle --output-dir ./out     # custom output directory
```

## Using GitHub Actions in your fork

After forking this repo, workflows run in your fork context, so you must configure your own secrets.

### 1) Enable workflows in your fork

In your fork, open **Actions** and enable workflows if GitHub prompts you.

### 2) Add repository secrets

Go to **Settings → Secrets and variables → Actions → New repository secret** and add:

- `SMTP_USERNAME`: Gmail address used to send mail (for example `you@gmail.com`)
- `GAPPPWD`: Gmail app password for that sender account
- `AMAZON_KINDLE_ADDRESS`: Your Kindle send-to-Kindle email address
- `BLUESKY_HANDLE`: Your Bluesky handle (only needed for Bluesky workflows)
- `BLUESKY_APP_PASSWORD`: Bluesky app password (only needed for Bluesky workflows)
- `GAPI`: Gemini API key (only needed for the Bluesky digest; the workflows pass it to the CLI as `GEMINI_API_KEY`). To use a different model than the default, set a `GEMINI_MODEL` repository variable

### 3) What each workflow does

- **`test.yml`** (push/PR to `main`): Runs tests and pre-commit checks on CI. No secrets required.
- **`integration.yml`** (manual only): Fetches Bluesky posts and exports an EPUB for smoke testing. Requires `BLUESKY_HANDLE` and `BLUESKY_APP_PASSWORD`.
- **`kindle.yml`** (scheduled + manual): Every Monday at 18:00 UTC, builds the weekly Bluesky digest for the week just ended and emails it to your Kindle. Requires all Bluesky + Gmail/Kindle secrets and `GAPI`.
- **`bsky-export-test.yml`** (on push to a branch, when the file itself or `bsky_export.py` changes): Exports the last closed week of the timeline as JSON and emails it to the sender's own address, to try the export on real data before merging. Requires `BLUESKY_HANDLE`, `BLUESKY_APP_PASSWORD`, `SMTP_USERNAME` and `GAPPPWD`.
- **`substack-kindle.yml`** (scheduled + manual): Daily at 18:00 UTC, fetches recent posts from the Substack publications listed in the `SUBSTACK_PUBLICATIONS` repository variable, builds an EPUB, and emails it to your Kindle. Requires `SMTP_USERNAME`, `GAPPPWD`, `AMAZON_KINDLE_ADDRESS`; set the optional `SUBSTACK_SID` secret to include subscriber-only posts you have access to.

Both `kindle.yml` and `substack-kindle.yml` also support manual runs via **Run workflow** with custom inputs (for example `since_days` or `publications`).

Newsletters can also be pulled from a Gmail label with `unhook gmail-to-kindle`, but no workflow runs it on a schedule — the Substack API path replaced it.

## Development

See [CLAUDE.md](CLAUDE.md) for development setup, commands, and architecture details.

## Notes on Bluesky self-thread detection

See `docs/self_thread_research.md` for details on how reply metadata appears in Bluesky feed items and how that affects self-thread extraction from the fetched timeline.
