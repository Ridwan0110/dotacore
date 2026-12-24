from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

import dotacore
from backend.game_finder import DotaGameFinder, LaunchDotaResult
from backend.service import DotaCoreService


def test_executable_candidates_by_platform(tmp_path: Path):
    win = DotaGameFinder.get_executable_candidates(tmp_path, platform_name="win32")
    assert win[0] == tmp_path / "game" / "bin" / "win64" / "dota2.exe"

    linux = DotaGameFinder.get_executable_candidates(tmp_path, platform_name="linux")
    assert linux[0] == tmp_path / "game" / "bin" / "linuxsteamrt64" / "dota2"
    assert linux[1] == tmp_path / "game" / "dota.sh"

    mac = DotaGameFinder.get_executable_candidates(tmp_path, platform_name="darwin")
    assert any(p.name == "dota2.app" for p in mac)


def test_linux_display_check():
    ok_none, reason_none = DotaGameFinder.has_display_environment(platform_name="linux", environ={})
    assert ok_none is False
    assert reason_none and "DISPLAY" in reason_none and "Docker" in reason_none

    ok_x11, reason_x11 = DotaGameFinder.has_display_environment(
        platform_name="linux", environ={"DISPLAY": ":0"}
    )
    assert ok_x11 is True and reason_x11 is None

    ok_wl, reason_wl = DotaGameFinder.has_display_environment(
        platform_name="linux", environ={"WAYLAND_DISPLAY": "wayland-0"}
    )
    assert ok_wl is True and reason_wl is None

    # Non-Linux ignores DISPLAY
    ok_win, reason_win = DotaGameFinder.has_display_environment(platform_name="win32", environ={})
    assert ok_win is True and reason_win is None


def test_check_launch_support_safeguards(tmp_path: Path):
    # Missing install
    with patch.object(DotaGameFinder, "find_installation", return_value=None):
        ok, reason, exe = DotaGameFinder.check_launch_support(platform_name="win32")
    assert ok is False and exe is None
    assert reason and "--dota-path" in reason

    # Non-existent explicit directory
    ok, reason, exe = DotaGameFinder.check_launch_support(
        tmp_path / "does_not_exist", platform_name="win32"
    )
    assert ok is False and exe is None
    assert reason and "does not exist" in reason

    # Existing install dir, missing executable
    ok, reason, exe = DotaGameFinder.check_launch_support(tmp_path, platform_name="win32")
    assert ok is False and exe is None
    assert reason and "not found" in reason

    # Linux headless short-circuits cleanly
    ok, reason, exe = DotaGameFinder.check_launch_support(
        tmp_path, platform_name="linux", environ={}
    )
    assert ok is False and exe is None
    assert reason and "DISPLAY" in reason

    # Linux missing +x permission
    linux_bin = tmp_path / "game" / "bin" / "linuxsteamrt64" / "dota2"
    linux_bin.parent.mkdir(parents=True)
    linux_bin.write_bytes(b"#!/bin/sh\n")
    with patch("backend.game_finder.os.access", return_value=False):
        ok, reason, exe = DotaGameFinder.check_launch_support(
            tmp_path, platform_name="linux", environ={"DISPLAY": ":0"}
        )
    assert ok is False and exe == linux_bin.resolve()
    assert reason and "not marked executable" in reason


def test_launch_dota_spawns_detached_process(tmp_path: Path):
    win_exe = tmp_path / "game" / "bin" / "win64" / "dota2.exe"
    win_exe.parent.mkdir(parents=True)
    win_exe.write_bytes(b"MZ-fake")

    fake_proc = MagicMock(pid=4321)
    with patch("backend.game_finder.os.access", return_value=True), patch(
        "backend.game_finder.subprocess.Popen", return_value=fake_proc
    ) as mock_popen:
        result = DotaGameFinder.launch_dota(
            tmp_path, extra_args=["-novid"], platform_name="win32"
        )

    assert result.ok is True
    assert result.pid == 4321
    assert result.executable == win_exe.resolve()
    args, kwargs = mock_popen.call_args
    assert args[0] == [str(win_exe.resolve()), "-novid"]
    assert "shell" not in kwargs or kwargs["shell"] is False
    assert kwargs["close_fds"] is True


def test_launch_dota_macos_app_bundle(tmp_path: Path):
    app_bundle = tmp_path / "game" / "bin" / "osx64" / "dota2.app"
    app_bundle.mkdir(parents=True)

    fake_proc = MagicMock(pid=777)
    with patch("backend.game_finder.subprocess.Popen", return_value=fake_proc) as mock_popen:
        result = DotaGameFinder.launch_dota(tmp_path, platform_name="darwin")

    assert result.ok is True
    assert result.pid == 777
    assert mock_popen.call_args[0][0] == ["open", "-a", str(app_bundle.resolve())]


