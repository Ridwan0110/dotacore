from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

import dotacore
from frontend.cli.watcher import MatchWatchRunner


def test_auto_accept_without_watch_errors(capsys):
    with pytest.raises(SystemExit) as exc_info:
        dotacore.main(["--auto-accept-match"])
    assert exc_info.value.code == 2
    stderr = capsys.readouterr().err
    assert "--auto-accept-match requires --watch" in stderr


def test_restore_focus_without_auto_accept_errors(capsys):
    with pytest.raises(SystemExit) as exc_info:
        dotacore.main(["--watch", "--restore-focus-on-match-accept"])
    assert exc_info.value.code == 2
    stderr = capsys.readouterr().err
    assert "--restore-focus-on-match-accept requires --auto-accept-match" in stderr


def test_dry_run_without_auto_accept_errors(capsys):
    with pytest.raises(SystemExit) as exc_info:
        dotacore.main(["--watch", "--dry-run-auto-accept"])
    assert exc_info.value.code == 2
    stderr = capsys.readouterr().err
    assert "--dry-run-auto-accept requires --auto-accept-match" in stderr


def test_unknown_flag_errors(capsys):
    with pytest.raises(SystemExit) as exc_info:
        dotacore.main(["--downlaod-replay"])
    assert exc_info.value.code == 2
    assert "unrecognized arguments" in capsys.readouterr().err


@pytest.mark.parametrize(
    "argv, expected_msg",
    [
        (["--expanded-scoreboard"], "--expanded-scoreboard requires --match-id"),
        (["--download-replay"], "--download-replay requires --match-id"),
        (["-m", "9032315904", "--output-dir", "out"], "--output-dir requires --download-replay"),
        (["-m", "9032315904", "--dota-path", "dota"], "--dota-path requires --download-replay"),
        (["-m", "9032315904", "--keep-archive"], "--keep-archive requires --download-replay"),
        (["-m", "9032315904", "--no-decompress"], "--no-decompress requires --download-replay"),
        (["-m", "9032315904", "--no-parse"], "--no-parse requires --download-replay"),
        (["-m", "9032315904", "--force"], "--force requires --download-replay"),
        (
            ["-m", "9032315904", "--download-replay", "--keep-archive", "--no-decompress"],
            "--keep-archive cannot be used with --no-decompress",
        ),
        (["--limit", "5"], "--limit requires --profile"),
        (["--offset", "10"], "--offset requires --profile"),
        (["-p", "86745124", "--limit", "0"], "--limit must be at least 1"),
        (["-p", "86745124", "--offset", "-1"], "--offset must be 0 or greater"),
        (["-m", "9032315904", "-p", "86745124"], "cannot be used together"),
        (["-m", "9032315904", "--watch"], "cannot be used together"),
        (["--dota-log-path", "console.log"], "--dota-log-path requires --watch"),
        (["--archive-matches", "-p", "86745124"], "--archive-matches requires --watch"),
        (["--watch", "--archive-matches"], "--archive-matches requires --profile"),
        (["--watch", "-p", "86745124"], "--profile can only be used with --watch when --archive-matches"),
        (["--archive-interval", "3"], "--archive-interval requires --archive-matches"),
        (["--watch", "--archive-matches", "-p", "86745124", "--archive-interval", "0"], "--archive-interval must be greater than 0"),
        (["--archive-dir", "store"], "--archive-dir requires --archive-matches or --download-replay"),
        (["--watch", "--archive-matches", "-p", "86745124", "--offset", "10"], "--offset cannot be used with --watch"),
        (["--watch", "--archive-matches", "-p", "86745124", "--keep-archive"], "--keep-archive requires --download-replay"),
        (["--watch", "--archive-matches", "-p", "86745124", "--no-decompress"], "--no-decompress requires --download-replay"),
    ],
)
def test_cli_flag_validation_errors(argv: list[str], expected_msg: str, capsys):
    with pytest.raises(SystemExit) as exc_info:
        dotacore.main(argv)
    assert exc_info.value.code == 2
    assert expected_msg in capsys.readouterr().err


def test_legacy_match_alias_dispatches():
    with patch("dotacore.launch_ui", return_value=0) as mock_launch:
        code = dotacore.main(["--match", "9032315904", "--expanded-scoreboard"])
    assert code == 0
    kwargs = mock_launch.call_args.kwargs
    assert kwargs["match_id"] == "9032315904"
    assert kwargs["expanded_scoreboard"] is True
    assert kwargs["download_replay"] is False


def test_watch_with_no_tasks_warns_and_exits_nonzero():
    from unittest.mock import MagicMock

    mock_ui = MagicMock()
    runner = MatchWatchRunner(ui=mock_ui, auto_accept_match=False)
    code = runner.run()
    assert code == 1
    mock_ui.print_warning.assert_called_once()
    assert "no tasks enabled" in mock_ui.print_warning.call_args[0][0].lower()


def test_main_dispatches_watch_mode(tmp_path: Path):
    fake_log = tmp_path / "console.log"
    fake_log.write_text("", encoding="utf-8")

    with patch("dotacore.MatchWatchRunner") as mock_runner_cls, patch("dotacore.launch_ui") as mock_launch:
        mock_runner_cls.return_value.run.return_value = 0
        code = dotacore.main(
            [
                "--watch",
                "--auto-accept-match",
                "--restore-focus-on-match-accept",
                "--dry-run-auto-accept",
                "--dota-log-path",
                str(fake_log),
            ]
        )
        assert code == 0
        mock_launch.assert_not_called()
        kwargs = mock_runner_cls.call_args.kwargs
        assert kwargs["auto_accept_match"] is True
        assert kwargs["restore_focus_on_match_accept"] is True
        assert kwargs["dry_run_auto_accept"] is True
        assert kwargs["dota_log_path"] == fake_log


def test_main_dispatches_archive_matches_and_combined_watch_mode(tmp_path: Path):
    archive_dir = tmp_path / "store"
    fake_log = tmp_path / "console.log"
    fake_log.write_text("", encoding="utf-8")

    with patch("dotacore.MatchWatchRunner") as mock_runner_cls, patch("dotacore.launch_ui") as mock_launch:
        mock_runner_cls.return_value.run.return_value = 0
        code = dotacore.main(
            [
                "--watch",
                "--auto-accept-match",
                "--archive-matches",
                "-p",
                "86745124",
                "--archive-interval",
                "3.5",
                "--archive-dir",
                str(archive_dir),
                "--limit",
                "20",
                "--no-parse",
                "--dota-log-path",
                str(fake_log),
            ]
        )
        assert code == 0
        mock_launch.assert_not_called()
        kwargs = mock_runner_cls.call_args.kwargs
        assert kwargs["auto_accept_match"] is True
        assert kwargs["archive_matches"] is True
        assert kwargs["profile_id"] == "86745124"
        assert kwargs["archive_interval_hours"] == 3.5
        assert kwargs["archive_dir"] == archive_dir
        assert kwargs["archive_limit"] == 20
        assert kwargs["auto_decompress"] is False
        assert kwargs["keep_archive"] is False
        assert kwargs["auto_parse"] is False
