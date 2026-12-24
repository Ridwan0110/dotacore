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
    def find_steam_library_folders(cls) -> list[Path]:
        """Discover Steam library roots across supported platforms."""
        primary_steam_paths: list[Path] = []

        # 1. Platform-specific Steam root detection
        if sys.platform == "win32":
            # Registry check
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

            # Standard Windows directories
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
            # macOS default
            mac_path = Path.home() / "Library/Application Support/Steam"
            if mac_path.is_dir():
                primary_steam_paths.append(mac_path)

        else:
            # Linux (Standard, Flatpak, Snap)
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

        # 2. Parse libraryfolders.vdf for extra libraries on all mounted drives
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
