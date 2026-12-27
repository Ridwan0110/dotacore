from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

import dotacore.cli as dotacore
from dotacore.backend.config import APP_VERSION
from dotacore.frontend.cli.watcher import MatchWatchRunner


def test_version_flag_prints_app_version(capsys):
    for flag in ("--version", "-V"):
        with pytest.raises(SystemExit) as exc_info:
            dotacore.main([flag])
        assert exc_info.value.code == 0
        out = capsys.readouterr().out.strip()
        assert out == f"DotaCore {APP_VERSION}"


def test_auto_accept_without_watch_errors(capsys):
    with pytest.raises(SystemExit) as exc_info:
        dotacore.main(["dota", "auto-accept"])
    assert exc_info.value.code == 2
    stderr = capsys.readouterr().err
    assert "--watch is required for 'dotacore dota auto-accept'" in stderr

    with pytest.raises(SystemExit) as exc_info:
        dotacore.main(["dota", "accept"])
    assert exc_info.value.code == 2
    stderr = capsys.readouterr().err
    assert "--watch is required for 'dotacore dota auto-accept'" in stderr


def test_old_top_level_watch_flags_rejected(capsys):
    for argv, expected in (
        (["--watch"], "unrecognized arguments"),
        (["--auto-accept-match"], "unrecognized arguments"),
        (["--restore-focus-on-match-accept"], "unrecognized arguments"),
        (["--dry-run-auto-accept"], "unrecognized arguments"),
        (["--dota-log-path", "console.log"], "invalid choice: 'console.log'"),
    ):
        with pytest.raises(SystemExit) as exc_info:
            dotacore.main(argv)
        assert exc_info.value.code == 2
        assert expected in capsys.readouterr().err


def test_unknown_flag_errors(capsys):
    with pytest.raises(SystemExit) as exc_info:
        dotacore.main(["--downlaod-replay"])
    assert exc_info.value.code == 2
    assert "unrecognized arguments" in capsys.readouterr().err


@pytest.mark.parametrize(
    "argv, expected_msg",
    [
        (["-m", "9032315904"], "invalid choice: '9032315904'"),
        (["--match-id", "9032315904"], "invalid choice: '9032315904'"),
        (["--expanded-scoreboard"], "unrecognized arguments"),
        (["--download-replay"], "unrecognized arguments"),
        (["match", "--expanded-scoreboard"], "--expanded-scoreboard requires --match-id"),
        (["match", "--download-replay"], "--download-replay requires --match-id"),
        (["match", "-m", "9032315904", "--output-dir", "out"], "--output-dir requires --download-replay"),
        (["match", "-m", "9032315904", "--keep-archive"], "--keep-archive requires --download-replay"),
        (["match", "-m", "9032315904", "--no-decompress"], "--no-decompress requires --download-replay"),
        (["match", "-m", "9032315904", "--no-parse"], "--no-parse requires --download-replay"),
        (["match", "-m", "9032315904", "--force"], "--force requires --download-replay"),
        (
            ["match", "-m", "9032315904", "--download-replay", "--keep-archive", "--no-decompress"],
            "--keep-archive cannot be used with --no-decompress",
        ),
        (["match", "--dota-path", "dota_dir"], "--match-id is required for 'dotacore match'"),
        (["match", "--provider", "stratz"], "--match-id is required for 'dotacore match'"),
        (["-p", "86745124"], "invalid choice: '86745124'"),
        (["--profile", "86745124"], "invalid choice: '86745124'"),
        (["--limit", "5"], "invalid choice: '5'"),
        (["--offset", "10"], "invalid choice: '10'"),
        (["player", "--limit", "5"], "--limit requires --profile"),
        (["player", "--offset", "10"], "--offset requires --profile"),
        (["player", "-p", "86745124", "--limit", "0"], "--limit must be at least 1"),
        (["player", "-p", "86745124", "--offset", "-1"], "--offset must be 0 or greater"),
        (["player", "--provider", "stratz"], "--profile is required for 'dotacore player'"),
        (["--archive-dir", "store"], "invalid choice: 'store'"),
        (["archive", "-p", "86745124"], "--profile requires --watch"),
        (["archive", "--watch"], "--watch requires --profile"),
        (["archive", "--watch", "-p", "86745124", "--archive-interval", "0"], "--archive-interval must be greater than 0"),
        (["archive", "--archive-interval", "3"], "--archive-interval requires --watch"),
        (["archive", "--limit", "5"], "--limit requires --watch"),
        (["archive", "--no-parse"], "--no-parse requires --watch"),
        (["archive", "--archive-dir", "store"], "--archive-dir requires an archive action or --profile --watch"),
    ],
)
def test_cli_flag_validation_errors(argv: list[str], expected_msg: str, capsys):
    with pytest.raises(SystemExit) as exc_info:
        dotacore.main(argv)
    assert exc_info.value.code == 2
    assert expected_msg in capsys.readouterr().err


