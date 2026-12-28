"""User-session background daemon manager for DotaCore.

Runs one or more WatchTask implementations (e.g. `auto-accept`, `failover-send`,
`failover-server`) cooperatively inside a single windowless background process
belonging to the logged-in user session (avoiding Windows Session 0 isolation).

Phase 1 IPC uses simple atomic files under ~/.dotacore/ (or DOTACORE_CONFIG_DIR):
  - daemon.pid          Running worker PID
  - daemon.status.json  Atomic status snapshot (PID, uptime, tasks, last event/error)
  - daemon.stop         Graceful stop signal file (triggers clean WatchTask.stop())
  - logs/daemon.log     Rotating UTF-8 log file
"""

from __future__ import annotations

from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import plistlib
import signal
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Callable, Iterator, Optional, Sequence
from xml.sax.saxutils import escape as xml_escape

from .config import (
    DAEMON_EPHEMERAL_DIRNAME,
    DAEMON_LAUNCHD_LABEL,
    DAEMON_LOCKABLE_TASKS,
    DAEMON_LOCKS_DIRNAME,
    DAEMON_LOGS_DIRNAME,
    DAEMON_LOG_BACKUP_COUNT,
    DAEMON_LOG_FILENAME,
    DAEMON_LOG_MAX_BYTES,
    DAEMON_PID_FILENAME,
    DAEMON_STATUS_FILENAME,
    DAEMON_STATUS_INTERVAL_SECONDS,
    DAEMON_STOP_FILENAME,
    DAEMON_STOP_TIMEOUT_SECONDS,
    DAEMON_SYSTEMD_UNIT_NAME,
    DAEMON_VALID_TASKS,
    DAEMON_WINDOWS_TASK_NAME,
    resolve_default_config_dir,
)
from .watch_engine import WatchTask


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_daemon_tasks(raw: str | Sequence[str]) -> tuple[str, ...]:
    """Parse, normalize, deduplicate, and validate daemon task names."""
    if isinstance(raw, str):
        parts = [p.strip().lower() for p in raw.split(",")]
    else:
        parts = []
        for item in raw:
            for piece in str(item).split(","):
                parts.append(piece.strip().lower())

    tasks: list[str] = []
    seen: set[str] = set()
    for part in parts:
        if not part:
            continue
        if part not in DAEMON_VALID_TASKS:
            allowed = ", ".join(DAEMON_VALID_TASKS)
            raise ValueError(
                f"Unknown daemon task '{part}'. Expected one or more of: {allowed}"
            )
        if part not in seen:
            seen.add(part)
            tasks.append(part)
    return tuple(tasks)


@dataclass(frozen=True)
class DaemonPaths:
    """Resolved filesystem paths used by the DotaCore user-session daemon."""

    base_dir: Path
    pid_file: Path
    status_file: Path
    stop_file: Path
    log_dir: Path
    log_file: Path
    locks_dir: Path
    ephemeral_dir: Path

    @classmethod
    def resolve(cls, base_dir: Optional[Path] = None) -> "DaemonPaths":
        root = (
            Path(base_dir).expanduser().resolve()
            if base_dir is not None
            else resolve_default_config_dir().resolve()
        )
        log_dir = root / DAEMON_LOGS_DIRNAME
        return cls(
            base_dir=root,
            pid_file=root / DAEMON_PID_FILENAME,
            status_file=root / DAEMON_STATUS_FILENAME,
            stop_file=root / DAEMON_STOP_FILENAME,
            log_dir=log_dir,
            log_file=log_dir / DAEMON_LOG_FILENAME,
            locks_dir=root / DAEMON_LOCKS_DIRNAME,
            ephemeral_dir=root / DAEMON_EPHEMERAL_DIRNAME,
        )

    def lock_file(self, task_key: str) -> Path:
        return self.locks_dir / f"{task_key}.lock"

    def ephemeral_paths(self, task_key: str) -> "DaemonPaths":
        eph_root = self.ephemeral_dir / task_key
        return DaemonPaths(
            base_dir=self.base_dir,
            pid_file=eph_root / DAEMON_PID_FILENAME,
            status_file=eph_root / DAEMON_STATUS_FILENAME,
            stop_file=eph_root / DAEMON_STOP_FILENAME,
            log_dir=self.log_dir,
            log_file=self.log_dir / f"{task_key}.log",
            locks_dir=self.locks_dir,
            ephemeral_dir=self.ephemeral_dir,
        )


@dataclass(frozen=True)
class TaskLockInfo:
    """Metadata describing the live owner of a per-task lock."""

    task: str
    pid: int
    owner: str  # "primary" | "ephemeral"
    started_at: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "task": self.task,
            "pid": self.pid,
            "owner": self.owner,
            "started_at": self.started_at,
        }


@dataclass(frozen=True)
class DaemonStatus:
    """Snapshot of the background daemon state."""

    running: bool
    state: str  # "running" | "stopping" | "stopped" | "stale_pid"
    pid: Optional[int] = None
    tasks: tuple[str, ...] = ()
    started_at: Optional[str] = None
    uptime_seconds: Optional[float] = None
    updated_at: Optional[str] = None
    last_event: Optional[str] = None
    last_error: Optional[str] = None
    pid_file: Optional[Path] = None
    status_file: Optional[Path] = None
    log_file: Optional[Path] = None
    autostart_installed: bool = False
    autostart_location: Optional[str] = None
    owner: str = "primary"
    config_source: Optional[str] = None  # "config" | "cli" | None
    config_snapshot: Optional[dict[str, Any]] = None
    config_stale: bool = False
    config_warning: Optional[str] = None
    ephemeral: tuple["DaemonStatus", ...] = ()

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "running": self.running,
            "state": self.state,
            "owner": self.owner,
            "pid": self.pid,
            "tasks": list(self.tasks),
            "started_at": self.started_at,
            "uptime_seconds": self.uptime_seconds,
            "updated_at": self.updated_at,
            "last_event": self.last_event,
            "last_error": self.last_error,
            "pid_file": str(self.pid_file) if self.pid_file else None,
            "status_file": str(self.status_file) if self.status_file else None,
            "log_file": str(self.log_file) if self.log_file else None,
        }
        if self.owner == "primary":
            payload["autostart_installed"] = self.autostart_installed
            payload["autostart_location"] = self.autostart_location
            payload["config_source"] = self.config_source
            payload["config_snapshot"] = self.config_snapshot
            payload["config_stale"] = self.config_stale
            payload["config_warning"] = self.config_warning
            payload["ephemeral"] = [e.to_dict() for e in self.ephemeral]
        return payload


