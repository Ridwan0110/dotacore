"""Lightweight cross-platform Dota 2 window focus and Enter keypress helpers."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from typing import Optional, Tuple

DOTA_EXE_NAME = "dota2.exe"
DOTA_WINDOW_TITLE = "Dota 2"
DOTA_WINDOW_CLASS = "SDL_app"


@dataclass(frozen=True)
class FocusPressResult:
    """Outcome of attempting to focus Dota 2 and press Enter."""

    ok: bool
    message: str
    previous_window: Optional[int] = None
    dota_window: Optional[int] = None
    used_dry_run: bool = False


def check_auto_accept_support() -> Tuple[bool, Optional[str]]:
    """Return (supported, reason_if_unavailable) for the current OS/session."""
    if sys.platform == "win32":
        return True, None

    if sys.platform == "darwin":
        if shutil.which("osascript"):
            return True, None
        return False, "osascript is not available on this macOS environment."

    if sys.platform.startswith("linux"):
        session_type = os.environ.get("XDG_SESSION_TYPE", "").lower()
        if os.environ.get("WAYLAND_DISPLAY") or session_type == "wayland":
            if shutil.which("xdotool"):
                return (
                    True,
                    "Wayland detected: xdotool may only work for XWayland windows.",
                )
            return (
                False,
                "Wayland session detected without xdotool; automatic window focus/input is unavailable.",
            )
        if shutil.which("xdotool"):
            return True, None
        return False, "xdotool is not installed (install xdotool for X11 auto-accept support)."

    return False, f"Auto-accept window automation is not supported on platform '{sys.platform}'."


def is_window_valid(handle: int) -> bool:
    """Check whether a native window handle still exists and can be restored."""
    if handle <= 0:
        return False
    if sys.platform == "win32":
        return _win32_is_window_valid(handle)
    if sys.platform.startswith("linux") and shutil.which("xdotool"):
        res = subprocess.run(
            ["xdotool", "getwindowname", str(handle)],
            capture_output=True,
            text=True,
            check=False,
        )
        return res.returncode == 0
    return False


def focus_dota_and_press_enter(dry_run: bool = False) -> FocusPressResult:
    """Focus the Dota 2 window and send Enter only after verifying foreground focus."""
    if sys.platform == "win32":
        return _win32_focus_and_enter(dry_run=dry_run)
    if sys.platform.startswith("linux"):
        return _linux_focus_and_enter(dry_run=dry_run)
    if sys.platform == "darwin":
        return _macos_focus_and_enter(dry_run=dry_run)
    return FocusPressResult(
        ok=False,
        message=f"Auto-accept is not supported on platform '{sys.platform}'.",
        used_dry_run=dry_run,
    )


def restore_window_focus(handle: Optional[int], dry_run: bool = False) -> Tuple[bool, str]:
    """
    Restore focus to a previously active window handle.

    Checks whether the window still exists first so closed/destroyed windows
    do not cause errors or misleading behavior.
    """
    if handle is None or handle <= 0:
        return False, "No previous window was recorded to restore focus to."

    if dry_run:
        exists = is_window_valid(handle)
        if not exists:
            return (
                False,
                f"[dry-run] Previous window ({handle}) no longer exists; would skip restoring focus.",
            )
        return True, f"[dry-run] Would restore focus to previous window ({handle})."

    if not is_window_valid(handle):
        return (
            False,
            "Previous window no longer exists (it may have been closed); keeping focus on Dota 2.",
        )

    if sys.platform == "win32":
        return _win32_restore_focus(handle)
    if sys.platform.startswith("linux") and shutil.which("xdotool"):
        res = subprocess.run(
            ["xdotool", "windowactivate", "--sync", str(handle)],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode == 0:
            return True, "Restored focus to the previous window."
        return False, f"Could not restore focus to the previous window: {res.stderr.strip()}"

    return False, f"Restoring focus is not supported on platform '{sys.platform}'."


# ---------------------------------------------------------------------------
# Windows (pure stdlib ctypes)
# ---------------------------------------------------------------------------

def _load_win32_apis():
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsWindow.restype = wintypes.BOOL
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsIconic.restype = wintypes.BOOL
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wintypes.BOOL
    user32.GetForegroundWindow.argtypes = []
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL
    user32.BringWindowToTop.argtypes = [wintypes.HWND]
    user32.BringWindowToTop.restype = wintypes.BOOL
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
    user32.AttachThreadInput.restype = wintypes.BOOL
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetClassNameW.restype = ctypes.c_int
    user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetWindow.restype = wintypes.HWND

    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.GetCurrentThreadId.argtypes = []
    kernel32.GetCurrentThreadId.restype = wintypes.DWORD

    return ctypes, wintypes, user32, kernel32, WNDENUMPROC


def _win32_is_window_valid(handle: int) -> bool:
    try:
        ctypes, wintypes, user32, _kernel32, _enum_proc = _load_win32_apis()
        hwnd = wintypes.HWND(handle)
        return bool(user32.IsWindow(hwnd) and user32.IsWindowVisible(hwnd))
    except Exception:
        return False


def _win32_find_dota_hwnd(ctypes, wintypes, user32, kernel32, enum_proc_type) -> Optional[int]:
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    GW_OWNER = 4

    exe_matches = []
    title_matches = []

    def get_title(hwnd) -> str:
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        return buf.value

    def get_class(hwnd) -> str:
        buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, buf, 256)
        return buf.value

    def get_exe_name(pid: int) -> Optional[str]:
        proc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not proc:
            return None
        try:
            buf_size = wintypes.DWORD(1024)
            buf = ctypes.create_unicode_buffer(buf_size.value)
            if kernel32.QueryFullProcessImageNameW(proc, 0, buf, ctypes.byref(buf_size)):
                return Path(buf.value).name.lower()
            return None
        finally:
            kernel32.CloseHandle(proc)

    @enum_proc_type
    def callback(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        if user32.GetWindow(hwnd, GW_OWNER):
            return True

        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value:
            exe_name = get_exe_name(pid.value)
            if exe_name == DOTA_EXE_NAME:
                exe_matches.append(int(hwnd))
                return False

        title = get_title(hwnd)
        cls_name = get_class(hwnd)
        if title == DOTA_WINDOW_TITLE and cls_name == DOTA_WINDOW_CLASS:
            title_matches.append(int(hwnd))
        elif title == DOTA_WINDOW_TITLE:
            title_matches.append(int(hwnd))
        return True

    user32.EnumWindows(callback, 0)
    if exe_matches:
        return exe_matches[0]
    if title_matches:
        return title_matches[0]
    return None


def _win32_activate_window(hwnd_int: int, ctypes, wintypes, user32, kernel32) -> bool:
    SW_RESTORE = 9
    hwnd = wintypes.HWND(hwnd_int)

    if not user32.IsWindow(hwnd):
        return False

    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
        time.sleep(0.05)

    user32.SetForegroundWindow(hwnd)
    if int(user32.GetForegroundWindow() or 0) == hwnd_int:
        return True

    # Fallback: temporarily attach input queues to satisfy Windows foreground rules.
    fg_hwnd = user32.GetForegroundWindow()
    fg_tid = user32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
    cur_tid = kernel32.GetCurrentThreadId()
    target_tid = user32.GetWindowThreadProcessId(hwnd, None)

    attached_fg = False
    attached_target = False
    try:
        if fg_tid and fg_tid != cur_tid:
            attached_fg = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
        if target_tid and target_tid != cur_tid:
            attached_target = bool(user32.AttachThreadInput(cur_tid, target_tid, True))
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
    finally:
        if attached_target:
            user32.AttachThreadInput(cur_tid, target_tid, False)
        if attached_fg:
            user32.AttachThreadInput(cur_tid, fg_tid, False)

    time.sleep(0.05)
    return int(user32.GetForegroundWindow() or 0) == hwnd_int


def _win32_send_enter(ctypes, wintypes, user32) -> None:
    INPUT_KEYBOARD = 1
    VK_RETURN = 0x0D
    KEYEVENTF_KEYUP = 0x0002

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.c_size_t),
        ]

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", wintypes.LONG),
            ("dy", wintypes.LONG),
            ("mouseData", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.c_size_t),
        ]

    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = [
            ("uMsg", wintypes.DWORD),
            ("wParamL", wintypes.WORD),
            ("wParamH", wintypes.WORD),
        ]

    class _INPUT_UNION(ctypes.Union):
        _fields_ = [
            ("ki", KEYBDINPUT),
            ("mi", MOUSEINPUT),
            ("hi", HARDWAREINPUT),
        ]

    class INPUT(ctypes.Structure):
        _anonymous_ = ("u",)
        _fields_ = [
            ("type", wintypes.DWORD),
            ("u", _INPUT_UNION),
        ]

    user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
    user32.SendInput.restype = wintypes.UINT

    down = INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(wVk=VK_RETURN, wScan=0, dwFlags=0, time=0, dwExtraInfo=0))
    up = INPUT(
        type=INPUT_KEYBOARD,
        ki=KEYBDINPUT(wVk=VK_RETURN, wScan=0, dwFlags=KEYEVENTF_KEYUP, time=0, dwExtraInfo=0),
    )

    user32.SendInput(1, ctypes.byref(down), ctypes.sizeof(INPUT))
    time.sleep(0.05)
    user32.SendInput(1, ctypes.byref(up), ctypes.sizeof(INPUT))


def _win32_focus_and_enter(dry_run: bool = False) -> FocusPressResult:
    ctypes, wintypes, user32, kernel32, enum_proc_type = _load_win32_apis()
    prev_hwnd_raw = user32.GetForegroundWindow()
    prev_hwnd = int(prev_hwnd_raw) if prev_hwnd_raw else None

    dota_hwnd = _win32_find_dota_hwnd(ctypes, wintypes, user32, kernel32, enum_proc_type)
    if dota_hwnd is None:
        if dry_run:
            return FocusPressResult(
                ok=True,
                message="[dry-run] Dota 2 window is not currently running; would focus dota2.exe and press Enter.",
                previous_window=prev_hwnd,
                dota_window=None,
                used_dry_run=True,
            )
        return FocusPressResult(
            ok=False,
            message="Dota 2 window (dota2.exe) could not be found; aborted Enter keypress.",
            previous_window=prev_hwnd,
            dota_window=None,
        )

    if dry_run:
        return FocusPressResult(
            ok=True,
            message=f"[dry-run] Would focus Dota 2 window ({dota_hwnd}) and press Enter.",
            previous_window=prev_hwnd,
            dota_window=dota_hwnd,
            used_dry_run=True,
        )

    focused = _win32_activate_window(dota_hwnd, ctypes, wintypes, user32, kernel32)
    if not focused:
        return FocusPressResult(
            ok=False,
            message="Could not bring Dota 2 to the foreground; aborted Enter keypress for safety.",
            previous_window=prev_hwnd,
            dota_window=dota_hwnd,
        )

    _win32_send_enter(ctypes, wintypes, user32)
    return FocusPressResult(
        ok=True,
        message="Focused Dota 2 and pressed Enter to accept the match.",
        previous_window=prev_hwnd,
        dota_window=dota_hwnd,
    )


def _win32_restore_focus(handle: int) -> Tuple[bool, str]:
    ctypes, wintypes, user32, kernel32, _enum_proc_type = _load_win32_apis()
    if not user32.IsWindow(wintypes.HWND(handle)) or not user32.IsWindowVisible(wintypes.HWND(handle)):
        return (
            False,
            "Previous window no longer exists (it may have been closed); keeping focus on Dota 2.",
        )

    restored = _win32_activate_window(handle, ctypes, wintypes, user32, kernel32)
    if restored:
        return True, "Restored focus to the previous window."
    return False, "Could not restore focus to the previous window; keeping focus on Dota 2."


# ---------------------------------------------------------------------------
# Linux (xdotool) & macOS (osascript)
# ---------------------------------------------------------------------------

def _linux_focus_and_enter(dry_run: bool = False) -> FocusPressResult:
    supported, reason = check_auto_accept_support()
    if not supported:
        return FocusPressResult(ok=False, message=reason or "xdotool unavailable.", used_dry_run=dry_run)

    prev_win: Optional[int] = None
    active_res = subprocess.run(
        ["xdotool", "getactivewindow"],
        capture_output=True,
        text=True,
        check=False,
    )
    if active_res.returncode == 0 and active_res.stdout.strip().isdigit():
        prev_win = int(active_res.stdout.strip())

    if dry_run:
        return FocusPressResult(
            ok=True,
            message="[dry-run] Would activate Dota 2 via xdotool and press Return.",
            previous_window=prev_win,
            used_dry_run=True,
        )

    res = subprocess.run(
        ["xdotool", "search", "--name", f"^{DOTA_WINDOW_TITLE}$", "windowactivate", "--sync", "key", "Return"],
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode == 0:
        return FocusPressResult(
            ok=True,
            message="Focused Dota 2 and pressed Return via xdotool.",
            previous_window=prev_win,
        )
    return FocusPressResult(
        ok=False,
        message=f"Could not focus Dota 2 via xdotool: {res.stderr.strip() or 'window not found'}",
        previous_window=prev_win,
    )


def _macos_focus_and_enter(dry_run: bool = False) -> FocusPressResult:
    supported, reason = check_auto_accept_support()
    if not supported:
        return FocusPressResult(ok=False, message=reason or "osascript unavailable.", used_dry_run=dry_run)

    if dry_run:
        return FocusPressResult(
            ok=True,
            message="[dry-run] Would activate Dota 2 via osascript and press Return.",
            used_dry_run=True,
        )

    script = (
        'tell application "Dota 2" to activate\n'
        'delay 0.15\n'
        'tell application "System Events" to key code 36'
    )
    res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, check=False)
    if res.returncode == 0:
        return FocusPressResult(ok=True, message="Focused Dota 2 and pressed Return via osascript.")
    return FocusPressResult(
        ok=False,
        message=f"Could not focus Dota 2 via osascript: {res.stderr.strip()}",
    )
