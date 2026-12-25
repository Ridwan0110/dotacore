from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import time
from typing import Any, Callable, Optional, Sequence, Tuple
from urllib.parse import quote

from .config import (
    FAILOVER_DOTA_APP_ID,
    FAILOVER_DOTA_LAUNCH_WAIT_SECONDS,
    FAILOVER_MIN_FREE_DISK_BYTES,
    FAILOVER_STEAM_LOGIN_MAX_ATTEMPTS,
    FAILOVER_STEAM_LOGIN_WAIT_SECONDS,
    FAILOVER_STEAM_SHUTDOWN_TIMEOUT_SECONDS,
)

STEAM64_OFFSET = 76561197960265728
STEAM32_MAX = 0xFFFFFFFF


def normalize_steam_id(raw: int | str) -> tuple[int, int]:
    """
    Parse a 32-bit Steam account ID or 64-bit SteamID64 and return `(account_id, steam_id64)`.

    Raises ValueError if the input is not a valid positive numeric Steam ID.
    """
    if isinstance(raw, bool):
        raise ValueError(f"Invalid Steam ID '{raw}'. Expected a 32-bit or 64-bit numeric ID.")
    cleaned = str(raw).strip()
    if not cleaned or not cleaned.isdigit():
        raise ValueError(
            f"Invalid Steam ID '{raw}'. Expected a numeric 32-bit account ID or 64-bit SteamID64."
        )
    value = int(cleaned)
    if value >= STEAM64_OFFSET:
        account_id = value - STEAM64_OFFSET
        if 1 <= account_id <= STEAM32_MAX:
            return account_id, value
    elif 1 <= value <= STEAM32_MAX:
        return value, STEAM64_OFFSET + value
    raise ValueError(
        f"Steam ID '{raw}' is out of range for both 32-bit account ID and 64-bit SteamID64."
    )


@dataclass(frozen=True)
class SteamLoginUserEntry:
    """Single account entry parsed from Steam's config/loginusers.vdf."""

    profile: SteamProfileInfo
    most_recent: bool = False
    auto_login: bool = False
    remember_password: bool = False
    wants_offline_mode: bool = False
    vdf_path: Optional[Path] = None


@dataclass(frozen=True)
class SteamAccountSwitchResult:
    """Outcome of verifying and (when permitted) switching the local Steam account."""

    ok: bool
    message: str
    switched: bool = False
    steam_was_restarted: bool = False
    wants_offline_mode: bool = False
    matched_profile: Optional[SteamProfileInfo] = None


@dataclass(frozen=True)
class DotaUpdateStatus:
    """Dota 2 update/installation state derived from appmanifest_570.acf StateFlags."""

    state_flags: Optional[int]
    ready: bool
    needs_update: bool
    description: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "state_flags": self.state_flags,
            "ready": self.ready,
            "needs_update": self.needs_update,
            "description": self.description,
        }


@dataclass(frozen=True)
class FailoverStartupCheck:
    """Single non-blocking startup check result for `failover server`."""

    name: str
    ok: bool
    message: str


@dataclass(frozen=True)
class FailoverStartupCheckReport:
    """Aggregated startup checks for `failover server`."""

    checks: tuple[FailoverStartupCheck, ...]

    @property
    def warnings(self) -> list[str]:
        return [c.message for c in self.checks if not c.ok]


@dataclass(frozen=True)
class SteamProfileInfo:
    """Currently logged-in or last-logged-in local Steam profile details."""

    steam_id64: Optional[int] = None
    account_id: Optional[int] = None
    account_name: Optional[str] = None
    persona_name: Optional[str] = None
    is_active: bool = False
    source: str = "unknown"
    last_login_timestamp: Optional[int] = None
    steam_path: Optional[Path] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "steam_id64": self.steam_id64,
            "account_id": self.account_id,
            "account_name": self.account_name,
            "persona_name": self.persona_name,
            "is_active": self.is_active,
            "source": self.source,
            "last_login_timestamp": self.last_login_timestamp,
            "steam_path": str(self.steam_path) if self.steam_path else None,
        }


@dataclass(frozen=True)
class DotaStatus:
    """Local Dota 2 client status snapshot."""

    is_running: bool
    installed: bool
    dota_path: Optional[Path] = None
    executable_path: Optional[Path] = None
    size_bytes: Optional[int] = None
    client_version: Optional[str] = None
    version_date: Optional[str] = None
    version_time: Optional[str] = None
    source_revision: Optional[str] = None
    build_id: Optional[str] = None
    steam_profile: Optional[SteamProfileInfo] = None
    update_status: Optional[DotaUpdateStatus] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "is_running": self.is_running,
            "installed": self.installed,
            "dota_path": str(self.dota_path) if self.dota_path else None,
            "executable_path": str(self.executable_path) if self.executable_path else None,
            "size_bytes": self.size_bytes,
            "client_version": self.client_version,
            "version_date": self.version_date,
            "version_time": self.version_time,
            "source_revision": self.source_revision,
            "build_id": self.build_id,
            "steam_profile": self.steam_profile.to_dict() if self.steam_profile else None,
            "update_status": self.update_status.to_dict() if self.update_status else None,
        }


def _tokenize_vdf(text: str) -> list[str]:
    """Tokenize Valve KeyValues (VDF/ACF) text into strings and brace tokens."""
    tokens: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in " \t\r\n":
            i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            nl = text.find("\n", i + 2)
            if nl == -1:
                break
            i = nl + 1
            continue
        if ch in ("{", "}"):
            tokens.append(ch)
            i += 1
            continue
        if ch == '"':
            i += 1
            buf: list[str] = []
            while i < n:
                c = text[i]
                if c == "\\" and i + 1 < n:
                    nxt = text[i + 1]
                    if nxt in ('"', "\\"):
                        buf.append(nxt)
                        i += 2
                        continue
                    if nxt == "n":
                        buf.append("\n")
                        i += 2
                        continue
                    if nxt == "t":
                        buf.append("\t")
                        i += 2
                        continue
                if c == '"':
                    i += 1
                    break
                buf.append(c)
                i += 1
            tokens.append("".join(buf))
            continue
        # Unquoted token fallback
        start = i
        while i < n and text[i] not in ' \t\r\n{}"':
            i += 1
        tokens.append(text[start:i])
    return tokens


def _parse_vdf(text: str) -> dict[str, Any]:
    """Parse Valve KeyValues (VDF/ACF) text into nested dicts with lowercase keys."""
    tokens = _tokenize_vdf(text)
    idx = 0
    total = len(tokens)

    def _parse_section() -> dict[str, Any]:
        nonlocal idx
        section: dict[str, Any] = {}
        while idx < total:
            key = tokens[idx]
            if key == "}":
                idx += 1
                break
            if key == "{":
                idx += 1
                continue
            idx += 1
            if idx >= total:
                break
            if tokens[idx] == "{":
                idx += 1
                section[key.lower()] = _parse_section()
            else:
                section[key.lower()] = tokens[idx]
                idx += 1
        return section

    return _parse_section()


def _parse_int(value: Any) -> Optional[int]:
    if value is None:
        return None
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _parse_vdf_bool(value: Any) -> bool:
    if value is None:
        return False
    return str(value).strip() == "1"


@dataclass(frozen=True)
class LaunchDotaResult:
    """Outcome of attempting to launch the Dota 2 executable."""

    ok: bool
    message: str
    executable: Optional[Path] = None
    pid: Optional[int] = None
    warnings: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "message": self.message,
            "executable": str(self.executable) if self.executable else None,
            "pid": self.pid,
            "warnings": list(self.warnings),
        }


