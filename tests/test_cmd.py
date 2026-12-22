"""Test cases for the __main__ module."""

import json
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pandas as pd
import pytest
import typer
from ebooklib import ITEM_DOCUMENT, epub
from typer.testing import CliRunner

from unhook.cmd import app, main
from unhook.substack_service import DigestResult


@pytest.fixture
def runner() -> CliRunner:
    """Fixture for invoking command-line interfaces."""
    return CliRunner()


@pytest.fixture
def sample_posts():
    """Sample posts data."""
    created_at = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    long_body_1 = "Test post 1 " + "x" * 110
    long_body_2 = "Test post 2 " + "y" * 115
    return [
        {
            "post": {
                "uri": "at://did:plc:test/app.bsky.feed.post/1",
                "author": {"handle": "user.bsky.social"},
                "record": {"text": long_body_1, "created_at": created_at},
                "embed": {
                    "images": [
                        {
                            "fullsize": "https://example.com/image1.jpg",
                            "thumb": "https://example.com/thumb1.jpg",
                        }
                    ]
                },
            }
        },
        {
            "post": {
                "uri": "at://did:plc:test/app.bsky.feed.post/2",
                "author": {"handle": "user.bsky.social"},
                "record": {"text": long_body_2, "created_at": created_at},
                "embed": {
                    "images": [
                        {
                            "fullsize": "https://example.com/image2.jpg",
                            "thumb": "https://example.com/thumb2.jpg",
                        }
                    ]
                },
            }
        },
    ]


def test_main_succeeds(runner: CliRunner) -> None:
    """It exits with a status code of zero."""
    result = runner.invoke(app, ["main"])
    assert result.exit_code == 0
    app_cust = typer.Typer()
    app_cust.command()(main)
    result = runner.invoke(app_cust)
    assert result.exit_code == 0


def test_fetch_command_default_filename(runner: CliRunner, sample_posts, tmp_path):
    """It saves file with default date-based filename."""
    with patch("unhook.cmd.fetch_feed_posts") as mock_fetch:
        mock_fetch.return_value = sample_posts

        with patch("unhook.cmd.date") as mock_date:
            mock_date.today.return_value.isoformat.return_value = "2025-10-06"

            # Change to temp directory
            with runner.isolated_filesystem(temp_dir=tmp_path):
                result = runner.invoke(app, ["fetch"])

                assert result.exit_code == 0
                assert "Saved 2 posts to 2025-10-06.parquet" in result.stdout
                assert Path("2025-10-06.parquet").exists()


def test_fetch_command_custom_filename(runner: CliRunner, sample_posts, tmp_path):
    """It saves file with custom filename."""
    with patch("unhook.cmd.fetch_feed_posts") as mock_fetch:
        mock_fetch.return_value = sample_posts

        with runner.isolated_filesystem(temp_dir=tmp_path):
            result = runner.invoke(app, ["fetch", "--output", "custom.parquet"])

            assert result.exit_code == 0
            assert "Saved 2 posts to custom.parquet" in result.stdout
            assert Path("custom.parquet").exists()


def test_fetch_command_mocked_posts_in_file(runner: CliRunner, sample_posts, tmp_path):
    """It writes mocked posts data to parquet file correctly."""
    with patch("unhook.cmd.fetch_feed_posts") as mock_fetch:
        mock_fetch.return_value = sample_posts

        with runner.isolated_filesystem(temp_dir=tmp_path):
            result = runner.invoke(app, ["fetch", "--output", "test.parquet"])

            assert result.exit_code == 0

            # Read the file back and verify contents
            df = pd.read_parquet("test.parquet")
            assert len(df) == 2
            assert df.iloc[0]["post"]["record"]["text"].startswith("Test post 1")
            assert df.iloc[1]["post"]["record"]["text"].startswith("Test post 2")


