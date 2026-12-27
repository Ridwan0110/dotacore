from __future__ import annotations

from unittest.mock import MagicMock, patch

from dotacore.backend import window_control


def test_check_auto_accept_support_platforms():
    with patch("dotacore.backend.window_control.sys.platform", "win32"):
        ok, reason = window_control.check_auto_accept_support()
        assert ok is True
        assert reason is None

    with patch("dotacore.backend.window_control.sys.platform", "linux"), patch.dict(
        "os.environ", {"XDG_SESSION_TYPE": "x11"}, clear=True
    ), patch("dotacore.backend.window_control.shutil.which", return_value="/usr/bin/xdotool"):
        ok, reason = window_control.check_auto_accept_support()
        assert ok is True
        assert reason is None

    with patch("dotacore.backend.window_control.sys.platform", "linux"), patch.dict(
        "os.environ", {"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0"}, clear=True
    ), patch("dotacore.backend.window_control.shutil.which", return_value=None):
        ok, reason = window_control.check_auto_accept_support()
        assert ok is False
        assert reason and "Wayland" in reason

    with patch("dotacore.backend.window_control.sys.platform", "darwin"), patch(
        "dotacore.backend.window_control.shutil.which", return_value="/usr/bin/osascript"
    ):
        ok, reason = window_control.check_auto_accept_support()
        assert ok is True
        assert reason is None


def test_restore_window_focus_warns_when_window_destroyed():
    with patch("dotacore.backend.window_control.is_window_valid", return_value=False):
        ok, msg = window_control.restore_window_focus(12345, dry_run=False)
        assert ok is False
        assert "no longer exists" in msg

        ok_dry, msg_dry = window_control.restore_window_focus(12345, dry_run=True)
        assert ok_dry is False
        assert "dry-run" in msg_dry
        assert "no longer exists" in msg_dry


def test_win32_focus_aborts_send_enter_when_foreground_fails():
    fake_user32 = MagicMock()
    fake_user32.GetForegroundWindow.return_value = 111
    fake_kernel32 = MagicMock()

    with patch(
        "dotacore.backend.window_control._load_win32_apis",
        return_value=(MagicMock(), MagicMock(), fake_user32, fake_kernel32, MagicMock()),
    ), patch(
        "dotacore.backend.window_control._win32_find_dota_hwnd", return_value=222
    ), patch(
        "dotacore.backend.window_control._win32_activate_window", return_value=False
    ), patch(
        "dotacore.backend.window_control._win32_send_enter"
    ) as mock_send_enter:
        res = window_control._win32_focus_and_enter(dry_run=False)
        assert res.ok is False
        assert res.previous_window == 111
        assert res.dota_window == 222
        assert "aborted" in res.message.lower()
        mock_send_enter.assert_not_called()


def test_win32_dry_run_never_activates_or_sends_enter():
    fake_user32 = MagicMock()
    fake_user32.GetForegroundWindow.return_value = 111
    fake_kernel32 = MagicMock()

    with patch(
        "dotacore.backend.window_control._load_win32_apis",
        return_value=(MagicMock(), MagicMock(), fake_user32, fake_kernel32, MagicMock()),
    ), patch(
        "dotacore.backend.window_control._win32_find_dota_hwnd", return_value=222
    ), patch(
        "dotacore.backend.window_control._win32_activate_window"
    ) as mock_activate, patch(
        "dotacore.backend.window_control._win32_send_enter"
    ) as mock_send_enter:
        res = window_control._win32_focus_and_enter(dry_run=True)
        assert res.ok is True
        assert res.used_dry_run is True
        assert res.previous_window == 111
        assert res.dota_window == 222
        mock_activate.assert_not_called()
        mock_send_enter.assert_not_called()