def test_dota_path_is_standalone_runtime_override(tmp_path: Path):
    service = DotaCoreService(dota_path=tmp_path)
    assert service.find_game_installation() == tmp_path.resolve()

    # --dota-path alone prints help and exits 0 (no --download-replay required!)
    assert dotacore.main(["--dota-path", str(tmp_path)]) == 0

    # --dota-path accepted with -p (does not require --download-replay)
    with patch("dotacore.launch_ui", return_value=0) as mock_launch:
        assert dotacore.main(["--dota-path", str(tmp_path), "-p", "86745124"]) == 0
    assert mock_launch.call_args.kwargs["dota_path"] == tmp_path


def test_cli_launch_dota_standalone_and_failure(tmp_path: Path, capsys):
    ok_res = LaunchDotaResult(ok=True, message="Launched Dota 2 (pid=123)", pid=123)
    with patch("backend.service.DotaCoreService.launch_dota", return_value=ok_res):
        assert dotacore.main(["--launch-dota", "--dota-path", str(tmp_path)]) == 0
    assert "pid=123" in capsys.readouterr().out

    fail_res = LaunchDotaResult(ok=False, message="No display server detected")
    with patch("backend.service.DotaCoreService.launch_dota", return_value=fail_res):
        assert dotacore.main(["--launch-dota"]) == 1
    assert "No display server detected" in capsys.readouterr().out


def test_cli_launch_dota_with_match_and_watch(tmp_path: Path):
    ok_res = LaunchDotaResult(ok=True, message="Launched Dota 2", pid=99)

    with patch("dotacore.launch_ui", return_value=0) as mock_launch, patch(
        "backend.service.DotaCoreService.launch_dota", return_value=ok_res
    ) as mock_dota:
        assert dotacore.main(["-m", "9032315904", "--launch-dota", "--dota-path", str(tmp_path)]) == 0
    mock_launch.assert_called_once()
    mock_dota.assert_called_once()

    # If match command fails, do not launch Dota 2
    with patch("dotacore.launch_ui", return_value=1), patch(
        "backend.service.DotaCoreService.launch_dota"
    ) as mock_dota_skip:
        assert dotacore.main(["-m", "9032315904", "--launch-dota"]) == 1
    mock_dota_skip.assert_not_called()

    # With --watch, launch Dota first before starting runner
    with patch("dotacore.MatchWatchRunner") as mock_runner_cls, patch(
        "backend.service.DotaCoreService.launch_dota", return_value=ok_res
    ) as mock_dota_watch:
        mock_runner_cls.return_value.run.return_value = 0
        assert dotacore.main(["--watch", "--auto-accept-match", "--launch-dota"]) == 0
    mock_dota_watch.assert_called_once()
    mock_runner_cls.return_value.run.assert_called_once()


def test_parse_launch_options_trims_and_preserves_quotes():
    assert DotaGameFinder.parse_launch_options("   ", platform_name="win32") == []
    assert DotaGameFinder.parse_launch_options(
        '  -novid -condebug +exec "my cfg.cfg"  ',
        platform_name="win32",
    ) == ["-novid", "-condebug", "+exec", "my cfg.cfg"]
    assert DotaGameFinder.parse_launch_options(
        "  -novid -condebug +fps_max 120  ",
        platform_name="linux",
    ) == ["-novid", "-condebug", "+fps_max", "120"]


def test_cli_dota_launch_options_hyphen_forms_and_validation(capsys):
    # Requires --launch-dota
    with pytest.raises(SystemExit) as exc:
        dotacore.main(["--dota-launch-options", "-novid -condebug"])
    assert exc.value.code == 2
    assert "--dota-launch-options requires --launch-dota" in capsys.readouterr().err

    # Unmatched quote inside options string -> exit 2
    with pytest.raises(SystemExit) as exc:
        dotacore.main(["--launch-dota", "--dota-launch-options", '-novid "unclosed'])
    assert exc.value.code == 2
    assert "Invalid --dota-launch-options" in capsys.readouterr().err

    # Space-separated quoted hyphenated value works (with leading/trailing whitespace trimmed)
    ok_res = LaunchDotaResult(ok=True, message="Launched", pid=1)
    with patch("backend.service.DotaCoreService.launch_dota", return_value=ok_res) as mock_launch:
        assert (
            dotacore.main(
                ["--launch-dota", "--dota-launch-options", "  -novid -condebug +fps_max 120  "]
            )
            == 0
        )
    assert mock_launch.call_args.kwargs["extra_args"] == ["-novid", "-condebug", "+fps_max", "120"]

    # Equals form also works
    with patch("backend.service.DotaCoreService.launch_dota", return_value=ok_res) as mock_launch:
        assert (
            dotacore.main(["--launch-dota", "--dota-launch-options=  -console -high  "]) == 0
        )
    assert mock_launch.call_args.kwargs["extra_args"] == ["-console", "-high"]