def test_fetch_writes_actual_file(runner: CliRunner, sample_posts, tmp_path):
    """Integration test - export fetched posts to an EPUB file."""

    with (
        patch("unhook.epub_service.fetch_feed_posts") as mock_fetch,
        patch("unhook.epub_service.download_images", AsyncMock()) as mock_download,
    ):
        mock_fetch.return_value = sample_posts
        mock_download.return_value = {
            "https://example.com/image1.jpg": (b"img1", "image/jpeg"),
            "https://example.com/image2.jpg": (b"img2", "image/jpeg"),
        }

        with runner.isolated_filesystem(temp_dir=tmp_path):
            result = runner.invoke(
                app,
                [
                    "export-epub",
                    "--output-dir",
                    "exports",
                    "--file-prefix",
                    "integration",
                ],
            )

            assert result.exit_code == 0

            exports_dir = Path("exports")
            epub_files = sorted(exports_dir.glob("integration-*.epub"))

            assert len(epub_files) == 1
            book = epub.read_epub(epub_files[0])
            html_docs = [
                item.get_content().decode()
                for item in book.get_items_of_type(ITEM_DOCUMENT)
            ]
            combined_html = "\n".join(html_docs)
            assert "Test post 1" in combined_html
            assert "Test post 2" in combined_html


class TestGmailToKindle:
    """Tests for the gmail-to-kindle CLI command."""

    def test_missing_gmail_address(self, runner: CliRunner):
        """It exits with error when Gmail address is not provided."""
        result = runner.invoke(app, ["gmail-to-kindle"])
        assert result.exit_code == 1
        assert "Gmail address required" in result.output

    def test_missing_app_password(self, runner: CliRunner):
        """It exits with error when app password is not provided."""
        result = runner.invoke(
            app, ["gmail-to-kindle", "--gmail-address", "test@gmail.com"]
        )
        assert result.exit_code == 1
        assert "App password required" in result.output

    def test_successful_export(self, runner: CliRunner, tmp_path):
        """It exports emails to EPUB successfully."""
        mock_export = AsyncMock(return_value=tmp_path / "newsletters.epub")
        with patch.dict(
            "sys.modules",
            {"unhook.gmail_epub_service": MagicMock(export_gmail_to_epub=mock_export)},
        ):
            with runner.isolated_filesystem(temp_dir=tmp_path):
                result = runner.invoke(
                    app,
                    [
                        "gmail-to-kindle",
                        "--gmail-address",
                        "test@gmail.com",
                        "--gmail-app-password",
                        "app-pass",
                    ],
                )

            assert result.exit_code == 0
            assert "Saved EPUB" in result.output

    def test_no_emails_found(self, runner: CliRunner, tmp_path):
        """It reports when no emails match criteria."""
        mock_export = AsyncMock(return_value=None)
        with patch.dict(
            "sys.modules",
            {"unhook.gmail_epub_service": MagicMock(export_gmail_to_epub=mock_export)},
        ):
            with runner.isolated_filesystem(temp_dir=tmp_path):
                result = runner.invoke(
                    app,
                    [
                        "gmail-to-kindle",
                        "--gmail-address",
                        "test@gmail.com",
                        "--gmail-app-password",
                        "app-pass",
                    ],
                )

            assert result.exit_code == 0
            assert "No emails found" in result.output


