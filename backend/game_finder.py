from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
from typing import Any, Optional, Sequence, Tuple
from urllib.parse import quote

from .config import FAILOVER_DOTA_APP_ID

STEAM64_OFFSET = 76561197960265728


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

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "message": self.message,
            "executable": str(self.executable) if self.executable else None,
            "pid": self.pid,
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
    def parse_loginusers_vdf(vdf_path: Path) -> list[tuple[SteamProfileInfo, bool, bool]]:
        """
        Parse Steam's config/loginusers.vdf file.
        Returns tuples of `(SteamProfileInfo, most_recent, auto_login)`.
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
        results: list[tuple[SteamProfileInfo, bool, bool]] = []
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
            results.append((profile, most_recent, auto_login))
        return results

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