class DotaGameFinder:
    """Discovers local Dota 2 installations across Windows, Linux, and macOS."""

    @classmethod
    def find_installation(cls) -> Optional[Path]:
        """Search all Steam library roots for Dota 2 installation."""
        for root in cls.find_steam_library_folders():
            dota_dir = root / "steamapps" / "common" / "dota 2 beta"
            if (dota_dir / "game" / "dota").is_dir():
                return dota_dir.resolve()
        return None

    @classmethod
    def find_steam_roots(cls) -> list[Path]:
        """Discover primary Steam installation roots across supported platforms."""
        primary_steam_paths: list[Path] = []

        if sys.platform == "win32":
            try:
                import winreg

                for subkey in (r"Software\Valve\Steam", r"SOFTWARE\WOW6432Node\Valve\Steam"):
                    for root_hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                        try:
                            with winreg.OpenKey(root_hive, subkey) as key:
                                path_val, _ = winreg.QueryValueEx(key, "SteamPath")
                                if path_val:
                                    p = Path(path_val)
                                    if p.is_dir() and p not in primary_steam_paths:
                                        primary_steam_paths.append(p)
                        except Exception:
                            pass
            except Exception:
                pass

            standard_candidates = [
                Path("C:/Program Files (x86)/Steam"),
                Path("C:/Program Files/Steam"),
            ]
            for drive in "CDEFGHIJKLMNOPQRSTUVWXYZ":
                standard_candidates.append(Path(f"{drive}:/SteamLibrary"))
                standard_candidates.append(Path(f"{drive}:/Steam"))
                standard_candidates.append(Path(f"{drive}:/Games/Steam"))

            for cand in standard_candidates:
                if cand.is_dir() and cand not in primary_steam_paths:
                    primary_steam_paths.append(cand)

        elif sys.platform == "darwin":
            mac_path = Path.home() / "Library/Application Support/Steam"
            if mac_path.is_dir():
                primary_steam_paths.append(mac_path)

        else:
            linux_candidates = [
                Path.home() / ".local/share/Steam",
                Path.home() / ".steam/steam",
                Path.home() / ".steam/root",
                Path.home() / ".var/app/com.valvesoftware.Steam/data/Steam",
                Path.home() / ".var/app/com.valvesoftware.Steam/.local/share/Steam",
            ]
            for cand in linux_candidates:
                if cand.is_dir() and cand not in primary_steam_paths:
                    primary_steam_paths.append(cand)

        return primary_steam_paths

    @classmethod
    def find_steam_library_folders(cls) -> list[Path]:
        """Discover Steam library roots across supported platforms."""
        primary_steam_paths = cls.find_steam_roots()

        # Parse libraryfolders.vdf for extra libraries on all mounted drives
        all_library_folders: list[Path] = list(primary_steam_paths)

        for steam_root in primary_steam_paths:
            vdf_file = steam_root / "steamapps" / "libraryfolders.vdf"
            if not vdf_file.is_file():
                continue

            try:
                content = vdf_file.read_text(encoding="utf-8", errors="ignore")
                # Matches: "path" "D:\\SteamLibrary" or "path" "/mnt/storage/SteamLibrary"
                pattern = re.compile(r'"path"\s+"([^"]+)"')
                for match in pattern.finditer(content):
                    raw_path = match.group(1).replace("\\\\", "/")
                    lib_path = Path(raw_path)
                    if lib_path.is_dir() and lib_path not in all_library_folders:
                        all_library_folders.append(lib_path)
            except Exception:
                pass

        return all_library_folders

    @staticmethod
    def get_replays_directory(dota_path: Path) -> Path:
        """Return the target replays directory under game/dota/replays."""
        return dota_path / "game" / "dota" / "replays"

    @staticmethod
    def get_console_log_path(dota_path: Path) -> Path:
        """Return the expected Dota 2 console.log path under game/dota/console.log."""
        return dota_path / "game" / "dota" / "console.log"

    @staticmethod
    def parse_launch_options(raw: str, *, platform_name: Optional[str] = None) -> list[str]:
        """Strip leading/trailing whitespace and split raw Dota 2 launch options into argv tokens."""
        cleaned = raw.strip()
        if not cleaned:
            return []
        plat = sys.platform if platform_name is None else platform_name
        tokens = shlex.split(cleaned, posix=(plat != "win32"))
        if plat == "win32":
            # shlex.split(..., posix=False) retains surrounding quotes on quoted tokens.
            stripped: list[str] = []
            for tok in tokens:
                if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in ('"', "'"):
                    stripped.append(tok[1:-1])
                else:
                    stripped.append(tok)
            return stripped
        return tokens

    @staticmethod
    def get_executable_candidates(
        dota_path: Path,
        *,
        platform_name: Optional[str] = None,
    ) -> list[Path]:
        """Return candidate Dota 2 executable paths for the target OS."""
        plat = sys.platform if platform_name is None else platform_name
        if plat == "win32":
            return [dota_path / "game" / "bin" / "win64" / "dota2.exe"]
        if plat == "darwin":
            return [
                dota_path / "game" / "bin" / "osx64" / "dota2.app" / "Contents" / "MacOS" / "dota2",
                dota_path / "game" / "bin" / "osx64" / "dota2.app",
                dota_path / "game" / "dota.sh",
            ]
        return [
            dota_path / "game" / "bin" / "linuxsteamrt64" / "dota2",
            dota_path / "game" / "dota.sh",
        ]

    @classmethod
    def find_executable(
        cls,
        dota_path: Path,
        *,
        platform_name: Optional[str] = None,
    ) -> Optional[Path]:
        """Locate the first existing Dota 2 executable candidate under `dota_path`."""
        for candidate in cls.get_executable_candidates(dota_path, platform_name=platform_name):
            if candidate.exists():
                return candidate
        return None

    @staticmethod
    def has_display_environment(
        *,
        platform_name: Optional[str] = None,
        environ: Optional[dict[str, str]] = None,
    ) -> Tuple[bool, Optional[str]]:
        """Check display availability on Linux (prevents failing blindly in headless/Docker envs)."""
        plat = sys.platform if platform_name is None else platform_name
        if not plat.startswith("linux"):
            return True, None
        env = os.environ if environ is None else environ
        display = (env.get("DISPLAY") or "").strip()
        wayland = (env.get("WAYLAND_DISPLAY") or "").strip()
        if display or wayland:
            return True, None
        return (
            False,
            "No display server detected (DISPLAY and WAYLAND_DISPLAY are unset). "
            "Cannot launch Dota 2 in a headless or Docker environment.",
        )

    @classmethod
    def check_launch_support(
        cls,
        dota_path: Optional[Path] = None,
        *,
        platform_name: Optional[str] = None,
        environ: Optional[dict[str, str]] = None,
    ) -> Tuple[bool, Optional[str], Optional[Path]]:
        """
        Validate all safeguards required to launch Dota 2 safely on the current OS:
        1. Installation directory exists
        2. Platform executable file exists
        3. Executable matches current OS and has execute/read permission
        4. On Linux, DISPLAY or WAYLAND_DISPLAY is configured
        """
        plat = sys.platform if platform_name is None else platform_name

        # Check display early on Linux so headless/Docker failures report clearly.
        display_ok, display_reason = cls.has_display_environment(
            platform_name=plat,
            environ=environ,
        )
        if not display_ok:
            return False, display_reason, None

        resolved_install = (
            Path(dota_path).expanduser().resolve()
            if dota_path is not None
            else cls.find_installation()
        )
        if resolved_install is None:
            return (
                False,
                "Dota 2 installation could not be found. Pass --dota-path <DIR> to specify it.",
                None,
            )
        if not resolved_install.is_dir():
            return (
                False,
                f"Dota 2 directory does not exist: {resolved_install}",
                None,
            )

        exe_path = cls.find_executable(resolved_install, platform_name=plat)
        if exe_path is None:
            expected = ", ".join(
                str(c) for c in cls.get_executable_candidates(resolved_install, platform_name=plat)
            )
            return (
                False,
                f"Dota 2 executable not found under '{resolved_install}'. Expected one of: {expected}",
                None,
            )

        is_mac_bundle = plat == "darwin" and exe_path.is_dir() and exe_path.suffix == ".app"
        if not is_mac_bundle and not exe_path.is_file():
            return (
                False,
                f"Dota 2 executable path is not a file: {exe_path}",
                exe_path,
            )

        suffix = exe_path.suffix.lower()
        if plat == "win32":
            if suffix not in (".exe", ".bat", ".cmd", ".com"):
                return (
                    False,
                    f"Dota 2 path '{exe_path}' is not a Windows executable.",
                    exe_path,
                )
            if not os.access(exe_path, os.R_OK):
                return (
                    False,
                    f"Dota 2 executable is not readable/accessible: {exe_path}",
                    exe_path,
                )
        elif not is_mac_bundle:
            if suffix == ".exe":
                return (
                    False,
                    f"Cannot execute Windows binary '{exe_path.name}' on platform '{plat}'.",
                    exe_path,
                )
            if not os.access(exe_path, os.X_OK):
                return (
                    False,
                    f"Dota 2 executable is not marked executable on this OS: {exe_path} "
                    f"(try: chmod +x \"{exe_path}\").",
                    exe_path,
                )

        return True, None, exe_path

    @classmethod
    def launch_dota(
        cls,
        dota_path: Optional[Path] = None,
        *,
        extra_args: Optional[Sequence[str]] = None,
        platform_name: Optional[str] = None,
        environ: Optional[dict[str, str]] = None,
    ) -> LaunchDotaResult:
        """Validate safeguards and launch Dota 2 as a detached background process."""
        plat = sys.platform if platform_name is None else platform_name
        ok, reason, exe_path = cls.check_launch_support(
            dota_path=dota_path,
            platform_name=plat,
            environ=environ,
        )
        if not ok or exe_path is None:
            return LaunchDotaResult(
                ok=False,
                message=reason or "Unable to launch Dota 2.",
                executable=exe_path,
            )

        args = [str(a) for a in (extra_args or ())]
        is_mac_bundle = plat == "darwin" and exe_path.is_dir() and exe_path.suffix == ".app"
        if is_mac_bundle:
            cmd = ["open", "-a", str(exe_path)]
            if args:
                cmd.append("--args")
                cmd.extend(args)
        else:
            cmd = [str(exe_path), *args]

        popen_kwargs: dict[str, Any] = {
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "cwd": str(exe_path.parent if exe_path.is_file() else exe_path),
            "close_fds": True,
        }
        if plat == "win32":
            detached = getattr(subprocess, "DETACHED_PROCESS", 0)
            new_group = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            popen_kwargs["creationflags"] = detached | new_group
        else:
            popen_kwargs["start_new_session"] = True

        try:
            proc = subprocess.Popen(cmd, **popen_kwargs)
        except OSError as exc:
            return LaunchDotaResult(
                ok=False,
                message=f"Failed to launch Dota 2 ({exe_path}): {exc}",
                executable=exe_path,
            )

        return LaunchDotaResult(
            ok=True,
            message=f"Launched Dota 2: {exe_path} (pid={proc.pid})",
            executable=exe_path,
            pid=proc.pid,
        )

    @classmethod
    def is_dota_running(cls, *, platform_name: Optional[str] = None) -> bool:
        """Return True if a Dota 2 client process appears to be running on this machine."""
        plat = sys.platform if platform_name is None else platform_name
        if plat == "win32":
            return cls._is_process_running_windows("dota2.exe")
        try:
            proc = subprocess.run(
                ["pgrep", "-x", "dota2"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2,
                check=False,
            )
            return proc.returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False

    @staticmethod
    def _is_process_running_windows(image_name: str) -> bool:
        """Check whether an executable image name is running using Win32 Toolhelp32."""
        target = image_name.lower()
        try:
            import ctypes
            from ctypes import wintypes

            TH32CS_SNAPPROCESS = 0x00000002
            INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

            class PROCESSENTRY32W(ctypes.Structure):
                _fields_ = [
                    ("dwSize", wintypes.DWORD),
                    ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t),
                    ("th32ModuleID", wintypes.DWORD),
                    ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", ctypes.c_long),
                    ("dwFlags", wintypes.DWORD),
                    ("szExeFile", wintypes.WCHAR * 260),
                ]

            kernel32 = ctypes.windll.kernel32
            kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
            kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
            kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
            kernel32.Process32FirstW.restype = wintypes.BOOL
            kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
            kernel32.Process32NextW.restype = wintypes.BOOL
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

            snapshot = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
            if not snapshot or snapshot == INVALID_HANDLE_VALUE:
                return False

            try:
                entry = PROCESSENTRY32W()
                entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
                if not kernel32.Process32FirstW(snapshot, ctypes.byref(entry)):
                    return False
                while True:
                    if str(entry.szExeFile).lower() == target:
                        return True
                    if not kernel32.Process32NextW(snapshot, ctypes.byref(entry)):
                        break
                return False
            finally:
                kernel32.CloseHandle(snapshot)
        except Exception:
            return False

    @classmethod
    def build_steam_launch_uri(
        cls,
        *,
        app_id: int = FAILOVER_DOTA_APP_ID,
        extra_args: Optional[Sequence[str]] = None,
    ) -> str:
        """Build the Steam protocol URI for launching Dota 2."""
        args = [str(a) for a in (extra_args or ()) if str(a).strip()]
        if not args:
            return f"steam://rungameid/{int(app_id)}"
        encoded = quote(" ".join(args), safe="")
        return f"steam://run/{int(app_id)}//{encoded}/"

    @classmethod
    def launch_dota_via_steam(
        cls,
        *,
        extra_args: Optional[Sequence[str]] = None,
        platform_name: Optional[str] = None,
        environ: Optional[dict[str, str]] = None,
    ) -> LaunchDotaResult:
        """Launch Dota 2 through the Steam client using a steam:// URI."""
        plat = sys.platform if platform_name is None else platform_name
        display_ok, display_reason = cls.has_display_environment(
            platform_name=plat,
            environ=environ,
        )
        if not display_ok:
            return LaunchDotaResult(ok=False, message=display_reason or "No display server detected.")

        uri = cls.build_steam_launch_uri(extra_args=extra_args)
        try:
            if plat == "win32":
                os.startfile(uri)  # type: ignore[attr-defined]
            elif plat == "darwin":
                subprocess.Popen(
                    ["open", uri],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
            else:
                subprocess.Popen(
                    ["xdg-open", uri],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
        except OSError as exc:
            return LaunchDotaResult(
                ok=False,
                message=f"Failed to invoke Steam URI '{uri}': {exc}",
            )

        return LaunchDotaResult(
            ok=True,
            message=f"Requested Dota 2 launch via Steam URI: {uri}",
        )

    @staticmethod
    def read_steam_inf(dota_path: Path) -> dict[str, str]:
        """Read game/dota/steam.inf for ClientVersion and VersionDate."""
        inf_file = dota_path / "game" / "dota" / "steam.inf"
        info: dict[str, str] = {}
        if not inf_file.is_file():
            return info

        try:
            for line in inf_file.read_text(encoding="utf-8", errors="ignore").splitlines():
                line = line.strip()
                if "=" in line:
                    key, val = line.split("=", 1)
                    info[key.strip().lower()] = val.strip()
        except Exception:
            pass

        return info

    @staticmethod
    def check_compatibility(
        replay_version_tag: Optional[str],
        replay_patch: Optional[str],
        installed_info: dict[str, str],
    ) -> tuple[bool, Optional[str]]:
        """
        Evaluate playback compatibility between the replay file and current Dota 2 install.
        Returns (is_compatible, warning_message_or_none).
        """
        installed_client_version = installed_info.get("clientversion")
        if not installed_client_version:
            return True, None

        try:
            installed_ver_int = int(installed_client_version)
        except ValueError:
            return True, None

        replay_ver_int: Optional[int] = None
        if replay_version_tag:
            digits = re.search(r"\d+", replay_version_tag)
            if digits:
                try:
                    replay_ver_int = int(digits.group(0))
                except ValueError:
                    pass

        # If both build numbers are available
        if replay_ver_int is not None:
            delta = abs(installed_ver_int - replay_ver_int)
            # Within ~20 build increments is typically minor tweaks / same sub-patch
            if delta <= 20:
                return True, None

            # Different build version: warning
            patch_text = f" ({replay_patch})" if replay_patch else ""
            msg = (
                f"Version mismatch detected!\n"
                f"   - Replay Build:    v{replay_ver_int}{patch_text}\n"
                f"   - Installed Game:  v{installed_ver_int}\n"
                f"   This replay is from a different game update. Playing it in your current client\n"
                f"   might show missing visual effects, incorrect ability values, or fail to load."
            )
            return False, msg

        return True, None

    @classmethod
    def read_app_manifest(cls, dota_path: Path, *, app_id: int = FAILOVER_DOTA_APP_ID) -> dict[str, str]:
        """Read steamapps/appmanifest_<app_id>.acf relative to a Dota 2 install directory."""
        manifest_path = dota_path.parent.parent / f"appmanifest_{int(app_id)}.acf"
        if not manifest_path.is_file():
            return {}
        try:
            data = _parse_vdf(manifest_path.read_text(encoding="utf-8", errors="ignore"))
        except OSError:
            return {}
        app_state = data.get("appstate")
        if not isinstance(app_state, dict):
            return {}
        return {k: v for k, v in app_state.items() if isinstance(v, str)}

    @staticmethod
    def get_directory_size_on_disk(
        directory: Path,
        *,
        platform_name: Optional[str] = None,
    ) -> int:
        """
        Compute actual allocated on-disk size (bytes) of all regular files under `directory`.
        Skips symlinks to avoid loops and double-counting.
        """
        if not directory.is_dir():
            return 0

        plat = sys.platform if platform_name is None else platform_name
        get_compressed = None
        high_dword = None
        if plat == "win32":
            try:
                import ctypes
                from ctypes import wintypes

                kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
                kernel32.GetCompressedFileSizeW.argtypes = [
                    wintypes.LPCWSTR,
                    ctypes.POINTER(wintypes.DWORD),
                ]
                kernel32.GetCompressedFileSizeW.restype = wintypes.DWORD
                get_compressed = kernel32.GetCompressedFileSizeW
                high_dword = wintypes.DWORD()
                byref = ctypes.byref
                get_last_error = ctypes.get_last_error
            except Exception:
                get_compressed = None

        total_bytes = 0
        stack = [str(directory)]
        while stack:
            current = stack.pop()
            try:
                with os.scandir(current) as entries:
                    for entry in entries:
                        try:
                            if entry.is_symlink():
                                continue
                            if entry.is_dir(follow_symlinks=False):
                                stack.append(entry.path)
                                continue
                            if not entry.is_file(follow_symlinks=False):
                                continue
                            st = entry.stat(follow_symlinks=False)
                            if get_compressed is not None and high_dword is not None:
                                lo = get_compressed(entry.path, byref(high_dword))
                                if lo == 0xFFFFFFFF and get_last_error() != 0:
                                    total_bytes += st.st_size
                                else:
                                    total_bytes += (high_dword.value << 32) | lo
                            elif hasattr(st, "st_blocks") and st.st_blocks is not None:
                                total_bytes += int(st.st_blocks) * 512
                            else:
                                total_bytes += st.st_size
                        except OSError:
                            continue
            except OSError:
                continue

        return total_bytes

    @staticmethod
    def parse_loginusers_entries(vdf_path: Path) -> list[SteamLoginUserEntry]:
        """
        Parse Steam's config/loginusers.vdf file into detailed SteamLoginUserEntry records
        including RememberPassword, MostRecent, and AutoLogin flags.
        """
        if not vdf_path.is_file():
            return []
        try:
            data = _parse_vdf(vdf_path.read_text(encoding="utf-8", errors="ignore"))
        except OSError:
            return []

        users_block = data.get("users")
        if not isinstance(users_block, dict):
            return []

        steam_root = vdf_path.parent.parent if vdf_path.parent.name.lower() == "config" else None
        results: list[SteamLoginUserEntry] = []
        for raw_id, entry in users_block.items():
            if not isinstance(entry, dict):
                continue
            steam_id64 = _parse_int(raw_id)
            account_id = (
                steam_id64 - STEAM64_OFFSET
                if steam_id64 is not None and steam_id64 >= STEAM64_OFFSET
                else None
            )
            account_name = entry.get("accountname")
            persona_name = entry.get("personaname")
            timestamp = _parse_int(entry.get("timestamp"))
            most_recent = _parse_vdf_bool(entry.get("mostrecent"))
            auto_login = _parse_vdf_bool(entry.get("autologin"))
            remember_password = _parse_vdf_bool(entry.get("rememberpassword"))
            wants_offline_mode = _parse_vdf_bool(entry.get("wantsofflinemode"))

            profile = SteamProfileInfo(
                steam_id64=steam_id64,
                account_id=account_id,
                account_name=str(account_name) if account_name else None,
                persona_name=str(persona_name) if persona_name else None,
                is_active=False,
                source="loginusers_vdf",
                last_login_timestamp=timestamp,
                steam_path=steam_root,
            )
            results.append(
                SteamLoginUserEntry(
                    profile=profile,
                    most_recent=most_recent,
                    auto_login=auto_login,
                    remember_password=remember_password,
                    wants_offline_mode=wants_offline_mode,
                    vdf_path=vdf_path,
                )
            )
        return results

    @classmethod
    def parse_loginusers_vdf(cls, vdf_path: Path) -> list[tuple[SteamProfileInfo, bool, bool]]:
        """
        Parse Steam's config/loginusers.vdf file.
        Returns tuples of `(SteamProfileInfo, most_recent, auto_login)`.
        """
        return [
            (entry.profile, entry.most_recent, entry.auto_login)
            for entry in cls.parse_loginusers_entries(vdf_path)
        ]

    @classmethod
    def find_loginuser_entry(
        cls,
        steam_id: int | str,
        *,
        steam_roots: Optional[Sequence[Path]] = None,
        platform_name: Optional[str] = None,
    ) -> Optional[SteamLoginUserEntry]:
        """Look up a specific 32-bit or 64-bit Steam ID in local loginusers.vdf files."""
        target_account_id, target_steam_id64 = normalize_steam_id(steam_id)
        candidate_roots: list[Path] = []
        if steam_roots is not None:
            candidate_roots = [Path(r) for r in steam_roots]
        else:
            _active, _auto, reg_steam_path = cls._read_steam_session_state(
                platform_name=platform_name
            )
            if reg_steam_path is not None:
                candidate_roots.append(reg_steam_path)
            for root in cls.find_steam_roots():
                if root not in candidate_roots:
                    candidate_roots.append(root)

        for root in candidate_roots:
            vdf_file = root / "config" / "loginusers.vdf"
            if not vdf_file.is_file():
                continue
            for entry in cls.parse_loginusers_entries(vdf_file):
                if (
                    entry.profile.steam_id64 == target_steam_id64
                    or entry.profile.account_id == target_account_id
                ):
                    return entry
        return None

    @classmethod
    def is_steam_running(cls, *, platform_name: Optional[str] = None) -> bool:
        """Return True if a Steam client process is currently running on this machine."""
        plat = sys.platform if platform_name is None else platform_name
        if plat == "win32":
            return cls._is_process_running_windows("steam.exe")
        candidates = ("steam_osx", "Steam", "steam") if plat == "darwin" else ("steam",)
        for proc_name in candidates:
            try:
                proc = subprocess.run(
                    ["pgrep", "-x", proc_name],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=2,
                    check=False,
                )
                if proc.returncode == 0:
                    return True
            except (OSError, subprocess.SubprocessError):
                return False
        return False

    @classmethod
    def _find_steam_executable(
        cls,
        *,
        steam_path: Optional[Path] = None,
        platform_name: Optional[str] = None,
    ) -> Optional[Path]:
        plat = sys.platform if platform_name is None else platform_name
        if plat == "win32":
            try:
                import winreg

                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
                    raw_exe, _ = winreg.QueryValueEx(key, "SteamExe")
                    if raw_exe:
                        p = Path(str(raw_exe))
                        if p.is_file():
                            return p
            except Exception:
                pass
            roots = [steam_path] if steam_path is not None else cls.find_steam_roots()
            for root in roots:
                if root is None:
                    continue
                cand = Path(root) / "steam.exe"
                if cand.is_file():
                    return cand
            return None
        if plat == "darwin":
            mac_app = Path("/Applications/Steam.app")
            return mac_app if mac_app.exists() else None
        which_steam = shutil.which("steam")
        if which_steam:
            return Path(which_steam)
        roots = [steam_path] if steam_path is not None else cls.find_steam_roots()
        for root in roots:
            if root is None:
                continue
            cand = Path(root) / "steam.sh"
            if cand.is_file():
                return cand
        return None

    @classmethod
    def shutdown_steam_gracefully(
        cls,
        *,
        steam_path: Optional[Path] = None,
        timeout_seconds: float = FAILOVER_STEAM_SHUTDOWN_TIMEOUT_SECONDS,
        poll_interval: float = 0.5,
        platform_name: Optional[str] = None,
        is_running_fn: Optional[Callable[[], bool]] = None,
        clock: Callable[[], float] = time.monotonic,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> tuple[bool, str]:
        """Request a graceful Steam shutdown and wait for the client process to exit."""
        plat = sys.platform if platform_name is None else platform_name
        check_running = is_running_fn or (lambda: cls.is_steam_running(platform_name=plat))
        if not check_running():
            return True, "Steam is already stopped."

        steam_exe = cls._find_steam_executable(steam_path=steam_path, platform_name=plat)
        if plat == "win32":
            if steam_exe is None:
                return False, "Could not locate steam.exe to request graceful shutdown."
            cmd = [str(steam_exe), "-shutdown"]
        elif plat == "darwin":
            cmd = (
                ["open", "-a", "Steam", "--args", "-shutdown"]
                if steam_exe is None
                else ["osascript", "-e", 'quit app "Steam"']
            )
        else:
            cmd = [str(steam_exe), "-shutdown"] if steam_exe is not None else ["steam", "-shutdown"]

        try:
            subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError as exc:
            return False, f"Failed requesting graceful Steam shutdown: {exc}"

        deadline = clock() + max(1.0, float(timeout_seconds))
        while clock() < deadline:
            if not check_running():
                return True, "Steam exited gracefully."
            sleep_fn(max(0.1, float(poll_interval)))

        return (
            False,
            f"Steam did not exit within {timeout_seconds:g}s after graceful shutdown request.",
        )

    @classmethod
    def set_steam_auto_login_user(
        cls,
        account_name: str,
        *,
        platform_name: Optional[str] = None,
        registry_vdf_path: Optional[Path] = None,
    ) -> tuple[bool, str]:
        """Update Steam's AutoLoginUser setting for the next client launch."""
        cleaned = (account_name or "").strip()
        if not cleaned:
            return False, "Cannot set AutoLoginUser to an empty account name."

        plat = sys.platform if platform_name is None else platform_name
        if plat == "win32":
            try:
                import winreg

                with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
                    winreg.SetValueEx(key, "AutoLoginUser", 0, winreg.REG_SZ, cleaned)
                return True, f"Set Windows Steam AutoLoginUser to '{cleaned}'."
            except OSError as exc:
                return False, f"Failed updating Windows registry AutoLoginUser: {exc}"

        reg_path = (
            Path(registry_vdf_path)
            if registry_vdf_path is not None
            else Path.home() / ".steam" / "registry.vdf"
        )
        if not reg_path.is_file():
            return False, f"Steam registry file not found at: {reg_path}"

        try:
            content = reg_path.read_text(encoding="utf-8", errors="ignore")
            escaped = cleaned.replace("\\", "\\\\").replace('"', '\\"')
            pattern = re.compile(r'("AutoLoginUser"\s+")([^"]*)(")', re.IGNORECASE)
            if pattern.search(content):
                updated = pattern.sub(rf'\g<1>{escaped}\g<3>', content, count=1)
            else:
                steam_block = re.compile(r'("Steam"\s*\{\s*)', re.IGNORECASE)
                if not steam_block.search(content):
                    return (
                        False,
                        f"Could not locate Steam section in {reg_path} to update AutoLoginUser.",
                    )
                updated = steam_block.sub(
                    rf'\g<1>\t\t\t\t\t"AutoLoginUser"\t\t"{escaped}"\n',
                    content,
                    count=1,
                )
            tmp_path = reg_path.with_suffix(".vdf.tmp")
            tmp_path.write_text(updated, encoding="utf-8")
            os.replace(tmp_path, reg_path)
            return True, f"Updated AutoLoginUser to '{cleaned}' in {reg_path}."
        except OSError as exc:
            return False, f"Failed updating AutoLoginUser in {reg_path}: {exc}"

    @classmethod
    def ensure_steam_account(
        cls,
        target_steam_id: int | str,
        *,
        steam_roots: Optional[Sequence[Path]] = None,
        platform_name: Optional[str] = None,
        shutdown_timeout: float = FAILOVER_STEAM_SHUTDOWN_TIMEOUT_SECONDS,
        is_steam_running_fn: Optional[Callable[[], bool]] = None,
        get_profile_fn: Optional[Callable[[], Optional[SteamProfileInfo]]] = None,
        find_entry_fn: Optional[Callable[[int], Optional[SteamLoginUserEntry]]] = None,
        shutdown_fn: Optional[Callable[[Optional[Path]], tuple[bool, str]]] = None,
        set_auto_login_fn: Optional[Callable[[str], tuple[bool, str]]] = None,
    ) -> SteamAccountSwitchResult:
        """
        Verify the active (if Steam is running) or last logged-in Steam account matches
        `target_steam_id` (32-bit or 64-bit). On mismatch, check loginusers.vdf for
        RememberPassword == "1"; if allowed, gracefully exit Steam, switch AutoLoginUser,
        and report ready for launch.
        """
        try:
            target_account_id, target_steam_id64 = normalize_steam_id(target_steam_id)
        except ValueError as exc:
            return SteamAccountSwitchResult(ok=False, message=str(exc))

        plat = sys.platform if platform_name is None else platform_name
        check_running = is_steam_running_fn or (lambda: cls.is_steam_running(platform_name=plat))
        steam_running = bool(check_running())

        fetch_profile = get_profile_fn or (
            lambda: cls.get_steam_profile(steam_roots=steam_roots, platform_name=plat)
        )
        current_profile = fetch_profile()

        def _matches(profile: Optional[SteamProfileInfo]) -> bool:
            if profile is None:
                return False
            return (
                profile.steam_id64 == target_steam_id64
                or profile.account_id == target_account_id
            )

        if current_profile is not None:
            if steam_running and current_profile.is_active and _matches(current_profile):
                matched_entry = cls._safe_lookup_entry(current_profile.steam_id64, find_entry_fn, steam_roots, plat)
                return SteamAccountSwitchResult(
                    ok=True,
                    message=(
                        f"Active Steam account matches configured ID {target_steam_id64} "
                        f"(account_id={target_account_id})."
                    ),
                    wants_offline_mode=bool(matched_entry and matched_entry.wants_offline_mode),
                    matched_profile=current_profile,
                )
            if not steam_running and _matches(current_profile):
                matched_entry = cls._safe_lookup_entry(current_profile.steam_id64, find_entry_fn, steam_roots, plat)
                return SteamAccountSwitchResult(
                    ok=True,
                    message=(
                        f"Last logged-in Steam account matches configured ID {target_steam_id64} "
                        f"(account_id={target_account_id})."
                    ),
                    wants_offline_mode=bool(matched_entry and matched_entry.wants_offline_mode),
                    matched_profile=current_profile,
                )

        # Mismatch (or Steam running without active user match) -> inspect loginusers.vdf
        lookup_entry = find_entry_fn or (
            lambda sid64: cls.find_loginuser_entry(
                sid64, steam_roots=steam_roots, platform_name=plat
            )
        )
        entry = lookup_entry(target_steam_id64)

        current_desc = (
            f"{current_profile.steam_id64} ({current_profile.account_name or 'unknown'})"
            if current_profile is not None and current_profile.steam_id64 is not None
            else (current_profile.account_name if current_profile and current_profile.account_name else "unknown")
        )
        if entry is None:
            return SteamAccountSwitchResult(
                ok=False,
                message=(
                    f"Steam account mismatch: current/last={current_desc}, "
                    f"expected={target_steam_id64} (account_id={target_account_id}). "
                    "Target account was not found in loginusers.vdf; cancelled Dota 2 launch."
                ),
            )

        if not entry.remember_password:
            return SteamAccountSwitchResult(
                ok=False,
                message=(
                    f"Steam account mismatch: current/last={current_desc}, "
                    f"expected={target_steam_id64} ({entry.profile.account_name or 'unknown'}). "
                    "RememberPassword is not enabled (RememberPassword != '1'); cancelled Dota 2 launch."
                ),
            )

        target_account_name = (entry.profile.account_name or "").strip()
        if not target_account_name:
            return SteamAccountSwitchResult(
                ok=False,
                message=(
                    f"Steam account {target_steam_id64} found in loginusers.vdf with RememberPassword=1, "
                    "but AccountName is missing so AutoLoginUser cannot be updated."
                ),
            )

        restarted = False
        if steam_running:
            do_shutdown = shutdown_fn or (
                lambda sp: cls.shutdown_steam_gracefully(
                    steam_path=sp,
                    timeout_seconds=shutdown_timeout,
                    platform_name=plat,
                )
            )
            ok_down, down_msg = do_shutdown(entry.profile.steam_path)
            if not ok_down:
                return SteamAccountSwitchResult(
                    ok=False,
                    message=f"Cancelled Dota 2 launch: {down_msg}",
                )
            restarted = True

        do_set_auto = set_auto_login_fn or (
            lambda name: cls.set_steam_auto_login_user(name, platform_name=plat)
        )
        ok_switch, switch_msg = do_set_auto(target_account_name)
        if not ok_switch:
            return SteamAccountSwitchResult(
                ok=False,
                message=f"Cancelled Dota 2 launch: {switch_msg}",
            )

        return SteamAccountSwitchResult(
            ok=True,
            message=(
                f"Switched Steam AutoLoginUser to '{target_account_name}' "
                f"({target_steam_id64} / account_id={target_account_id}) "
                f"and ready to launch Dota 2."
            ),
            switched=True,
            steam_was_restarted=restarted,
            wants_offline_mode=entry.wants_offline_mode,
            matched_profile=entry.profile,
        )

    @classmethod
    def _safe_lookup_entry(
        cls,
        steam_id64: Optional[int],
        find_entry_fn: Optional[Callable[[int], Optional[SteamLoginUserEntry]]],
        steam_roots: Optional[Sequence[Path]],
        plat: str,
    ) -> Optional[SteamLoginUserEntry]:
        if steam_id64 is None:
            return None
        try:
            if find_entry_fn is not None:
                return find_entry_fn(steam_id64)
            return cls.find_loginuser_entry(steam_id64, steam_roots=steam_roots, platform_name=plat)
        except Exception:
            return None

    @classmethod
    def get_dota_update_status(
        cls,
        dota_path: Optional[Path] = None,
        *,
        manifest: Optional[dict[str, str]] = None,
    ) -> DotaUpdateStatus:
        """Inspect appmanifest_570.acf StateFlags to detect pending or active Dota 2 updates."""
        if manifest is None:
            resolved = Path(dota_path).expanduser().resolve() if dota_path else cls.find_installation()
            if resolved is None:
                return DotaUpdateStatus(
                    state_flags=None,
                    ready=False,
                    needs_update=False,
                    description="Dota 2 installation not found (cannot check update StateFlags).",
                )
            manifest = cls.read_app_manifest(resolved)

        flags_raw = manifest.get("stateflags")
        flags = _parse_int(flags_raw)
        if flags is None:
            return DotaUpdateStatus(
                state_flags=None,
                ready=True,
                needs_update=False,
                description="No StateFlags found in appmanifest_570.acf.",
            )

        flag_labels = (
            (16, "files missing"),
            (32, "files corrupt"),
            (2, "update required"),
            (256, "update started"),
            (512, "update paused"),
            (1024, "update running"),
            (64, "staging"),
            (128, "committing"),
            (131072, "validating"),
        )
        active_reasons = [label for bit, label in flag_labels if flags & bit]
        if active_reasons:
            return DotaUpdateStatus(
                state_flags=flags,
                ready=False,
                needs_update=True,
                description=f"Dota 2 update/repair detected (StateFlags={flags}: {', '.join(active_reasons)}).",
            )
        if flags == 4:
            return DotaUpdateStatus(
                state_flags=flags,
                ready=True,
                needs_update=False,
                description="Dota 2 is up to date and ready (StateFlags=4).",
            )
        return DotaUpdateStatus(
            state_flags=flags,
            ready=False,
            needs_update=True,
            description=f"Dota 2 manifest StateFlags={flags} (not fully ready; expected 4).",
        )

    @classmethod
    def wait_for_steam_login(
        cls,
        target_steam_id: int | str,
        *,
        steam_path: Optional[Path] = None,
        timeout_seconds: float = FAILOVER_STEAM_LOGIN_WAIT_SECONDS,
        max_attempts: int = FAILOVER_STEAM_LOGIN_MAX_ATTEMPTS,
        poll_interval: float = 1.0,
        platform_name: Optional[str] = None,
        is_steam_running_fn: Optional[Callable[[], bool]] = None,
        start_steam_fn: Optional[Callable[[], tuple[bool, str]]] = None,
        get_profile_fn: Optional[Callable[[], Optional[SteamProfileInfo]]] = None,
        clock: Callable[[], float] = time.monotonic,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> tuple[bool, str]:
        """
        Ensure Steam is started and logged into `target_steam_id` (ActiveUser match).
        Uses `timeout_seconds` per attempt for `max_attempts` attempts.
        """
        target_account_id, target_steam_id64 = normalize_steam_id(target_steam_id)
        plat = sys.platform if platform_name is None else platform_name
        check_running = is_steam_running_fn or (lambda: cls.is_steam_running(platform_name=plat))
        do_start = start_steam_fn or (
            lambda: cls.start_steam(steam_path=steam_path, platform_name=plat)
        )
        fetch_profile = get_profile_fn or (lambda: cls.get_steam_profile(platform_name=plat))

        last_reason = "Steam did not report an active matching user."
        for attempt in range(1, max(1, int(max_attempts)) + 1):
            if not check_running():
                ok_start, start_msg = do_start()
                if not ok_start:
                    last_reason = start_msg
                    continue

            deadline = clock() + max(0.1, float(timeout_seconds))
            while clock() < deadline:
                if check_running():
                    profile = fetch_profile()
                    if profile is not None and profile.is_active and (
                        profile.steam_id64 == target_steam_id64
                        or profile.account_id == target_account_id
                    ):
                        return (
                            True,
                            f"Steam is logged in as {target_steam_id64} (account_id={target_account_id}) "
                            f"[attempt {attempt}/{max_attempts}].",
                        )
                    if profile is not None and profile.is_active:
                        last_reason = (
                            f"Steam logged into wrong account {profile.steam_id64 or profile.account_id} "
                            f"instead of {target_steam_id64}."
                        )
                sleep_fn(max(0.05, float(poll_interval)))

        return (
            False,
            f"Steam failed to log into account {target_steam_id64} after {max_attempts} attempt(s) "
            f"({timeout_seconds:g}s each). Last status: {last_reason}",
        )

    @classmethod
    def wait_for_dota_running(
        cls,
        *,
        timeout_seconds: float = FAILOVER_DOTA_LAUNCH_WAIT_SECONDS,
        poll_interval: float = 1.0,
        platform_name: Optional[str] = None,
        is_dota_running_fn: Optional[Callable[[], bool]] = None,
        clock: Callable[[], float] = time.monotonic,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> bool:
        """Poll until dota2 process is detected or `timeout_seconds` elapses."""
        plat = sys.platform if platform_name is None else platform_name
        check_running = is_dota_running_fn or (lambda: cls.is_dota_running(platform_name=plat))
        deadline = clock() + max(0.1, float(timeout_seconds))
        while True:
            if check_running():
                return True
            if clock() >= deadline:
                return False
            sleep_fn(max(0.05, float(poll_interval)))

    @classmethod
    def run_failover_startup_checks(
        cls,
        *,
        steam_id: Optional[str] = None,
        launch_mode: str = "steam_uri",
        extra_args: Optional[Sequence[str]] = None,
        dota_path: Optional[Path] = None,
        auto_switch_steam_account: bool = True,
        min_free_disk_bytes: int = FAILOVER_MIN_FREE_DISK_BYTES,
        platform_name: Optional[str] = None,
    ) -> FailoverStartupCheckReport:
        """Run non-blocking startup checks for `failover server`."""
        plat = sys.platform if platform_name is None else platform_name
        checks: list[FailoverStartupCheck] = []

        # 1. steam_uri + --dota-launch-options warning
        if launch_mode == "steam_uri" and extra_args:
            checks.append(
                FailoverStartupCheck(
                    name="launch_options",
                    ok=False,
                    message=(
                        "steam_uri mode with --dota-launch-options uses steam://run/570//... "
                        "which triggers a Steam 'Confirm Launch Parameters' popup that can block unattended launch."
                    ),
                )
            )
        else:
            checks.append(
                FailoverStartupCheck(
                    name="launch_options",
                    ok=True,
                    message="Launch mode/options combination has no known modal blocker.",
                )
            )

        # 2. Dota 2 installation + disk space + StateFlags
        resolved_dota = (
            Path(dota_path).expanduser().resolve()
            if dota_path is not None
            else cls.find_installation()
        )
        if resolved_dota is None or not resolved_dota.is_dir():
            checks.append(
                FailoverStartupCheck(
                    name="dota_install",
                    ok=False,
                    message="Dota 2 installation directory could not be found.",
                )
            )
        else:
            checks.append(
                FailoverStartupCheck(
                    name="dota_install",
                    ok=True,
                    message=f"Dota 2 found at {resolved_dota}",
                )
            )
            upd = cls.get_dota_update_status(resolved_dota)
            checks.append(
                FailoverStartupCheck(
                    name="dota_update",
                    ok=not upd.needs_update,
                    message=upd.description,
                )
            )
            try:
                free_bytes = shutil.disk_usage(resolved_dota).free
                free_gb = free_bytes / (1024 ** 3)
                if free_bytes < min_free_disk_bytes:
                    checks.append(
                        FailoverStartupCheck(
                            name="disk_space",
                            ok=False,
                            message=f"Low free disk space on Dota 2 drive: {free_gb:.1f} GiB free.",
                        )
                    )
                else:
                    checks.append(
                        FailoverStartupCheck(
                            name="disk_space",
                            ok=True,
                            message=f"Disk space OK: {free_gb:.1f} GiB free.",
                        )
                    )
            except OSError:
                pass

        # 3. Steam running + profile + RememberPassword + WantsOfflineMode
        steam_running = cls.is_steam_running(platform_name=plat)
        checks.append(
            FailoverStartupCheck(
                name="steam_running",
                ok=steam_running,
                message=(
                    "Steam client is currently running."
                    if steam_running
                    else "Steam client is currently stopped (will be started on failover)."
                ),
            )
        )

        profile = cls.get_steam_profile(platform_name=plat)
        if steam_id:
            try:
                target_acct, target_sid64 = normalize_steam_id(steam_id)
                matches = bool(
                    profile
                    and (profile.steam_id64 == target_sid64 or profile.account_id == target_acct)
                )
                entry = cls.find_loginuser_entry(target_sid64, platform_name=plat)
                if matches and (not steam_running or (profile and profile.is_active)):
                    checks.append(
                        FailoverStartupCheck(
                            name="steam_account",
                            ok=True,
                            message=f"Steam account matches configured ID {target_sid64}.",
                        )
                    )
                elif entry is not None and entry.remember_password:
                    if not auto_switch_steam_account:
                        checks.append(
                            FailoverStartupCheck(
                                name="steam_account",
                                ok=True,
                                message=(
                                    f"Steam account differs from {target_sid64}, "
                                    f"but auto-switch is ready (RememberPassword=1)."
                                ),
                            )
                        )
                    else:
                        switch_res = cls.ensure_steam_account(
                            target_sid64, platform_name=plat
                        )
                        if not switch_res.ok:
                            checks.append(
                                FailoverStartupCheck(
                                    name="steam_account",
                                    ok=False,
                                    message=switch_res.message,
                                )
                            )
                        elif switch_res.steam_was_restarted and not entry.wants_offline_mode:
                            ok_login, login_msg = cls.wait_for_steam_login(
                                target_sid64,
                                steam_path=entry.profile.steam_path,
                                platform_name=plat,
                            )
                            checks.append(
                                FailoverStartupCheck(
                                    name="steam_account",
                                    ok=ok_login,
                                    message=f"{switch_res.message} {login_msg}",
                                )
                            )
                        else:
                            checks.append(
                                FailoverStartupCheck(
                                    name="steam_account",
                                    ok=True,
                                    message=switch_res.message,
                                )
                            )
                elif entry is not None:
                    checks.append(
                        FailoverStartupCheck(
                            name="steam_account",
                            ok=False,
                            message=(
                                f"Configured Steam ID {target_sid64} has RememberPassword=0; "
                                "failover launch would be cancelled on mismatch."
                            ),
                        )
                    )
                else:
                    checks.append(
                        FailoverStartupCheck(
                            name="steam_account",
                            ok=False,
                            message=(
                                f"Configured Steam ID {target_sid64} not found in loginusers.vdf; "
                                "failover launch would be cancelled."
                            ),
                        )
                    )
                if entry is not None and entry.wants_offline_mode:
                    checks.append(
                        FailoverStartupCheck(
                            name="steam_offline_mode",
                            ok=False,
                            message=(
                                f"Steam account {target_sid64} has WantsOfflineMode=1; "
                                "failover will only launch Steam (not Dota 2)."
                            ),
                        )
                    )
            except ValueError as exc:
                checks.append(
                    FailoverStartupCheck(name="steam_account", ok=False, message=str(exc))
                )
        elif profile is not None and profile.steam_id64 is not None:
            entry = cls.find_loginuser_entry(profile.steam_id64, platform_name=plat)
            if entry is not None and entry.wants_offline_mode:
                checks.append(
                    FailoverStartupCheck(
                        name="steam_offline_mode",
                        ok=False,
                        message=(
                            f"Steam account {profile.steam_id64} has WantsOfflineMode=1; "
                            "failover will only launch Steam (not Dota 2)."
                        ),
                    )
                )

        return FailoverStartupCheckReport(checks=tuple(checks))

    @classmethod
    def start_steam(
        cls,
        *,
        steam_path: Optional[Path] = None,
        platform_name: Optional[str] = None,
    ) -> tuple[bool, str]:
        """Start the Steam client detached so direct Dota 2 launches can authenticate."""
        plat = sys.platform if platform_name is None else platform_name
        steam_exe = cls._find_steam_executable(steam_path=steam_path, platform_name=plat)
        if plat == "darwin":
            cmd = ["open", "-a", "Steam"]
        elif steam_exe is not None:
            cmd = [str(steam_exe)]
        elif plat != "win32":
            cmd = ["steam"]
        else:
            return False, "Could not locate steam.exe to start Steam."
        try:
            popen_kwargs: dict[str, Any] = {
                "stdin": subprocess.DEVNULL,
                "stdout": subprocess.DEVNULL,
                "stderr": subprocess.DEVNULL,
                "close_fds": True,
            }
            if plat == "win32":
                popen_kwargs["creationflags"] = getattr(
                    subprocess, "DETACHED_PROCESS", 0
                ) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            else:
                popen_kwargs["start_new_session"] = True
            subprocess.Popen(cmd, **popen_kwargs)
            return True, f"Started Steam client: {' '.join(cmd)}"
        except OSError as exc:
            return False, f"Failed starting Steam client: {exc}"

    @classmethod
    def _read_steam_session_state(
        cls,
        *,
        platform_name: Optional[str] = None,
    ) -> tuple[Optional[int], Optional[str], Optional[Path]]:
        """
        Read `(active_user_id, auto_login_user, steam_path)` from OS Steam session state:
        - Windows: HKCU\\Software\\Valve\\Steam (ActiveProcess\\ActiveUser, AutoLoginUser, SteamPath)
        - Linux/macOS: ~/.steam/registry.vdf
        """
        plat = sys.platform if platform_name is None else platform_name
        active_user_id: Optional[int] = None
        auto_login_user: Optional[str] = None
        steam_path: Optional[Path] = None

        if plat == "win32":
            try:
                import winreg

                try:
                    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
                        try:
                            raw_path, _ = winreg.QueryValueEx(key, "SteamPath")
                            if raw_path:
                                p = Path(str(raw_path))
                                if p.is_dir():
                                    steam_path = p
                        except OSError:
                            pass
                        try:
                            raw_auto, _ = winreg.QueryValueEx(key, "AutoLoginUser")
                            if raw_auto and str(raw_auto).strip():
                                auto_login_user = str(raw_auto).strip()
                        except OSError:
                            pass
                except OSError:
                    pass

                try:
                    with winreg.OpenKey(
                        winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam\ActiveProcess"
                    ) as active_key:
                        raw_active, _ = winreg.QueryValueEx(active_key, "ActiveUser")
                        val = int(raw_active) & 0xFFFFFFFF
                        if val > 0:
                            active_user_id = val
                except (OSError, TypeError, ValueError):
                    pass
            except Exception:
                pass
            return active_user_id, auto_login_user, steam_path

        # Linux / macOS: ~/.steam/registry.vdf
        registry_vdf = Path.home() / ".steam" / "registry.vdf"
        if registry_vdf.is_file():
            try:
                data = _parse_vdf(registry_vdf.read_text(encoding="utf-8", errors="ignore"))
                steam_node = (
                    data.get("registry", {})
                    .get("hkcu", {})
                    .get("software", {})
                    .get("valve", {})
                    .get("steam", {})
                )
                if isinstance(steam_node, dict):
                    raw_auto = steam_node.get("autologinuser")
                    if isinstance(raw_auto, str) and raw_auto.strip():
                        auto_login_user = raw_auto.strip()
                    active_proc = steam_node.get("activeprocess")
                    if isinstance(active_proc, dict):
                        val = _parse_int(active_proc.get("activeuser"))
                        if val is not None and (val & 0xFFFFFFFF) > 0:
                            active_user_id = val & 0xFFFFFFFF
            except OSError:
                pass

        return active_user_id, auto_login_user, steam_path

    @classmethod
    def get_steam_profile(
        cls,
        *,
        steam_roots: Optional[Sequence[Path]] = None,
        platform_name: Optional[str] = None,
    ) -> Optional[SteamProfileInfo]:
        """
        Resolve the currently logged-in Steam profile, or the last profile logged in
        before shutdown if Steam is currently closed or logged out.
        """
        active_user_id, auto_login_user, reg_steam_path = cls._read_steam_session_state(
            platform_name=platform_name
        )

        candidate_roots: list[Path] = []
        if steam_roots is not None:
            candidate_roots = [Path(r) for r in steam_roots]
        else:
            if reg_steam_path is not None:
                candidate_roots.append(reg_steam_path)
            for root in cls.find_steam_roots():
                if root not in candidate_roots:
                    candidate_roots.append(root)

        parsed_entries: list[tuple[SteamProfileInfo, bool, bool]] = []
        resolved_steam_path: Optional[Path] = reg_steam_path
        for root in candidate_roots:
            vdf_file = root / "config" / "loginusers.vdf"
            if not vdf_file.is_file():
                continue
            entries = cls.parse_loginusers_vdf(vdf_file)
            if entries:
                parsed_entries = entries
                resolved_steam_path = root
                break

        # 1. Currently logged-in user (ActiveProcess\ActiveUser > 0)
        if active_user_id is not None and active_user_id > 0:
            for profile, _most_recent, _auto_login in parsed_entries:
                if profile.account_id == active_user_id:
                    return SteamProfileInfo(
                        steam_id64=profile.steam_id64,
                        account_id=profile.account_id,
                        account_name=profile.account_name,
                        persona_name=profile.persona_name,
                        is_active=True,
                        source="active_process",
                        last_login_timestamp=profile.last_login_timestamp,
                        steam_path=profile.steam_path or resolved_steam_path,
                    )
            return SteamProfileInfo(
                steam_id64=STEAM64_OFFSET + active_user_id,
                account_id=active_user_id,
                account_name=auto_login_user,
                persona_name=None,
                is_active=True,
                source="active_process",
                last_login_timestamp=None,
                steam_path=resolved_steam_path,
            )

        # 2. Last logged-in user before shutdown
        if parsed_entries:
            if auto_login_user:
                target_name = auto_login_user.lower()
                for profile, _most_recent, _auto_login in parsed_entries:
                    if profile.account_name and profile.account_name.lower() == target_name:
                        return profile

            recent_matches = [e[0] for e in parsed_entries if e[1]]
            if recent_matches:
                return max(recent_matches, key=lambda p: p.last_login_timestamp or 0)

            auto_matches = [e[0] for e in parsed_entries if e[2]]
            if auto_matches:
                return max(auto_matches, key=lambda p: p.last_login_timestamp or 0)

            return max((e[0] for e in parsed_entries), key=lambda p: p.last_login_timestamp or 0)

        if auto_login_user:
            return SteamProfileInfo(
                account_name=auto_login_user,
                is_active=False,
                source="auto_login_user",
                steam_path=resolved_steam_path,
            )

        return None

    @classmethod
    def get_dota_status(
        cls,
        dota_path: Optional[Path] = None,
        *,
        platform_name: Optional[str] = None,
    ) -> DotaStatus:
        """Gather local Dota 2 running state, install path, on-disk size, version, and Steam profile."""
        plat = sys.platform if platform_name is None else platform_name
        is_running = cls.is_dota_running(platform_name=plat)
        steam_profile = cls.get_steam_profile(platform_name=plat)

        resolved_path = (
            Path(dota_path).expanduser().resolve()
            if dota_path is not None
            else cls.find_installation()
        )
        if resolved_path is None or not resolved_path.is_dir():
            return DotaStatus(
                is_running=is_running,
                installed=False,
                dota_path=resolved_path,
                steam_profile=steam_profile,
            )

        exe_path = cls.find_executable(resolved_path, platform_name=plat)
        size_bytes = cls.get_directory_size_on_disk(resolved_path, platform_name=plat)
        steam_inf = cls.read_steam_inf(resolved_path)
        manifest = cls.read_app_manifest(resolved_path)
        update_status = cls.get_dota_update_status(manifest=manifest)

        return DotaStatus(
            is_running=is_running,
            installed=True,
            dota_path=resolved_path,
            executable_path=exe_path,
            size_bytes=size_bytes,
            client_version=steam_inf.get("clientversion") or None,
            version_date=steam_inf.get("versiondate") or None,
            version_time=steam_inf.get("versiontime") or None,
            source_revision=steam_inf.get("sourcerevision") or None,
            build_id=manifest.get("buildid") or None,
            steam_profile=steam_profile,
            update_status=update_status,
        )

    @classmethod
    def copy_replay(cls, replay_file: Path, dota_path: Optional[Path] = None) -> Path:
        """
        Copy replay file to Dota 2's replays directory.
        If dota_path is not specified, auto-discovers installation.
        """
        if dota_path is None:
            dota_path = cls.find_installation()
        if not dota_path:
            raise FileNotFoundError("Dota 2 installation could not be found.")

        replays_dir = cls.get_replays_directory(dota_path)
        replays_dir.mkdir(parents=True, exist_ok=True)
        dest_file = replays_dir / replay_file.name
        shutil.copy2(replay_file, dest_file)
        return dest_file