class TestSubstackToKindle:
    """Tests for the substack-to-kindle CLI command."""

    def test_missing_publications(self, runner: CliRunner):
        """It exits with error when no publications are provided."""
        result = runner.invoke(app, ["substack-to-kindle"])
        assert result.exit_code == 1
        assert "publications required" in result.output

    def test_successful_export(self, runner: CliRunner, tmp_path):
        """It exports posts to EPUB successfully."""
        from unhook.substack_service import parse_publications

        mock_export = AsyncMock(
            return_value=DigestResult(
                output_path=tmp_path / "substack.epub",
                post_count=3,
                via_api=["https://thezvi.substack.com"],
            )
        )
        mock_module = MagicMock(
            export_substack_to_epub=mock_export,
            parse_publications=parse_publications,
        )
        with patch.dict("sys.modules", {"unhook.substack_service": mock_module}):
            with runner.isolated_filesystem(temp_dir=tmp_path):
                result = runner.invoke(
                    app,
                    ["substack-to-kindle", "--publications", "thezvi"],
                )

            assert result.exit_code == 0
            assert "Saved EPUB" in result.output
            assert "Reached 1/1 publication(s)" in result.output
        mock_export.assert_awaited_once()
        assert mock_export.await_args.kwargs["publications"] == [
            "https://thezvi.substack.com"
        ]

    def test_no_posts_found(self, runner: CliRunner, tmp_path):
        """It reports when no posts match criteria."""
        from unhook.substack_service import parse_publications

        mock_export = AsyncMock(return_value=DigestResult())
        mock_module = MagicMock(
            export_substack_to_epub=mock_export,
            parse_publications=parse_publications,
        )
        with patch.dict("sys.modules", {"unhook.substack_service": mock_module}):
            with runner.isolated_filesystem(temp_dir=tmp_path):
                result = runner.invoke(
                    app,
                    ["substack-to-kindle", "--publications", "thezvi"],
                )

            assert result.exit_code == 0
            assert "No posts found" in result.output

    def test_publications_from_env(self, runner: CliRunner, tmp_path, monkeypatch):
        """It reads the publication list from SUBSTACK_PUBLICATIONS."""
        from unhook.substack_service import parse_publications

        monkeypatch.setenv("SUBSTACK_PUBLICATIONS", "thezvi, astralcodexten")
        mock_export = AsyncMock(
            return_value=DigestResult(output_path=tmp_path / "substack.epub")
        )
        mock_module = MagicMock(
            export_substack_to_epub=mock_export,
            parse_publications=parse_publications,
        )
        with patch.dict("sys.modules", {"unhook.substack_service": mock_module}):
            with runner.isolated_filesystem(temp_dir=tmp_path):
                result = runner.invoke(app, ["substack-to-kindle"])

            assert result.exit_code == 0
        assert mock_export.await_args.kwargs["publications"] == [
            "https://thezvi.substack.com",
            "https://astralcodexten.substack.com",
        ]

    def test_reports_unreachable_publications(self, runner: CliRunner, tmp_path):
        """It names publications that contributed nothing, and writes a report."""
        from unhook.substack_service import parse_publications

        mock_export = AsyncMock(
            return_value=DigestResult(
                output_path=tmp_path / "substack.epub",
                post_count=1,
                via_api=["https://thezvi.substack.com"],
                via_rss=["https://simonw.substack.com"],
                unreachable=[("https://gwern.substack.com", "api: 403; rss: 403")],
            )
        )
        mock_module = MagicMock(
            export_substack_to_epub=mock_export,
            parse_publications=parse_publications,
        )
        report_path = tmp_path / "report" / "substack.json"
        with patch.dict("sys.modules", {"unhook.substack_service": mock_module}):
            with runner.isolated_filesystem(temp_dir=tmp_path):
                result = runner.invoke(
                    app,
                    [
                        "substack-to-kindle",
                        "--publications",
                        "thezvi",
                        "--report-json",
                        str(report_path),
                    ],
                )

            assert result.exit_code == 0
            assert "Reached 2/3 publication(s)" in result.output
            assert "1 via API, 1 via RSS" in result.output
            assert "gwern.substack.com" in result.output

        report = json.loads(report_path.read_text())
        assert report["reached"] == 2
        assert report["attempted"] == 3
        assert report["unreachable"] == [
            {
                "publication": "https://gwern.substack.com",
                "reason": "api: 403; rss: 403",
            }
        ]