@dataclass(frozen=True)
class DaemonOperationResult:
    """Outcome of a daemon lifecycle or autostart action."""

    ok: bool
    message: str
    pid: Optional[int] = None
    status: Optional[DaemonStatus] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "message": self.message,
            "pid": self.pid,
            "status": self.status.to_dict() if self.status else None,
        }


def _atomic_write_text(path: Path, content: str) -> None:
    """Atomically write UTF-8 text via a temp file in the same directory."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
            fh.flush()
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def write_pid_file(pid_file: Path, pid: int) -> None:
    _atomic_write_text(pid_file, f"{int(pid)}\n")


def read_pid_file(pid_file: Path) -> Optional[int]:
    if not pid_file.is_file():
        return None
    try:
        raw = pid_file.read_text(encoding="utf-8", errors="ignore").strip()
        pid = int(raw)
        return pid if pid > 0 else None
    except (OSError, ValueError):
        return None


def write_status_file(status_file: Path, payload: dict[str, Any]) -> None:
    _atomic_write_text(status_file, json.dumps(payload, indent=2) + "\n")


def read_status_file(status_file: Path) -> dict[str, Any]:
    if not status_file.is_file():
        return {}
    try:
        data = json.loads(status_file.read_text(encoding="utf-8", errors="ignore"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def remove_file_quietly(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def check_task_lock(
    paths: DaemonPaths,
    task_key: str,
    *,
    pid_alive_fn: Callable[[int], bool] = lambda p: is_pid_running(p),
) -> Optional[TaskLockInfo]:
    """Return active lock holder for `task_key`, automatically cleaning up stale locks."""
    lock_path = paths.lock_file(task_key)
    if not lock_path.is_file():
        return None
    try:
        data = json.loads(lock_path.read_text(encoding="utf-8", errors="ignore"))
        pid = int(data.get("pid", 0))
    except (OSError, ValueError, TypeError, AttributeError):
        remove_file_quietly(lock_path)
        return None

    if pid <= 0 or not pid_alive_fn(pid):
        remove_file_quietly(lock_path)
        return None

    return TaskLockInfo(
        task=str(data.get("task") or task_key),
        pid=pid,
        owner=str(data.get("owner") or "unknown"),
        started_at=data.get("started_at"),
    )


def find_lock_conflicts(
    paths: DaemonPaths,
    task_keys: Sequence[str],
    *,
    exclude_pid: Optional[int] = None,
    pid_alive_fn: Callable[[int], bool] = lambda p: is_pid_running(p),
) -> list[TaskLockInfo]:
    """Return live lock holders conflicting with any key in `task_keys`."""
    conflicts: list[TaskLockInfo] = []
    for key in task_keys:
        holder = check_task_lock(paths, key, pid_alive_fn=pid_alive_fn)
        if holder is not None and (exclude_pid is None or holder.pid != exclude_pid):
            conflicts.append(holder)
    return conflicts


def format_lock_conflict(conflict: TaskLockInfo) -> str:
    """Human-readable conflict message when a task is already locked by another instance."""
    if conflict.owner == "primary":
        return (
            f"Task '{conflict.task}' is already running (pid={conflict.pid}, primary daemon). "
            "Stop it first or run `dotacore daemon restart`."
        )
    if conflict.owner == "foreground":
        return (
            f"Task '{conflict.task}' is already running (pid={conflict.pid}, foreground). "
            "Stop it first before starting another instance."
        )
    return (
        f"Task '{conflict.task}' is already running (pid={conflict.pid}, ephemeral daemon). "
        f"Stop it first with `dotacore daemon stop --task {conflict.task}`."
    )


@contextmanager
def task_lock_guard(
    task_keys: Sequence[str],
    *,
    owner: str = "foreground",
    base_dir: Optional[Path] = None,
    pid_alive_fn: Callable[[int], bool] = lambda p: is_pid_running(p),
) -> Iterator[tuple[bool, Optional[TaskLockInfo]]]:
    """
    Acquire per-task locks for a foreground run and release them on exit.

    If the current process already holds a lock (e.g. running inside `_run_ephemeral`),
    that lock is preserved without overwriting its owner or releasing it early.
    """
    paths = DaemonPaths.resolve(base_dir)
    my_pid = os.getpid()
    to_acquire: list[str] = []
    for key in task_keys:
        holder = check_task_lock(paths, key, pid_alive_fn=pid_alive_fn)
        if holder is not None and holder.pid == my_pid:
            continue
        if holder is not None:
            yield False, holder
            return
        to_acquire.append(key)

    if not to_acquire:
        yield True, None
        return

    acquired, conflict = acquire_task_locks(
        paths,
        to_acquire,
        owner=owner,
        pid=my_pid,
        pid_alive_fn=pid_alive_fn,
    )
    if not acquired:
        yield False, conflict
        return

    try:
        yield True, None
    finally:
        release_task_locks(paths, to_acquire, pid=my_pid)


def acquire_task_locks(
    paths: DaemonPaths,
    task_keys: Sequence[str],
    *,
    owner: str,
    pid: Optional[int] = None,
    pid_alive_fn: Callable[[int], bool] = lambda p: is_pid_running(p),
) -> tuple[bool, Optional[TaskLockInfo]]:
    """Atomically acquire per-task locks (all-or-nothing, rolling back on conflict)."""
    my_pid = os.getpid() if pid is None else int(pid)
    paths.locks_dir.mkdir(parents=True, exist_ok=True)
    acquired: list[str] = []

    for key in task_keys:
        holder = check_task_lock(paths, key, pid_alive_fn=pid_alive_fn)
        if holder is not None and holder.pid != my_pid:
            release_task_locks(paths, acquired, pid=my_pid)
            return False, holder

        lock_path = paths.lock_file(key)
        payload = json.dumps(
            {
                "task": key,
                "pid": my_pid,
                "owner": owner,
                "started_at": utc_now_iso(),
            },
            indent=2,
        ) + "\n"
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(payload)
            acquired.append(key)
        except FileExistsError:
            holder = check_task_lock(paths, key, pid_alive_fn=pid_alive_fn)
            if holder is not None and holder.pid != my_pid:
                release_task_locks(paths, acquired, pid=my_pid)
                return False, holder
            # Stale lock disappeared or belongs to us; overwrite atomically.
            _atomic_write_text(lock_path, payload)
            acquired.append(key)

    return True, None


def release_task_locks(
    paths: DaemonPaths,
    task_keys: Sequence[str],
    *,
    pid: Optional[int] = None,
) -> None:
    """Release lock files owned by `pid` (defaults to current process)."""
    my_pid = os.getpid() if pid is None else int(pid)
    for key in task_keys:
        lock_path = paths.lock_file(key)
        if not lock_path.is_file():
            continue
        try:
            data = json.loads(lock_path.read_text(encoding="utf-8", errors="ignore"))
            if int(data.get("pid", 0)) == my_pid:
                remove_file_quietly(lock_path)
        except (OSError, ValueError, TypeError, AttributeError):
            remove_file_quietly(lock_path)


def format_config_drift_warning(
    running_snapshot: dict[str, Any],
    current_snapshot: dict[str, Any],
) -> Optional[str]:
    """Compare running daemon config snapshot with current config.yaml values."""
    diffs: list[str] = []
    run_tasks = list(running_snapshot.get("tasks") or [])
    cur_tasks = list(current_snapshot.get("tasks") or [])
    if run_tasks != cur_tasks:
        diffs.append(
            f"tasks (running: {','.join(run_tasks) or 'none'}; "
            f"config: {','.join(cur_tasks) or 'none'})"
        )
    run_rf = bool(running_snapshot.get("auto_accept_restore_focus", False))
    cur_rf = bool(current_snapshot.get("auto_accept_restore_focus", False))
    if run_rf != cur_rf:
        diffs.append(
            f"auto_accept_restore_focus (running: {str(run_rf).lower()}; "
            f"config: {str(cur_rf).lower()})"
        )
    if "archive" in run_tasks or "archive" in cur_tasks:
        for field in (
            "archive_profile_id",
            "archive_interval_hours",
            "archive_scan_limit",
            "archive_dir",
            "archive_no_parse",
        ):
            if field in running_snapshot or field in current_snapshot:
                rv = running_snapshot.get(field)
                cv = current_snapshot.get(field)
                if rv != cv:
                    diffs.append(f"{field} (running: {rv!r}; config: {cv!r})")
    if not diffs:
        return None
    return (
        f"Config changed since daemon started [{'; '.join(diffs)}]. "
        "Run `dotacore daemon restart` to apply."
    )


def is_pid_running(pid: int, *, platform_name: Optional[str] = None) -> bool:
    """Check whether a process with `pid` is currently alive."""
    if pid <= 0:
        return False
    plat = sys.platform if platform_name is None else platform_name
    if plat == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            STILL_ACTIVE = 259
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            kernel32.OpenProcess.restype = wintypes.HANDLE
            kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
            kernel32.GetExitCodeProcess.restype = wintypes.BOOL
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
            if not handle:
                return False
            try:
                exit_code = wintypes.DWORD()
                if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    return False
                return int(exit_code.value) == STILL_ACTIVE
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return False

    try:
        os.kill(int(pid), 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def create_daemon_logger(
    log_file: Path,
    *,
    max_bytes: int = DAEMON_LOG_MAX_BYTES,
    backup_count: int = DAEMON_LOG_BACKUP_COUNT,
    logger_name: str = "dotacore.daemon",
) -> logging.Logger:
    """Create or reconfigure a rotating UTF-8 file logger for the daemon worker."""
    log_file.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger(logger_name)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        try:
            handler.close()
        except Exception:
            pass

    handler = RotatingFileHandler(
        log_file,
        maxBytes=max_bytes,
        backupCount=backup_count,
        encoding="utf-8",
    )
    handler.setFormatter(
        logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", "%Y-%m-%d %H:%M:%S")
    )
    logger.addHandler(handler)
    return logger


def read_log_tail(log_file: Path, *, lines: int = 50) -> list[str]:
    """Return the last `lines` lines from `log_file` (empty list if missing)."""
    if not log_file.is_file() or lines <= 0:
        return []
    try:
        with log_file.open("r", encoding="utf-8", errors="replace") as fh:
            return [line.rstrip("\r\n") for line in deque(fh, maxlen=lines)]
    except OSError:
        return []


def resolve_windowless_python(
    python_executable: Optional[str] = None,
    *,
    platform_name: Optional[str] = None,
) -> str:
    """Prefer `pythonw.exe` on Windows so background daemon launches without a console."""
    exe = python_executable or sys.executable
    plat = sys.platform if platform_name is None else platform_name
    if plat == "win32":
        exe_path = Path(exe)
        if exe_path.name.lower() == "python.exe":
            pythonw = exe_path.with_name("pythonw.exe")
            if pythonw.is_file():
                return str(pythonw)
    return exe


def build_daemon_worker_command(
    *,
    python_executable: Optional[str] = None,
    platform_name: Optional[str] = None,
    tasks: Optional[Sequence[str]] = None,
    config_path: Optional[Path] = None,
    vault_path: Optional[Path] = None,
    dota_path: Optional[Path] = None,
    dota_log_path: Optional[Path] = None,
    restore_focus: Optional[bool] = None,
) -> list[str]:
    """Build the argv used to launch the detached daemon worker process."""
    exe = resolve_windowless_python(python_executable, platform_name=platform_name)
    cmd = [exe, "-m", "dotacore", "daemon", "_run"]
    if tasks:
        cmd.extend(["--tasks", ",".join(tasks)])
    if config_path is not None:
        cmd.extend(["--config-path", str(Path(config_path).expanduser().resolve())])
    if vault_path is not None:
        cmd.extend(["--vault-path", str(Path(vault_path).expanduser().resolve())])
    if dota_path is not None:
        cmd.extend(["--dota-path", str(Path(dota_path).expanduser().resolve())])
    if dota_log_path is not None:
        cmd.extend(["--dota-log-path", str(Path(dota_log_path).expanduser().resolve())])
    if restore_focus is True:
        cmd.append("--restore-focus")
    elif restore_focus is False:
        cmd.append("--no-restore-focus")
    return cmd


def build_ephemeral_worker_command(
    *,
    task_key: str,
    forwarded_argv: Sequence[str],
    python_executable: Optional[str] = None,
    platform_name: Optional[str] = None,
) -> list[str]:
    """Build argv to launch an isolated ephemeral daemon worker for a single command."""
    exe = resolve_windowless_python(python_executable, platform_name=platform_name)
    return [exe, "-m", "dotacore", "daemon", "_run_ephemeral", "--task", task_key, "--", *forwarded_argv]


class DaemonControlTask(WatchTask):
    """Lightweight WatchTask managing daemon stop-file signaling, status heartbeat, and config drift alerts."""

    name = "daemon_control"
    interval_seconds = 0.5

    def __init__(
        self,
        paths: DaemonPaths,
        stop_event: threading.Event,
        *,
        tasks: Sequence[str],
        pid: Optional[int] = None,
        owner: str = "primary",
        config_source: Optional[str] = None,
        config_snapshot: Optional[dict[str, Any]] = None,
        current_config_fn: Optional[Callable[[], dict[str, Any]]] = None,
        on_config_drift: Optional[Callable[[str], None]] = None,
        status_interval: float = DAEMON_STATUS_INTERVAL_SECONDS,
        on_stop_requested: Optional[Callable[[str], None]] = None,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.paths = paths
        self.stop_event = stop_event
        self.tasks = tuple(tasks)
        self.pid = os.getpid() if pid is None else int(pid)
        self.owner = owner
        self.config_source = config_source
        self.config_snapshot = dict(config_snapshot) if config_snapshot is not None else None
        self._current_config_fn = current_config_fn
        self._on_config_drift = on_config_drift
        self.status_interval = max(0.2, float(status_interval))
        self._on_stop_requested = on_stop_requested
        self._clock = clock

        self.started_at = utc_now_iso()
        self._started_mono = self._clock()
        self._next_status_write = 0.0
        self._last_event: Optional[str] = None
        self._last_error: Optional[str] = None
        self._last_drift_warning: Optional[str] = None
        self._state: str = "running"

    def record_event(self, message: str) -> None:
        self._last_event = message

    def record_error(self, message: str) -> None:
        self._last_error = message

    def _build_payload(self, *, state: Optional[str] = None) -> dict[str, Any]:
        active_state = state or self._state
        return {
            "running": active_state in ("running", "stopping"),
            "state": active_state,
            "owner": self.owner,
            "pid": self.pid,
            "tasks": list(self.tasks),
            "started_at": self.started_at,
            "uptime_seconds": round(max(0.0, self._clock() - self._started_mono), 1),
            "updated_at": utc_now_iso(),
            "last_event": self._last_event,
            "last_error": self._last_error,
            "config_source": self.config_source,
            "config_snapshot": self.config_snapshot,
            "config_warning": self._last_drift_warning,
        }

    def _check_config_drift(self) -> None:
        if (
            self.config_source != "config"
            or self.config_snapshot is None
            or self._current_config_fn is None
        ):
            return
        try:
            current = self._current_config_fn()
        except Exception:
            return
        warning = format_config_drift_warning(self.config_snapshot, current)
        if warning and warning != self._last_drift_warning:
            self._last_drift_warning = warning
            if self._on_config_drift is not None:
                self._on_config_drift(warning)
        elif warning is None:
            self._last_drift_warning = None

    def write_status(self, *, state: Optional[str] = None) -> None:
        write_status_file(self.paths.status_file, self._build_payload(state=state))

    def start(self) -> None:
        remove_file_quietly(self.paths.stop_file)
        write_pid_file(self.paths.pid_file, self.pid)
        self.write_status(state="running")
        self._next_status_write = self._clock() + self.status_interval

    def tick(self) -> None:
        if self.paths.stop_file.is_file():
            reason = "daemon_stop"
            try:
                text = self.paths.stop_file.read_text(encoding="utf-8", errors="ignore").strip()
                if text:
                    reason = text
            except OSError:
                pass
            remove_file_quietly(self.paths.stop_file)
            self._state = "stopping"
            self.write_status(state="stopping")
            if self._on_stop_requested is not None:
                self._on_stop_requested(reason)
            self.stop_event.set()
            return

        now = self._clock()
        if now >= self._next_status_write:
            self._check_config_drift()
            self.write_status(state="running")
            self._next_status_write = now + self.status_interval

    def stop(self) -> None:
        self._state = "stopped"
        try:
            self.write_status(state="stopped")
        except OSError:
            pass
        remove_file_quietly(self.paths.pid_file)
        remove_file_quietly(self.paths.stop_file)


def _build_windows_task_xml(
    command_args: Sequence[str],
    *,
    working_dir: Path,
    description: str = "DotaCore user-session background daemon",
) -> str:
    """Build a Task Scheduler XML definition that runs hidden in the interactive user session."""
    exe = xml_escape(str(command_args[0]))
    args_str = xml_escape(subprocess.list2cmdline(list(command_args[1:]))) if len(command_args) > 1 else ""
    work_dir = xml_escape(str(working_dir))
    desc = xml_escape(description)
    return (
        '<?xml version="1.0" encoding="UTF-16"?>\n'
        '<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">\n'
        "  <RegistrationInfo>\n"
        f"    <Description>{desc}</Description>\n"
        "  </RegistrationInfo>\n"
        "  <Triggers>\n"
        "    <LogonTrigger>\n"
        "      <Enabled>true</Enabled>\n"
        "    </LogonTrigger>\n"
        "  </Triggers>\n"
        "  <Principals>\n"
        '    <Principal id="Author">\n'
        "      <LogonType>InteractiveToken</LogonType>\n"
        "      <RunLevel>LeastPrivilege</RunLevel>\n"
        "    </Principal>\n"
        "  </Principals>\n"
        "  <Settings>\n"
        "    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>\n"
        "    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>\n"
        "    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>\n"
        "    <AllowHardTerminate>true</AllowHardTerminate>\n"
        "    <StartWhenAvailable>true</StartWhenAvailable>\n"
        "    <AllowStartOnDemand>true</AllowStartOnDemand>\n"
        "    <Enabled>true</Enabled>\n"
        "    <Hidden>true</Hidden>\n"
        "    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>\n"
        "    <RestartOnFailure>\n"
        "      <Interval>PT1M</Interval>\n"
        "      <Count>3</Count>\n"
        "    </RestartOnFailure>\n"
        "  </Settings>\n"
        '  <Actions Context="Author">\n'
        "    <Exec>\n"
        f"      <Command>{exe}</Command>\n"
        f"      <Arguments>{args_str}</Arguments>\n"
        f"      <WorkingDirectory>{work_dir}</WorkingDirectory>\n"
        "    </Exec>\n"
        "  </Actions>\n"
        "</Task>\n"
    )


def _systemd_unit_path() -> Path:
    return Path.home() / ".config" / "systemd" / "user" / DAEMON_SYSTEMD_UNIT_NAME


def _launchd_plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{DAEMON_LAUNCHD_LABEL}.plist"


def check_autostart_status(*, platform_name: Optional[str] = None) -> tuple[bool, Optional[str]]:
    """Return `(is_installed, human_readable_location)` for OS login autostart."""
    plat = sys.platform if platform_name is None else platform_name
    if plat == "win32":
        try:
            proc = subprocess.run(
                ["schtasks", "/Query", "/TN", DAEMON_WINDOWS_TASK_NAME],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=False,
            )
            if proc.returncode == 0:
                return True, f"Task Scheduler: {DAEMON_WINDOWS_TASK_NAME}"
            return False, f"Task Scheduler: {DAEMON_WINDOWS_TASK_NAME}"
        except (OSError, subprocess.SubprocessError):
            return False, f"Task Scheduler: {DAEMON_WINDOWS_TASK_NAME}"
    if plat == "darwin":
        plist_path = _launchd_plist_path()
        return plist_path.is_file(), str(plist_path)
    unit_path = _systemd_unit_path()
    return unit_path.is_file(), str(unit_path)


def install_autostart(
    command_args: Sequence[str],
    *,
    working_dir: Optional[Path] = None,
    platform_name: Optional[str] = None,
) -> DaemonOperationResult:
    """Register the daemon worker to start automatically at user login."""
    plat = sys.platform if platform_name is None else platform_name
    work_dir = working_dir or Path.home()

    if plat == "win32":
        xml_text = _build_windows_task_xml(command_args, working_dir=work_dir)
        tmp_path: Optional[Path] = None
        try:
            fd, tmp_name = tempfile.mkstemp(prefix="dotacore_task_", suffix=".xml")
            tmp_path = Path(tmp_name)
            with os.fdopen(fd, "w", encoding="utf-16") as fh:
                fh.write(xml_text)
            proc = subprocess.run(
                ["schtasks", "/Create", "/TN", DAEMON_WINDOWS_TASK_NAME, "/XML", str(tmp_path), "/F"],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            if proc.returncode != 0:
                err = (proc.stderr or proc.stdout or "").strip()
                return DaemonOperationResult(
                    ok=False,
                    message=f"Failed to register Windows Task Scheduler entry '{DAEMON_WINDOWS_TASK_NAME}': {err or f'exit {proc.returncode}'}",
                )
            return DaemonOperationResult(
                ok=True,
                message=f"Installed Windows login autostart task '{DAEMON_WINDOWS_TASK_NAME}'.",
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return DaemonOperationResult(
                ok=False,
                message=f"Failed to invoke schtasks: {exc}",
            )
        finally:
            if tmp_path is not None:
                remove_file_quietly(tmp_path)

    if plat == "darwin":
        plist_path = _launchd_plist_path()
        plist_path.parent.mkdir(parents=True, exist_ok=True)
        plist_data = {
            "Label": DAEMON_LAUNCHD_LABEL,
            "ProgramArguments": list(command_args),
            "WorkingDirectory": str(work_dir),
            "RunAtLoad": True,
            "KeepAlive": {"SuccessfulExit": False},
        }
        try:
            plist_path.write_bytes(plistlib.dumps(plist_data))
        except OSError as exc:
            return DaemonOperationResult(ok=False, message=f"Failed writing LaunchAgent: {exc}")
        try:
            subprocess.run(
                ["launchctl", "unload", str(plist_path)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=False,
            )
            subprocess.run(
                ["launchctl", "load", str(plist_path)],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            pass
        return DaemonOperationResult(
            ok=True,
            message=f"Installed macOS LaunchAgent at {plist_path}.",
        )

    # Linux: systemd --user unit
    unit_path = _systemd_unit_path()
    unit_path.parent.mkdir(parents=True, exist_ok=True)
    exec_start = " ".join(subprocess.list2cmdline([a]) if " " in a else a for a in command_args)
    unit_text = (
        "[Unit]\n"
        "Description=DotaCore Background Daemon\n"
        "After=network-online.target\n\n"
        "[Service]\n"
        "Type=simple\n"
        f"ExecStart={exec_start}\n"
        f"WorkingDirectory={work_dir}\n"
        "Restart=on-failure\n"
        "RestartSec=5\n\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    )
    try:
        _atomic_write_text(unit_path, unit_text)
    except OSError as exc:
        return DaemonOperationResult(ok=False, message=f"Failed writing systemd unit: {exc}")

    try:
        subprocess.run(
            ["systemctl", "--user", "daemon-reload"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        )
        proc = subprocess.run(
            ["systemctl", "--user", "enable", DAEMON_SYSTEMD_UNIT_NAME],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if proc.returncode == 0:
            return DaemonOperationResult(
                ok=True,
                message=(
                    f"Installed and enabled systemd user unit at {unit_path}. "
                    f"Start now with: dotacore daemon start (or systemctl --user start {DAEMON_SYSTEMD_UNIT_NAME})"
                ),
            )
    except (OSError, subprocess.SubprocessError):
        pass

    return DaemonOperationResult(
        ok=True,
        message=(
            f"Wrote systemd user unit to {unit_path}, but could not enable it via systemctl --user."
        ),
    )


def uninstall_autostart(*, platform_name: Optional[str] = None) -> DaemonOperationResult:
    """Remove the OS login autostart registration for the daemon."""
    plat = sys.platform if platform_name is None else platform_name

    if plat == "win32":
        try:
            proc = subprocess.run(
                ["schtasks", "/Delete", "/TN", DAEMON_WINDOWS_TASK_NAME, "/F"],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            if proc.returncode != 0:
                combined = (proc.stderr or proc.stdout or "").strip()
                if "cannot find" in combined.lower() or "does not exist" in combined.lower():
                    return DaemonOperationResult(
                        ok=True,
                        message=f"Windows autostart task '{DAEMON_WINDOWS_TASK_NAME}' was not installed.",
                    )
                return DaemonOperationResult(
                    ok=False,
                    message=f"Failed to remove Windows Task Scheduler entry '{DAEMON_WINDOWS_TASK_NAME}': {combined or f'exit {proc.returncode}'}",
                )
            return DaemonOperationResult(
                ok=True,
                message=f"Removed Windows login autostart task '{DAEMON_WINDOWS_TASK_NAME}'.",
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return DaemonOperationResult(ok=False, message=f"Failed to invoke schtasks: {exc}")

    if plat == "darwin":
        plist_path = _launchd_plist_path()
        if not plist_path.is_file():
            return DaemonOperationResult(
                ok=True,
                message=f"macOS LaunchAgent was not installed ({plist_path}).",
            )
        try:
            subprocess.run(
                ["launchctl", "unload", str(plist_path)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            pass
        remove_file_quietly(plist_path)
        return DaemonOperationResult(ok=True, message=f"Removed macOS LaunchAgent ({plist_path}).")

    # Linux: systemd --user
    unit_path = _systemd_unit_path()
    try:
        subprocess.run(
            ["systemctl", "--user", "disable", "--now", DAEMON_SYSTEMD_UNIT_NAME],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        pass
    existed = unit_path.is_file()
    remove_file_quietly(unit_path)
    try:
        subprocess.run(
            ["systemctl", "--user", "daemon-reload"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        pass
    if existed:
        return DaemonOperationResult(ok=True, message=f"Removed systemd user unit ({unit_path}).")
    return DaemonOperationResult(ok=True, message=f"systemd user unit was not installed ({unit_path}).")


class DaemonManager:
    """High-level controller for starting, stopping, inspecting, and installing the daemon."""

    def __init__(
        self,
        *,
        base_dir: Optional[Path] = None,
        platform_name: Optional[str] = None,
        pid_alive_fn: Callable[[int], bool] = is_pid_running,
        spawn_fn: Optional[Callable[..., Any]] = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        clock_fn: Callable[[], float] = time.monotonic,
    ):
        self.paths = DaemonPaths.resolve(base_dir)
        self.platform_name = sys.platform if platform_name is None else platform_name
        self._pid_alive_fn = pid_alive_fn
        self._spawn_fn = spawn_fn or subprocess.Popen
        self._sleep_fn = sleep_fn
        self._clock_fn = clock_fn

    def _single_status(self, target_paths: DaemonPaths, *, owner: str) -> DaemonStatus:
        pid = read_pid_file(target_paths.pid_file)
        saved = read_status_file(target_paths.status_file)
        alive = pid is not None and self._pid_alive_fn(pid)
        if alive:
            raw_state = str(saved.get("state") or "running")
            state = "stopping" if raw_state == "stopping" else "running"
            running = True
        elif pid is not None:
            state = "stale_pid"
            running = False
        else:
            state = "stopped"
            running = False

        raw_tasks = saved.get("tasks")
        tasks_tuple = (
            tuple(str(t) for t in raw_tasks)
            if isinstance(raw_tasks, list)
            else ()
        )
        return DaemonStatus(
            running=running,
            state=state,
            owner=owner,
            pid=pid,
            tasks=tasks_tuple,
            started_at=saved.get("started_at"),
            uptime_seconds=saved.get("uptime_seconds") if running else None,
            updated_at=saved.get("updated_at"),
            last_event=saved.get("last_event"),
            last_error=saved.get("last_error"),
            pid_file=target_paths.pid_file,
            status_file=target_paths.status_file,
            log_file=target_paths.log_file,
            config_source=saved.get("config_source"),
            config_snapshot=saved.get("config_snapshot") if isinstance(saved.get("config_snapshot"), dict) else None,
        )

    def _list_ephemeral_statuses(self) -> tuple[DaemonStatus, ...]:
        results: list[DaemonStatus] = []
        for task_key in DAEMON_LOCKABLE_TASKS:
            eph_paths = self.paths.ephemeral_paths(task_key)
            if not eph_paths.pid_file.is_file():
                continue
            st = self._single_status(eph_paths, owner="ephemeral")
            if st.running:
                results.append(st)
            else:
                remove_file_quietly(eph_paths.pid_file)
                remove_file_quietly(eph_paths.stop_file)
                check_task_lock(self.paths, task_key, pid_alive_fn=self._pid_alive_fn)
        return tuple(results)

    def status(
        self,
        *,
        check_autostart: bool = True,
        current_config_snapshot: Optional[dict[str, Any]] = None,
    ) -> DaemonStatus:
        base = self._single_status(self.paths, owner="primary")
        autostart_installed, autostart_location = (
            check_autostart_status(platform_name=self.platform_name)
            if check_autostart
            else (False, None)
        )

        config_stale = False
        config_warning: Optional[str] = None
        if (
            base.running
            and base.config_source == "config"
            and base.config_snapshot is not None
            and current_config_snapshot is not None
        ):
            config_warning = format_config_drift_warning(
                base.config_snapshot,
                current_config_snapshot,
            )
            config_stale = config_warning is not None

        ephemeral = self._list_ephemeral_statuses()

        return DaemonStatus(
            running=base.running,
            state=base.state,
            owner="primary",
            pid=base.pid,
            tasks=base.tasks,
            started_at=base.started_at,
            uptime_seconds=base.uptime_seconds,
            updated_at=base.updated_at,
            last_event=base.last_event,
            last_error=base.last_error,
            pid_file=base.pid_file,
            status_file=base.status_file,
            log_file=base.log_file,
            autostart_installed=autostart_installed,
            autostart_location=autostart_location,
            config_source=base.config_source,
            config_snapshot=base.config_snapshot,
            config_stale=config_stale,
            config_warning=config_warning,
            ephemeral=ephemeral,
        )

    def _spawn_detached(self, cmd: Sequence[str], log_file: Path, *, label: str, startup_wait_seconds: float, pid_file: Path, tasks: Sequence[str]) -> DaemonOperationResult:
        popen_kwargs: dict[str, Any] = {
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "close_fds": True,
            "cwd": str(self.paths.base_dir),
        }
        if self.platform_name == "win32":
            detached = getattr(subprocess, "DETACHED_PROCESS", 0)
            new_group = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            popen_kwargs["creationflags"] = detached | new_group | no_window
        else:
            popen_kwargs["start_new_session"] = True

        try:
            proc = self._spawn_fn(list(cmd), **popen_kwargs)
        except OSError as exc:
            return DaemonOperationResult(
                ok=False,
                message=f"Failed to start {label}: {exc}",
            )

        deadline = self._clock_fn() + max(0.0, float(startup_wait_seconds))
        while self._clock_fn() < deadline:
            poll_fn = getattr(proc, "poll", None)
            if callable(poll_fn) and poll_fn() is not None:
                tail = read_log_tail(log_file, lines=5)
                hint = f" Last log: {' | '.join(tail)}" if tail else f" Check log: {log_file}"
                return DaemonOperationResult(
                    ok=False,
                    message=f"{label} exited immediately (code={poll_fn()}).{hint}",
                )
            pid = read_pid_file(pid_file)
            if pid is not None and self._pid_alive_fn(pid):
                return DaemonOperationResult(
                    ok=True,
                    message=f"{label} started (pid={pid}, tasks={', '.join(tasks)}). Log: {log_file}",
                    pid=pid,
                    status=self.status(check_autostart=False),
                )
            self._sleep_fn(0.1)

        proc_pid = getattr(proc, "pid", None)
        return DaemonOperationResult(
            ok=True,
            message=(
                f"{label} launched (pid={proc_pid}, tasks={', '.join(tasks)}). "
                f"Check status with `dotacore daemon status` (log: {log_file})."
            ),
            pid=proc_pid,
            status=self.status(check_autostart=False),
        )

    def start(
        self,
        *,
        tasks: Sequence[str],
        config_path: Optional[Path] = None,
        vault_path: Optional[Path] = None,
        dota_path: Optional[Path] = None,
        dota_log_path: Optional[Path] = None,
        restore_focus: Optional[bool] = None,
        from_config: bool = False,
        startup_wait_seconds: float = 1.5,
    ) -> DaemonOperationResult:
        current = self.status(check_autostart=False)
        if current.running and current.pid is not None:
            return DaemonOperationResult(
                ok=False,
                message=f"Daemon is already running (pid={current.pid}, tasks={', '.join(current.tasks) or 'none'}).",
                pid=current.pid,
                status=current,
            )

        conflicts = find_lock_conflicts(self.paths, tasks, pid_alive_fn=self._pid_alive_fn)
        if conflicts:
            return DaemonOperationResult(ok=False, message=format_lock_conflict(conflicts[0]))

        # Clean up any stale PID / leftover stop marker before launching.
        remove_file_quietly(self.paths.pid_file)
        remove_file_quietly(self.paths.stop_file)
        self.paths.log_dir.mkdir(parents=True, exist_ok=True)

        # When started from config.yaml without CLI task overrides, let worker read config dynamically.
        cmd = build_daemon_worker_command(
            platform_name=self.platform_name,
            tasks=None if from_config else tasks,
            config_path=config_path,
            vault_path=vault_path,
            dota_path=dota_path,
            dota_log_path=dota_log_path,
            restore_focus=restore_focus,
        )
        return self._spawn_detached(
            cmd,
            self.paths.log_file,
            label="Daemon",
            startup_wait_seconds=startup_wait_seconds,
            pid_file=self.paths.pid_file,
            tasks=tasks,
        )

    def start_ephemeral(
        self,
        *,
        task_key: str,
        forwarded_argv: Sequence[str],
        startup_wait_seconds: float = 1.5,
    ) -> DaemonOperationResult:
        if task_key not in DAEMON_LOCKABLE_TASKS:
            allowed = ", ".join(DAEMON_LOCKABLE_TASKS)
            return DaemonOperationResult(
                ok=False,
                message=f"Unknown task '{task_key}'. Expected one of: {allowed}",
            )

        conflicts = find_lock_conflicts(self.paths, (task_key,), pid_alive_fn=self._pid_alive_fn)
        if conflicts:
            return DaemonOperationResult(ok=False, message=format_lock_conflict(conflicts[0]))

        eph_paths = self.paths.ephemeral_paths(task_key)
        remove_file_quietly(eph_paths.pid_file)
        remove_file_quietly(eph_paths.stop_file)
        eph_paths.pid_file.parent.mkdir(parents=True, exist_ok=True)
        eph_paths.log_dir.mkdir(parents=True, exist_ok=True)

        cmd = build_ephemeral_worker_command(
            task_key=task_key,
            forwarded_argv=forwarded_argv,
            platform_name=self.platform_name,
        )
        return self._spawn_detached(
            cmd,
            eph_paths.log_file,
            label=f"Ephemeral daemon ({task_key})",
            startup_wait_seconds=startup_wait_seconds,
            pid_file=eph_paths.pid_file,
            tasks=(task_key,),
        )

    def _stop_target(
        self,
        target_paths: DaemonPaths,
        *,
        label: str,
        timeout_seconds: float,
        reason: str,
    ) -> DaemonOperationResult:
        current = self._single_status(target_paths, owner="ephemeral" if label != "Daemon" else "primary")
        if not current.running or current.pid is None:
            remove_file_quietly(target_paths.pid_file)
            remove_file_quietly(target_paths.stop_file)
            return DaemonOperationResult(
                ok=True,
                message=f"{label} is not running.",
                status=current,
            )

        pid = current.pid
        try:
            _atomic_write_text(target_paths.stop_file, f"{reason}\n")
        except OSError as exc:
            return DaemonOperationResult(
                ok=False,
                message=f"Failed requesting {label.lower()} stop: {exc}",
                pid=pid,
            )

        if self.platform_name != "win32" and hasattr(signal, "SIGTERM"):
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass

        deadline = self._clock_fn() + max(0.2, float(timeout_seconds))
        while self._clock_fn() < deadline:
            if not self._pid_alive_fn(pid):
                remove_file_quietly(target_paths.pid_file)
                remove_file_quietly(target_paths.stop_file)
                return DaemonOperationResult(
                    ok=True,
                    message=f"{label} stopped cleanly (pid={pid}).",
                    pid=pid,
                )
            self._sleep_fn(0.1)

        return DaemonOperationResult(
            ok=False,
            message=f"{label} (pid={pid}) did not stop within {timeout_seconds:g}s. Check {target_paths.log_file}.",
            pid=pid,
        )

    def stop(
        self,
        *,
        task: Optional[str] = None,
        stop_all: bool = False,
        timeout_seconds: float = DAEMON_STOP_TIMEOUT_SECONDS,
        reason: str = "daemon_stop",
    ) -> DaemonOperationResult:
        if task is not None:
            if task not in DAEMON_LOCKABLE_TASKS:
                allowed = ", ".join(DAEMON_LOCKABLE_TASKS)
                return DaemonOperationResult(
                    ok=False,
                    message=f"Unknown daemon task '{task}'. Expected one of: {allowed}",
                )
            return self._stop_target(
                self.paths.ephemeral_paths(task),
                label=f"Ephemeral daemon ({task})",
                timeout_seconds=timeout_seconds,
                reason=reason,
            )

        if not stop_all:
            res = self._stop_target(
                self.paths,
                label="Daemon",
                timeout_seconds=timeout_seconds,
                reason=reason,
            )
            return DaemonOperationResult(
                ok=res.ok,
                message=res.message,
                pid=res.pid,
                status=self.status(check_autostart=False),
            )

        messages: list[str] = []
        all_ok = True
        primary_res = self._stop_target(
            self.paths,
            label="Daemon",
            timeout_seconds=timeout_seconds,
            reason=reason,
        )
        messages.append(primary_res.message)
        all_ok = all_ok and primary_res.ok

        for eph in self._list_ephemeral_statuses():
            task_key = eph.tasks[0] if eph.tasks else None
            if not task_key:
                continue
            eph_res = self._stop_target(
                self.paths.ephemeral_paths(task_key),
                label=f"Ephemeral daemon ({task_key})",
                timeout_seconds=timeout_seconds,
                reason=reason,
            )
            messages.append(eph_res.message)
            all_ok = all_ok and eph_res.ok

        return DaemonOperationResult(
            ok=all_ok,
            message=" | ".join(messages),
            status=self.status(check_autostart=False),
        )

    def read_logs(self, *, lines: int = 50, task: Optional[str] = None) -> list[str]:
        target_log = (
            self.paths.ephemeral_paths(task).log_file
            if task is not None
            else self.paths.log_file
        )
        return read_log_tail(target_log, lines=lines)

    def install_autostart(
        self,
        *,
        config_path: Optional[Path] = None,
        vault_path: Optional[Path] = None,
    ) -> DaemonOperationResult:
        # Autostart ALWAYS reads tasks and settings dynamically from config.yaml.
        cmd = build_daemon_worker_command(
            platform_name=self.platform_name,
            config_path=config_path,
            vault_path=vault_path,
        )
        return install_autostart(
            cmd,
            working_dir=self.paths.base_dir,
            platform_name=self.platform_name,
        )

    def uninstall_autostart(self) -> DaemonOperationResult:
        return uninstall_autostart(platform_name=self.platform_name)