def test_match_subcommand_dispatches(tmp_path: Path):
    with patch("dotacore.cli.launch_ui", return_value=0) as mock_launch:
        code = dotacore.main(
            [
                "match",
                "--match",
                "9032315904",
                "-e",
                "--provider",
                "stratz",
                "--dota-path",
                str(tmp_path),
            ]
        )
    assert code == 0
    kwargs = mock_launch.call_args.kwargs
    assert kwargs["match_id"] == "9032315904"
    assert kwargs["expanded_scoreboard"] is True
    assert kwargs["download_replay"] is False
    assert kwargs["provider_name"] == "stratz"
    assert kwargs["dota_path"] == tmp_path


def test_player_subcommand_and_profile_alias_dispatch(capsys):
    assert dotacore.main(["player"]) == 0
    help_out = capsys.readouterr().out
    assert "--profile" in help_out
    assert "--limit" in help_out
    assert "--offset" in help_out

    with patch("dotacore.cli.launch_ui", return_value=0) as mock_launch:
        code = dotacore.main(["player", "-p", "86745124", "--limit", "5", "--offset", "10", "--provider", "stratz"])
    assert code == 0
    kwargs = mock_launch.call_args.kwargs
    assert kwargs["profile_id"] == "86745124"
    assert kwargs["limit"] == 5
    assert kwargs["offset"] == 10
    assert kwargs["provider_name"] == "stratz"

    with patch("dotacore.cli.launch_ui", return_value=0) as mock_launch:
        code = dotacore.main(["profile", "-p", "86745124"])
    assert code == 0
    assert mock_launch.call_args.kwargs["profile_id"] == "86745124"


def test_watch_with_no_tasks_warns_and_exits_nonzero():
    from unittest.mock import MagicMock

    mock_ui = MagicMock()
    runner = MatchWatchRunner(ui=mock_ui, auto_accept_match=False)
    code = runner.run()
    assert code == 1
    mock_ui.print_warning.assert_called_once()
    assert "no tasks enabled" in mock_ui.print_warning.call_args[0][0].lower()


def test_main_dispatches_dota_auto_accept_and_accept_alias(tmp_path: Path):
    fake_log = tmp_path / "console.log"
    fake_log.write_text("", encoding="utf-8")

    with patch("dotacore.cli.MatchWatchRunner") as mock_runner_cls, patch("dotacore.cli.launch_ui") as mock_launch:
        mock_runner_cls.return_value.run.return_value = 0
        code = dotacore.main(
            [
                "dota",
                "auto-accept",
                "--watch",
                "--restore-focus",
                "--dry-run",
                "--dota-log-path",
                str(fake_log),
                "--dota-path",
                str(tmp_path),
            ]
        )
        assert code == 0
        mock_launch.assert_not_called()
        kwargs = mock_runner_cls.call_args.kwargs
        assert kwargs["auto_accept_match"] is True
        assert kwargs["restore_focus_on_match_accept"] is True
        assert kwargs["dry_run_auto_accept"] is True
        assert kwargs["dota_log_path"] == fake_log
        assert kwargs["service"].dota_path == tmp_path.resolve()

    with patch("dotacore.cli.MatchWatchRunner") as mock_runner_cls:
        mock_runner_cls.return_value.run.return_value = 0
        code = dotacore.main(["game", "accept", "--watch", "--dry-run"])
        assert code == 0
        kwargs = mock_runner_cls.call_args.kwargs
        assert kwargs["auto_accept_match"] is True
        assert kwargs["dry_run_auto_accept"] is True
        assert kwargs["restore_focus_on_match_accept"] is False


def test_main_dispatches_archive_watch_subcommand(tmp_path: Path):
    archive_dir = tmp_path / "store"

    with patch("dotacore.cli.MatchWatchRunner") as mock_runner_cls, patch("dotacore.cli.launch_ui") as mock_launch:
        mock_runner_cls.return_value.run.return_value = 0
        code = dotacore.main(
            [
                "archive",
                "-p",
                "86745124",
                "--watch",
                "--archive-interval",
                "3.5",
                "--archive-dir",
                str(archive_dir),
                "--limit",
                "20",
                "--no-parse",
            ]
        )
        assert code == 0
        mock_launch.assert_not_called()
        kwargs = mock_runner_cls.call_args.kwargs
        assert kwargs["archive_matches"] is True
        assert kwargs["profile_id"] == "86745124"
        assert kwargs["archive_interval_hours"] == 3.5
        assert kwargs["archive_dir"] == archive_dir
        assert kwargs["archive_limit"] == 20
        assert kwargs["auto_decompress"] is False
        assert kwargs["keep_archive"] is False
        assert kwargs["auto_parse"] is False