class TestListSubscriptions:
    """Tests for the list-subscriptions CLI command."""

    def test_missing_handle_and_sid(self, runner: CliRunner):
        """It exits with error when given neither a handle nor a cookie."""
        result = runner.invoke(app, ["list-subscriptions"])
        assert result.exit_code == 1
        assert "--handle" in result.output

    def test_lists_subscriptions(self, runner: CliRunner):
        """It prints subscriptions and a ready-to-paste variable value."""
        from unhook.substack_service import (
            Subscription,
            format_publications_value,
        )

        subscriptions = [
            Subscription(
                name="Don't Worry About the Vase",
                base_url="https://thezvi.substack.com",
                membership_state="subscribed",
            ),
            Subscription(
                name="Astral Codex Ten",
                base_url="https://www.astralcodexten.com",
                membership_state="free_signup",
            ),
        ]
        mock_module = MagicMock(
            list_subscriptions=AsyncMock(return_value=subscriptions),
            format_publications_value=format_publications_value,
        )
        with patch.dict("sys.modules", {"unhook.substack_service": mock_module}):
            result = runner.invoke(app, ["list-subscriptions", "--handle", "someone"])

        assert result.exit_code == 0
        assert "Don't Worry About the Vase" in result.output
        assert "paid" in result.output
        assert "free" in result.output
        assert "2 subscription(s)." in result.output
        assert "thezvi.substack.com, www.astralcodexten.com" in result.output

    def test_comped_access_labelled_distinctly(self, runner: CliRunner):
        """It labels comped access 'comp' rather than 'paid'."""
        from unhook.substack_service import (
            Subscription,
            format_publications_value,
        )

        subscriptions = [
            Subscription(
                name="Comped Pub",
                base_url="https://comped.substack.com",
                membership_state="subscribed",
                subscription_type="comp",
            ),
        ]
        mock_module = MagicMock(
            list_subscriptions=AsyncMock(return_value=subscriptions),
            format_publications_value=format_publications_value,
        )
        with patch.dict("sys.modules", {"unhook.substack_service": mock_module}):
            result = runner.invoke(app, ["list-subscriptions", "--handle", "someone"])

        assert result.exit_code == 0
        assert "comp " in result.output

    def test_paid_tier_only_filter(self, runner: CliRunner):
        """It filters out free subscriptions with --paid-tier-only."""
        from unhook.substack_service import (
            Subscription,
            format_publications_value,
        )

        subscriptions = [
            Subscription(
                name="Paid Pub",
                base_url="https://paid.substack.com",
                membership_state="subscribed",
            ),
            Subscription(
                name="Free Pub",
                base_url="https://free.substack.com",
                membership_state="free_signup",
            ),
        ]
        mock_module = MagicMock(
            list_subscriptions=AsyncMock(return_value=subscriptions),
            format_publications_value=format_publications_value,
        )
        with patch.dict("sys.modules", {"unhook.substack_service": mock_module}):
            result = runner.invoke(
                app, ["list-subscriptions", "--handle", "someone", "--paid-tier-only"]
            )

        assert result.exit_code == 0
        assert "Paid Pub" in result.output
        assert "Free Pub" not in result.output
        assert "1 subscription(s)." in result.output

    def test_no_subscriptions(self, runner: CliRunner):
        """It reports when no subscriptions are found."""
        from unhook.substack_service import format_publications_value

        mock_module = MagicMock(
            list_subscriptions=AsyncMock(return_value=[]),
            format_publications_value=format_publications_value,
        )
        with patch.dict("sys.modules", {"unhook.substack_service": mock_module}):
            result = runner.invoke(app, ["list-subscriptions", "--handle", "someone"])

        assert result.exit_code == 0
        assert "No subscriptions found" in result.output

    def test_sid_from_env(self, runner: CliRunner, monkeypatch):
        """It reads the session cookie from SUBSTACK_SID."""
        from unhook.substack_service import format_publications_value

        monkeypatch.setenv("SUBSTACK_SID", "env-cookie")
        mock_list = AsyncMock(return_value=[])
        mock_module = MagicMock(
            list_subscriptions=mock_list,
            format_publications_value=format_publications_value,
        )
        with patch.dict("sys.modules", {"unhook.substack_service": mock_module}):
            runner.invoke(app, ["list-subscriptions"])

        assert mock_list.await_args.kwargs["sid"] == "env-cookie"


