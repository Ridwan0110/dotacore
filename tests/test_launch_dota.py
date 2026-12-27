from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

import dotacore.cli as dotacore
from dotacore.backend.game_finder import (
    DotaGameFinder,
    LaunchDotaResult,
    SteamAccountSwitchResult,
    SteamProfileInfo,
)
from dotacore.backend.service import DotaCoreService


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
    with patch("dotacore.backend.game_finder.os.access", return_value=False):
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
    with patch("dotacore.backend.game_finder.os.access", return_value=True), patch(
        "dotacore.backend.game_finder.subprocess.Popen", return_value=fake_proc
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
    with patch("dotacore.backend.game_finder.subprocess.Popen", return_value=fake_proc) as mock_popen:
        result = DotaGameFinder.launch_dota(tmp_path, platform_name="darwin")

    assert result.ok is True
    assert result.pid == 777
    assert mock_popen.call_args[0][0] == ["open", "-a", str(app_bundle.resolve())]


def test_dota_path_is_standalone_runtime_override(tmp_path: Path, capsys):
    service = DotaCoreService(dota_path=tmp_path)
    assert service.find_game_installation() == tmp_path.resolve()

    # Top-level --dota-path was removed in favor of subcommand-level --dota-path
    with pytest.raises(SystemExit) as exc_info:
        dotacore.main(["--dota-path", str(tmp_path)])
    assert exc_info.value.code == 2
    assert "invalid choice:" in capsys.readouterr().err

    # --dota-path accepted on `dota auto-accept --watch`
    with patch("dotacore.cli.MatchWatchRunner") as mock_runner_cls:
        mock_runner_cls.return_value.run.return_value = 0
        assert dotacore.main(["dota", "auto-accept", "--watch", "--dota-path", str(tmp_path)]) == 0
    assert mock_runner_cls.call_args.kwargs["service"].dota_path == tmp_path.resolve()


def test_cli_dota_help_and_launch_standalone(tmp_path: Path, capsys):
    assert dotacore.main(["dota"]) == 0
    assert "launch" in capsys.readouterr().out

    ok_steam = LaunchDotaResult(ok=True, message="Launched via Steam URI")
    with patch("dotacore.backend.service.DotaCoreService.launch_dota_via_steam", return_value=ok_steam) as mock_steam:
        assert dotacore.main(["dota", "launch"]) == 0
    mock_steam.assert_called_once()
    assert "Steam URI" in capsys.readouterr().out

    ok_res = LaunchDotaResult(ok=True, message="Launched Dota 2 (pid=123)", pid=123)
    with patch("dotacore.backend.service.DotaCoreService.launch_dota", return_value=ok_res):
        assert dotacore.main(["dota", "launch", "--launch-mode", "direct", "--dota-path", str(tmp_path)]) == 0
    assert "pid=123" in capsys.readouterr().out

    fail_res = LaunchDotaResult(ok=False, message="No display server detected")
    with patch("dotacore.backend.service.DotaCoreService.launch_dota_via_steam", return_value=fail_res):
        assert dotacore.main(["dota", "launch"]) == 1
    assert "No display server detected" in capsys.readouterr().out


def test_cli_dota_launch_steam_uri_mode_and_validation(tmp_path: Path, capsys):
    ok_res = LaunchDotaResult(
        ok=True,
        message="Requested Dota 2 launch via Steam URI: steam://run/570//-novid%20-condebug/",
    )
    with patch(
        "dotacore.backend.service.DotaCoreService.launch_dota_via_steam", return_value=ok_res
    ) as mock_steam, patch("dotacore.backend.service.DotaCoreService.launch_dota") as mock_direct:
        assert (
            dotacore.main(
                [
                    "dota",
                    "launch",
                    "--launch-mode",
                    "steam_uri",
                    "--dota-launch-options",
                    "  -novid -condebug  ",
                ]
            )
            == 0
        )
    mock_direct.assert_not_called()
    assert mock_steam.call_args.kwargs["extra_args"] == ["-novid", "-condebug"]
    assert "steam://run/570" in capsys.readouterr().out

    # --dota-path cannot be combined with --launch-mode steam_uri
    with pytest.raises(SystemExit) as exc:
        dotacore.main(["dota", "launch", "--launch-mode", "steam_uri", "--dota-path", str(tmp_path)])
    assert exc.value.code == 2
    assert "--dota-path cannot be used with --launch-mode steam_uri" in capsys.readouterr().err

    # Old launch-dota flag and top-level command are no longer accepted
    for old in (["--launch-dota"], ["launch-dota"]):
        with pytest.raises(SystemExit) as exc_old:
            dotacore.main(old)
        assert exc_old.value.code == 2
        capsys.readouterr()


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
    # Unmatched quote inside options string -> exit 2
    with pytest.raises(SystemExit) as exc:
        dotacore.main(["dota", "launch", "--dota-launch-options", '-novid "unclosed'])
    assert exc.value.code == 2
    assert "Invalid --dota-launch-options" in capsys.readouterr().err

    # Space-separated quoted hyphenated value works (with leading/trailing whitespace trimmed)
    ok_res = LaunchDotaResult(ok=True, message="Launched", pid=1)
    with patch("dotacore.backend.service.DotaCoreService.launch_dota_via_steam", return_value=ok_res) as mock_launch:
        assert (
            dotacore.main(
                ["dota", "launch", "--dota-launch-options", "  -novid -condebug +fps_max 120  "]
            )
            == 0
        )
    assert mock_launch.call_args.kwargs["extra_args"] == ["-novid", "-condebug", "+fps_max", "120"]

    # Equals form also works (and direct mode passes extra_args too)
    with patch("dotacore.backend.service.DotaCoreService.launch_dota", return_value=ok_res) as mock_direct:
        assert (
            dotacore.main(
                ["dota", "launch", "--launch-mode", "direct", "--dota-launch-options=  -console -high  "]
            )
            == 0
        )
    assert mock_direct.call_args.kwargs["extra_args"] == ["-console", "-high"]


def test_cli_dota_launch_steam_id_verification(tmp_path: Path, capsys):
    # Invalid Steam ID exits with code 2 before launching
    with pytest.raises(SystemExit) as exc:
        dotacore.main(["dota", "launch", "--steam-id", "not-an-id"])
    assert exc.value.code == 2
    assert "Invalid Steam ID" in capsys.readouterr().err

    # Empty Steam ID exits with code 2
    with pytest.raises(SystemExit) as exc_empty:
        dotacore.main(["dota", "launch", "--steam-id", "   "])
    assert exc_empty.value.code == 2
    assert "--steam-id cannot be empty" in capsys.readouterr().err

    # Mismatch / RememberPassword=0 cancels launch with exit code 1
    with patch(
        "dotacore.backend.service.DotaCoreService.ensure_steam_account",
        return_value=SteamAccountSwitchResult(ok=False, message="Mismatch cancelled"),
    ), patch("dotacore.backend.service.DotaCoreService.launch_dota_via_steam") as mock_steam:
        assert dotacore.main(["dota", "launch", "--steam-id", "12345"]) == 1
    mock_steam.assert_not_called()
    assert "Mismatch cancelled" in capsys.readouterr().out

    # Switched account in direct mode starts Steam before launching dota2.exe
    with patch(
        "dotacore.backend.service.DotaCoreService.ensure_steam_account",
        return_value=SteamAccountSwitchResult(
            ok=True,
            message="Switched account",
            switched=True,
            steam_was_restarted=True,
            matched_profile=SteamProfileInfo(steam_path=tmp_path),
        ),
    ), patch(
        "dotacore.backend.service.DotaCoreService.start_steam",
        return_value=(True, "Started Steam"),
    ) as mock_start, patch(
        "dotacore.backend.service.DotaCoreService.launch_dota",
        return_value=LaunchDotaResult(ok=True, message="Launched", pid=99),
    ) as mock_direct:
        assert (
            dotacore.main(["dota", "launch", "--launch-mode", "direct", "--steam-id", "12345"])
            == 0
        )
    mock_start.assert_called_once_with(steam_path=tmp_path)
    mock_direct.assert_called_once()

    # Without --steam-id, ensure_steam_account is not invoked
    with patch("dotacore.backend.service.DotaCoreService.ensure_steam_account") as mock_ensure, patch(
        "dotacore.backend.service.DotaCoreService.launch_dota_via_steam",
        return_value=LaunchDotaResult(ok=True, message="Launched"),
    ):
        assert dotacore.main(["dota", "launch"]) == 0
    mock_ensure.assert_not_called()
