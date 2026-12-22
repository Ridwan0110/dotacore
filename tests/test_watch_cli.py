from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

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


def test_watch_with_no_tasks_warns_and_exits_nonzero():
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