@pytest.fixture
def digest_result(tmp_path):
    """A finished digest run, as export_bsky_digest returns it."""
    from unhook.digest_service import DigestResult
    from unhook.window import Window

    window = Window(
        start=datetime(2026, 11, 23, 18, tzinfo=UTC),
        end=datetime(2026, 11, 30, 18, tzinfo=UTC),
    )
    return DigestResult(window=window, output_path=tmp_path / "digest.epub")


@pytest.fixture
def no_dotenv(monkeypatch):
    """Keep a developer's .env out of the CLI tests."""
    monkeypatch.setattr("dotenv.load_dotenv", lambda *args, **kwargs: False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_MODEL", raising=False)


def test_bsky_digest_requires_api_key(runner: CliRunner, no_dotenv):
    """Without GEMINI_API_KEY it stops before fetching anything."""
    with patch("unhook.digest_service.export_bsky_digest") as export:
        result = runner.invoke(app, ["bsky-digest"])

    assert result.exit_code == 1
    assert "GEMINI_API_KEY" in result.output
    export.assert_not_called()


def test_bsky_digest_runs_weekly_window_with_model(
    runner: CliRunner, no_dotenv, monkeypatch, digest_result, tmp_path
):
    """It digests the last closed week with the configured model."""
    monkeypatch.setenv("GEMINI_API_KEY", "key")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-custom")
    report = tmp_path / "reports" / "run.json"

    with (
        patch("unhook.digest_llm.GeminiSummarizer") as summarizer_class,
        patch(
            "unhook.digest_service.export_bsky_digest",
            new=AsyncMock(return_value=digest_result),
        ) as export,
    ):
        result = runner.invoke(
            app,
            ["bsky-digest", "--limit", "300", "--report-json", str(report)],
        )

    assert result.exit_code == 0, result.output
    summarizer_class.assert_called_once_with(model="gemini-custom")
    kwargs = export.call_args.kwargs
    assert kwargs["summarizer"] is summarizer_class.return_value
    assert kwargs["limit"] == 300
    assert kwargs["window"].hours == 168
    assert kwargs["window"].end.strftime("%a %H:%M") == "Mon 18:00"
    assert "(168h)" in result.output
    assert f"Saved EPUB to {digest_result.output_path}" in result.output
    assert json.loads(report.read_text())["window"]["start"].startswith("2026-11-23")


def test_bsky_digest_default_model(
    runner: CliRunner, no_dotenv, monkeypatch, digest_result
):
    """An unset or empty GEMINI_MODEL falls back to the default model."""
    from unhook.digest_llm import DEFAULT_MODEL

    monkeypatch.setenv("GEMINI_API_KEY", "key")
    monkeypatch.setenv("GEMINI_MODEL", "")

    with (
        patch("unhook.digest_llm.GeminiSummarizer") as summarizer_class,
        patch(
            "unhook.digest_service.export_bsky_digest",
            new=AsyncMock(return_value=digest_result),
        ),
    ):
        result = runner.invoke(app, ["bsky-digest"])

    assert result.exit_code == 0, result.output
    summarizer_class.assert_called_once_with(model=DEFAULT_MODEL)


def test_bsky_digest_dry_run_needs_no_key(runner: CliRunner, no_dotenv, digest_result):
    """A dry run writes the prompt and never builds a summarizer."""
    digest_result.output_path = None
    digest_result.prompt_path = Path("exports/bluesky-digest-prompt.txt")

    with (
        patch("unhook.digest_llm.GeminiSummarizer") as summarizer_class,
        patch(
            "unhook.digest_service.export_bsky_digest",
            new=AsyncMock(return_value=digest_result),
        ) as export,
    ):
        result = runner.invoke(app, ["bsky-digest", "--dry-run", "--since-days", "3"])

    assert result.exit_code == 0, result.output
    summarizer_class.assert_not_called()
    assert export.call_args.kwargs["summarizer"] is None
    assert "Backfill window" in result.output
    assert "Dry run: wrote prompt to" in result.output


def test_bsky_digest_empty_week(runner: CliRunner, no_dotenv, digest_result):
    """An empty week exits cleanly without an EPUB."""
    digest_result.output_path = None

    with patch(
        "unhook.digest_service.export_bsky_digest",
        new=AsyncMock(return_value=digest_result),
    ):
        result = runner.invoke(app, ["bsky-digest", "--dry-run"])

    assert result.exit_code == 0
    assert "No posts found in the window" in result.output


def test_bsky_digest_model_error(runner: CliRunner, no_dotenv, monkeypatch):
    """A model failure is reported and fails the run."""
    from unhook.digest_llm import DigestModelError

    monkeypatch.setenv("GEMINI_API_KEY", "key")

    with (
        patch("unhook.digest_llm.GeminiSummarizer"),
        patch(
            "unhook.digest_service.export_bsky_digest",
            new=AsyncMock(side_effect=DigestModelError("returned no text")),
        ),
    ):
        result = runner.invoke(app, ["bsky-digest"])

    assert result.exit_code == 1
    assert "Error: returned no text" in result.output


def test_bsky_digest_reads_model_from_dotenv(
    runner: CliRunner, no_dotenv, monkeypatch, digest_result
):
    """A GEMINI_MODEL that only .env sets is still used."""

    def load_dotenv(*args, **kwargs):
        monkeypatch.setenv("GEMINI_API_KEY", "key")
        monkeypatch.setenv("GEMINI_MODEL", "gemini-from-dotenv")
        return True

    monkeypatch.setattr("dotenv.load_dotenv", load_dotenv)

    with (
        patch("unhook.digest_llm.GeminiSummarizer") as summarizer_class,
        patch(
            "unhook.digest_service.export_bsky_digest",
            new=AsyncMock(return_value=digest_result),
        ),
    ):
        result = runner.invoke(app, ["bsky-digest"])

    assert result.exit_code == 0, result.output
    summarizer_class.assert_called_once_with(model="gemini-from-dotenv")


def test_tracebacks_hide_local_variables():
    """Tracebacks in public Actions logs must not print local variables."""
    assert app.pretty_exceptions_show_locals is False


@pytest.fixture
def export_result(tmp_path):
    """A finished export, as export_bsky_week returns it."""
    from unhook.bsky_export import ExportResult
    from unhook.window import Window

    window = Window(
        start=datetime(2026, 11, 23, 18, tzinfo=UTC),
        end=datetime(2026, 11, 30, 18, tzinfo=UTC),
    )
    return ExportResult(window=window, output_path=tmp_path / "week.json")


def test_bsky_export_last_closed_week(runner: CliRunner, no_dotenv, export_result):
    """By default it exports the last closed week to a dated file."""
    with patch(
        "unhook.bsky_export.export_bsky_week", return_value=export_result
    ) as export:
        result = runner.invoke(app, ["bsky-export", "--limit", "300"])

    assert result.exit_code == 0, result.output
    output, window = export.call_args.args
    assert window.hours == 168
    assert window.end.strftime("%a %H:%M") == "Mon 18:00"
    assert output == Path("exports") / f"bluesky-week-{window.end:%Y-%m-%d}.json"
    assert export.call_args.kwargs == {
        "limit": 300,
        "min_replies": 5,
        "max_threads": 25,
    }
    assert f"Wrote {export_result.output_path}" in result.output


def test_bsky_export_backfill_to_chosen_file(
    runner: CliRunner, no_dotenv, export_result, tmp_path
):
    """--since-days exports a trailing window to the file given."""
    output = tmp_path / "custom.json"
    with patch(
        "unhook.bsky_export.export_bsky_week", return_value=export_result
    ) as export:
        result = runner.invoke(
            app, ["bsky-export", "--since-days", "3", "--output", str(output)]
        )

    assert result.exit_code == 0, result.output
    assert "Backfill window" in result.output
    assert export.call_args.args[0] == output


def test_bsky_export_empty_week(runner: CliRunner, no_dotenv, export_result):
    """An empty window says so and writes nothing."""
    export_result.output_path = None
    with patch("unhook.bsky_export.export_bsky_week", return_value=export_result):
        result = runner.invoke(app, ["bsky-export"])

    assert result.exit_code == 0
    assert "No posts found" in result.output
