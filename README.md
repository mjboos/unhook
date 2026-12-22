# Unhook

Information on the internet often comes via a trade: give away your attentional agency and get interesting info. But you get hooked on feeds. Attention is your scarcest resource.

Unhook helps you reclaim your attention from social media and newsletters by periodically fetching content, filtering it, and compiling it into digestible EPUB digests you can read on your e-reader — on your own terms, without the endless scroll.

## How it works

1. **Feed fetching** — Fetch your Bluesky timeline (or author feed) and save posts to parquet files. Self-threads by the same author are detected and consolidated automatically.
2. **EPUB creation** — Convert fetched posts into an EPUB file, with images compressed and embedded. Posts are filtered by minimum length and sorted by date. Reposts are included separately with a higher length threshold. Quoted posts are inlined.
3. **Newsletter digests** — Fetch emails from a Gmail label via IMAP and export them as an EPUB, with inline and external images embedded. Newsletter boilerplate and tracking pixels are stripped.
4. **Kindle delivery** — Scheduled GitHub Actions workflows email EPUB digests to your Kindle address.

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
NEWSLETTER_IMAP_USERNAME=your-newsletter-account@gmail.com
NEWSLETTER_IMAP_APP_PASSWORD=its-app-password
```

An app password opens the whole mailbox, so use a separate account that only receives newsletters. See [docs/email_setup.md](docs/email_setup.md).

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

### Export the timeline for an agent

Writes one closed window of your timeline to JSON, with no model call: every post with its full text and URL, the links people shared grouped by URL with everyone who shared each, and busy conversations in full.

```console
$ uv run unhook bsky-export                            # last closed week, Mon 18:00 -> Mon 18:00 UTC
$ uv run unhook bsky-export --window-hours 84          # last closed half-week
$ uv run unhook bsky-export --as-of 2026-12-15         # the week that had last closed on that date
$ uv run unhook bsky-export --output week.json         # default: exports/bluesky-week-<end date>.json
```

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

- `NEWSLETTER_IMAP_USERNAME`, `NEWSLETTER_IMAP_APP_PASSWORD`: The Gmail account that receives your newsletters
- `OUTBOUND_SMTP_USERNAME`, `OUTBOUND_SMTP_PASSWORD`: The account or provider that sends the files
- `OUTBOUND_FROM`: The sender's email address, which must be on Amazon's list of approved senders
- `EXPORT_RECIPIENT`: Where to send the Bluesky raw export
- `AMAZON_KINDLE_ADDRESS`: Your Kindle send-to-Kindle email address
- `BLUESKY_HANDLE`: Your Bluesky handle (only needed for Bluesky workflows)
- `BLUESKY_APP_PASSWORD`: Bluesky app password (only needed for Bluesky workflows)

Don't use your primary email account's password for any of these. [docs/email_setup.md](docs/email_setup.md) explains the setup, including how to send through a provider other than Gmail. Run `email-check.yml` to try the credentials.

### 3) What each workflow does

- **`test.yml`** (push/PR to `main`): Runs tests and pre-commit checks on CI. No secrets required.
- **`integration.yml`** (manual only): Fetches Bluesky posts and exports an EPUB for smoke testing. Requires `BLUESKY_HANDLE` and `BLUESKY_APP_PASSWORD`.
- **`kindle.yml`** (scheduled + manual): On Monday and Thursday at 18:00 UTC, fetches Bluesky posts, builds an EPUB, and emails it to your Kindle. Requires the Bluesky secrets, the `OUTBOUND_*` secrets and `AMAZON_KINDLE_ADDRESS`.
- **`gmail-kindle.yml`** (scheduled + manual): Four times a week, builds an EPUB from the newsletters under a Gmail label and emails it to your Kindle. Requires the `NEWSLETTER_IMAP_*` and `OUTBOUND_*` secrets and `AMAZON_KINDLE_ADDRESS`.
- **`bsky-export.yml`** (manual only): Emails the last closed half-week of your Bluesky timeline as JSON to `EXPORT_RECIPIENT`. Requires the Bluesky and `OUTBOUND_*` secrets.
- **`email-check.yml`** (manual, and on branches that change it): Reads the newsletter label and sends made-up files to both recipients, to try the credentials.
- **`substack-kindle.yml`** (manual only): Fetches recent posts from the Substack publications listed in the `SUBSTACK_PUBLICATIONS` repository variable, builds an EPUB, and emails it to your Kindle. Requires the `OUTBOUND_*` secrets and `AMAZON_KINDLE_ADDRESS`; set the optional `SUBSTACK_SID` secret to include subscriber-only posts you have access to.

Both `kindle.yml` and `substack-kindle.yml` also support manual runs via **Run workflow** with custom inputs (for example `since_days` or `publications`).

## Development

See [CLAUDE.md](CLAUDE.md) for development setup, commands, and architecture details.

## Notes on Bluesky self-thread detection

See `docs/self_thread_research.md` for details on how reply metadata appears in Bluesky feed items and how that affects self-thread extraction from the fetched timeline.
