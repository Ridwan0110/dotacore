"""CLI handlers and background worker entrypoints for `dotacore daemon`."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import re
import signal
import socket
import sys
import threading
import time
from typing import Any, Callable, Optional, Sequence

from dotacore.backend.config import (
    DAEMON_LOCKABLE_TASKS,
    DAEMON_VALID_TASKS,
    FAILOVER_MAX_INTERVAL_SECONDS,
    FAILOVER_MAX_TIMEOUT_SECONDS,
    FAILOVER_MIN_INTERVAL_SECONDS,
    FAILOVER_MIN_TIMEOUT_SECONDS,
    FAILOVER_PROGRESS_NOTIFY_DELAY_SECONDS,
)
from dotacore.backend.credentials import CredentialManager
from dotacore.backend.daemon import (
    DaemonControlTask,
    DaemonPaths,
    acquire_task_locks,
    create_daemon_logger,
    format_lock_conflict,
    parse_daemon_tasks,
    release_task_locks,
    remove_file_quietly,
    write_pid_file,
    write_status_file,
)
from dotacore.backend.exceptions import ConsoleLogNotFoundError, FailoverAuthError
from dotacore.backend.log_watcher import DotaMatchEvent, DotaMatchEventType
from dotacore.backend.service import DotaCoreService
from dotacore.backend.settings import AppConfigManager, ConfigError
from dotacore.backend.watch_engine import WatchTask
from dotacore.backend.watch_tasks import (
    FailoverHeartbeatTask,
    FailoverStandbyTask,
    MatchArchiveTask,
    MatchAutoAcceptTask,
)
from dotacore.backend.window_control import check_auto_accept_support
from .failover import FailoverCLI
from .ui import TerminalUI

_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*m")


class _DaemonLogUI:
    """Minimal UI sink routing status callbacks into the rotating daemon log."""

    def __init__(self, logger: logging.Logger, control_task: DaemonControlTask):
        self.logger = logger
        self.control_task = control_task

    def print_section(self, title: str) -> None:
        self.logger.info("=== %s ===", title)

    def print_info(self, message: str) -> None:
        self.logger.info("%s", message)
        self.control_task.record_event(message)

    def print_success(self, message: str) -> None:
        self.logger.info("[OK] %s", message)
        self.control_task.record_event(message)

    def print_warning(self, message: str) -> None:
        self.logger.warning("%s", message)
        self.control_task.record_error(message)

    def print_error(self, message: str) -> None:
        self.logger.error("%s", message)
        self.control_task.record_error(message)


class _LoggerStream:
    """Line-buffered writable stream forwarding stdout/stderr into a rotating logger."""

    def __init__(self, logger: logging.Logger, level: int = logging.INFO):
        self._logger = logger
        self._level = level
        self._buffer = ""

    def write(self, data: str) -> int:
        if not data:
            return 0
        self._buffer += str(data)
        while "\n" in self._buffer:
            line, self._buffer = self._buffer.split("\n", 1)
            cleaned = _ANSI_ESCAPE_RE.sub("", line).rstrip("\r")
            if cleaned.strip():
                self._logger.log(self._level, "%s", cleaned)
        return len(data)

    def flush(self) -> None:
        cleaned = _ANSI_ESCAPE_RE.sub("", self._buffer).rstrip("\r\n")
        self._buffer = ""
        if cleaned.strip():
            self._logger.log(self._level, "%s", cleaned)

    def isatty(self) -> bool:
        return False


def _format_uptime(seconds: Optional[float]) -> str:
    if seconds is None:
        return "-"
    total = int(max(0, seconds))
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    mins, secs = divmod(rem, 60)
    if days > 0:
        return f"{days}d {hours}h {mins}m"
    if hours > 0:
        return f"{hours}h {mins}m {secs}s"
    if mins > 0:
        return f"{mins}m {secs}s"
    return f"{secs}s"


def _format_match_event(event: DotaMatchEvent) -> Optional[str]:
    ts = f"[{event.timestamp}] " if event.timestamp else ""
    if event.type is DotaMatchEventType.QUEUE_STARTED:
        return f"{ts}Queue started."
    if event.type is DotaMatchEventType.MATCH_FOUND:
        return f"{ts}Lobby subscribed: {event.lobby_id or 'unknown'}"
    if event.type is DotaMatchEventType.LOBBY_LAUNCHED:
        return f"{ts}Custom lobby launched: {event.lobby_id or 'unknown'}"
    if event.type is DotaMatchEventType.READY_UP_PROGRESS:
        return f"{ts}Ready-up status update."
    if event.type is DotaMatchEventType.READY_UP_SENT:
        return f"{ts}Ready-up response sent (accept/decline)."
    if event.type is DotaMatchEventType.LOBBY_LEFT:
        return f"{ts}Lobby closed: {event.lobby_id or 'unknown'}"
    return None


def strip_daemon_flag(tokens: Sequence[str]) -> list[str]:
    """Remove `--daemon` / `-d` flags from forwarded argv before `--`."""
    out: list[str] = []
    seen_sep = False
    for token in tokens:
        if token == "--" and not seen_sep:
            seen_sep = True
            out.append(token)
            continue
        if not seen_sep and token in ("--daemon", "-d"):
            continue
        out.append(token)
    return out


class DaemonCLI:
    """Executes `daemon start|stop|restart|status|logs|install|uninstall` commands."""

    def __init__(
        self,
        ui: TerminalUI,
        service: Optional[DotaCoreService] = None,
        *,
        config_path: Optional[Path] = None,
        vault_path: Optional[Path] = None,
        dota_path: Optional[Path] = None,
    ):
        self.ui = ui
        self.config_path = Path(config_path).expanduser() if config_path is not None else None
        self.vault_path = Path(vault_path).expanduser() if vault_path is not None else None
        self.dota_path = Path(dota_path).expanduser() if dota_path is not None else None
        if service is not None:
            self.service = service
        else:
            cfg = AppConfigManager(config_path=self.config_path)
            creds = CredentialManager(vault_path=self.vault_path)
            self.service = DotaCoreService(
                config=cfg,
                credentials=creds,
                dota_path=self.dota_path,
            )

    def _read_config_snapshot(self) -> dict[str, Any]:
        configured_tasks = str(self.service.get_config("daemon.tasks") or "")
        tasks = list(parse_daemon_tasks(configured_tasks))
        restore_focus = bool(self.service.get_config("daemon.auto_accept_restore_focus"))
        snapshot: dict[str, Any] = {
            "tasks": tasks,
            "auto_accept_restore_focus": restore_focus,
        }
        if "archive" in tasks:
            snapshot["archive_profile_id"] = str(self.service.get_config("archive.profile_id") or "")
            snapshot["archive_interval_hours"] = float(self.service.get_config("archive.interval_hours"))
            snapshot["archive_scan_limit"] = int(self.service.get_config("archive.scan_limit"))
            snapshot["archive_dir"] = str(self.service.get_config("archive.dir") or "")
            snapshot["archive_no_parse"] = bool(self.service.get_config("archive.no_parse"))
        return snapshot

    def _resolve_tasks(
        self,
        cli_tasks: Optional[Sequence[str] | str],
    ) -> tuple[Optional[tuple[str, ...]], str]:
        try:
            if cli_tasks is not None:
                parsed = parse_daemon_tasks(cli_tasks)
                source = "cli"
            else:
                configured = str(self.service.get_config("daemon.tasks") or "")
                parsed = parse_daemon_tasks(configured)
                source = "config"
        except (ValueError, ConfigError) as exc:
            self.ui.print_error(str(exc))
            return None, "config"

        if not parsed:
            allowed = ", ".join(DAEMON_VALID_TASKS)
            self.ui.print_error(
                "No daemon tasks configured. Pass --tasks <list> or persist them with:\n"
                f"  dotacore config set daemon.tasks auto-accept,failover-send\n"
                f"Available tasks: {allowed}"
            )
            return None, source
        return parsed, source

    def _resolve_restore_focus(self, cli_override: Optional[bool]) -> bool:
        if cli_override is not None:
            return bool(cli_override)
        try:
            return bool(self.service.get_config("daemon.auto_accept_restore_focus"))
        except (ValueError, ConfigError):
            return False

    def start_command(
        self,
        *,
        tasks: Optional[str] = None,
        restore_focus: Optional[bool] = None,
        dota_log_path: Optional[Path] = None,
    ) -> int:
        resolved_tasks, source = self._resolve_tasks(tasks)
        if not resolved_tasks:
            return 2

        from_config = (
            source == "config"
            and restore_focus is None
            and dota_log_path is None
            and self.dota_path is None
        )
        resolved_restore = (
            restore_focus
            if restore_focus is not None
            else self._resolve_restore_focus(None)
        )
        result = self.service.start_daemon(
            tasks=resolved_tasks,
            config_path=self.config_path,
            vault_path=self.vault_path,
            dota_path=self.dota_path,
            dota_log_path=dota_log_path,
            restore_focus=restore_focus if restore_focus is not None else (
                resolved_restore if ("auto-accept" in resolved_tasks and not from_config) else None
            ),
            from_config=from_config,
        )
        if result.ok:
            self.ui.print_success(result.message)
            return 0
        self.ui.print_error(result.message)
        return 1

    def stop_command(self, *, task: Optional[str] = None, stop_all: bool = False) -> int:
        result = self.service.stop_daemon(task=task, stop_all=stop_all)
        if result.ok:
            self.ui.print_success(result.message)
            return 0
        self.ui.print_error(result.message)
        return 1

    def restart_command(
        self,
        *,
        tasks: Optional[str] = None,
        restore_focus: Optional[bool] = None,
        dota_log_path: Optional[Path] = None,
    ) -> int:
        resolved_tasks, _source = self._resolve_tasks(tasks)
        if not resolved_tasks:
            return 2

        stop_res = self.service.stop_daemon(reason="daemon_restart")
        if not stop_res.ok:
            self.ui.print_error(stop_res.message)
            return 1
        self.ui.print_info(stop_res.message)
        return self.start_command(
            tasks=tasks,
            restore_focus=restore_focus,
            dota_log_path=dota_log_path,
        )

    def status_command(self, *, as_json: bool = False) -> int:
        try:
            current_snapshot = self._read_config_snapshot()
        except (ValueError, ConfigError):
            current_snapshot = None

        status = self.service.get_daemon_status(current_config_snapshot=current_snapshot)
        if as_json:
            sys.stdout.write(json.dumps(status.to_dict(), indent=2) + "\n")
            return 0

        self.ui.print_section("DotaCore Daemon")
        self.ui.print_info(f"State:       {status.state}")
        if status.pid is not None:
            self.ui.print_info(f"PID:         {status.pid}")
        if status.tasks:
            self.ui.print_info(f"Tasks:       {', '.join(status.tasks)}")
        if status.running and status.uptime_seconds is not None:
            self.ui.print_info(f"Uptime:      {_format_uptime(status.uptime_seconds)}")
        if status.last_event:
            self.ui.print_info(f"Last event:  {status.last_event}")
        if status.last_error:
            self.ui.print_warning(f"Last error:  {status.last_error}")
        if status.config_stale and status.config_warning:
            self.ui.print_warning(status.config_warning)
        autostart_label = "installed" if status.autostart_installed else "not installed"
        loc = f" ({status.autostart_location})" if status.autostart_location else ""
        self.ui.print_info(f"Autostart:   {autostart_label}{loc}")
        if status.log_file:
            self.ui.print_info(f"Log file:    {status.log_file}")

        if status.ephemeral:
            self.ui.print_section("Ephemeral Daemons")
            for eph in status.ephemeral:
                task_label = ", ".join(eph.tasks) or "unknown"
                uptime = _format_uptime(eph.uptime_seconds)
                self.ui.print_info(
                    f"[{task_label}] pid={eph.pid} | uptime={uptime} | log={eph.log_file}"
                )
        return 0

    def logs_command(
        self,
        *,
        lines: int = 50,
        follow: bool = False,
        task: Optional[str] = None,
    ) -> int:
        if lines < 1:
            self.ui.print_error("--lines must be at least 1.")
            return 2

        if task is not None and task not in DAEMON_LOCKABLE_TASKS:
            allowed = ", ".join(DAEMON_LOCKABLE_TASKS)
            self.ui.print_error(f"Unknown task '{task}'. Expected one of: {allowed}")
            return 2

        paths = DaemonPaths.resolve()
        target_log = (
            paths.ephemeral_paths(task).log_file
            if task is not None
            else paths.log_file
        )
        if not target_log.is_file():
            self.ui.print_info(f"No daemon log file yet ({target_log}).")
            return 0

        tail = self.service.read_daemon_logs(lines=lines, task=task)
        for line in tail:
            sys.stdout.write(line + "\n")
        sys.stdout.flush()

        if not follow:
            return 0

        try:
            with target_log.open("r", encoding="utf-8", errors="replace") as fh:
                fh.seek(0, 2)
                while True:
                    chunk = fh.readline()
                    if chunk:
                        sys.stdout.write(chunk)
                        sys.stdout.flush()
                    else:
                        time.sleep(0.25)
        except KeyboardInterrupt:
            return 0

    def install_command(self) -> int:
        result = self.service.install_daemon_autostart(
            config_path=self.config_path,
            vault_path=self.vault_path,
        )
        if result.ok:
            self.ui.print_success(result.message)
            try:
                snapshot = self._read_config_snapshot()
                if not snapshot["tasks"]:
                    self.ui.print_warning(
                        "daemon.tasks is currently empty. Set it with "
                        "`dotacore config set daemon.tasks auto-accept,failover-send` "
                        "so the daemon has tasks to run at login."
                    )
            except (ValueError, ConfigError) as exc:
                self.ui.print_warning(f"Could not read daemon.tasks from config: {exc}")
            return 0
        self.ui.print_error(result.message)
        return 1

    def uninstall_command(self) -> int:
        result = self.service.uninstall_daemon_autostart()
        if result.ok:
            self.ui.print_success(result.message)
            return 0
        self.ui.print_error(result.message)
        return 1

    def run_worker_command(
        self,
        *,
        tasks: Optional[str] = None,
        restore_focus: Optional[bool] = None,
        dota_log_path: Optional[Path] = None,
        stop_event: Optional[threading.Event] = None,
    ) -> int:
        """Internal foreground worker loop hosted inside the detached primary daemon process."""
        paths = DaemonPaths.resolve()
        logger = create_daemon_logger(paths.log_file)

        config_source = "cli" if tasks is not None else "config"
        config_snapshot: Optional[dict[str, Any]] = None
        try:
            if tasks is not None:
                resolved_tasks = parse_daemon_tasks(tasks)
            else:
                config_snapshot = self._read_config_snapshot()
                resolved_tasks = tuple(config_snapshot["tasks"])
        except (ValueError, ConfigError) as exc:
            logger.error("Invalid daemon tasks: %s", exc)
            return 2

        if not resolved_tasks:
            logger.error("No daemon tasks configured; exiting.")
            return 2

        if restore_focus is not None:
            resolved_restore = bool(restore_focus)
        elif config_snapshot is not None:
            resolved_restore = bool(config_snapshot["auto_accept_restore_focus"])
        else:
            resolved_restore = self._resolve_restore_focus(None)

        acquired, conflict = acquire_task_locks(paths, resolved_tasks, owner="primary")
        if not acquired and conflict is not None:
            logger.error("%s", format_lock_conflict(conflict))
            return 1

        event = stop_event or threading.Event()
        control_task = DaemonControlTask(
            paths=paths,
            stop_event=event,
            tasks=resolved_tasks,
            owner="primary",
            config_source=config_source,
            config_snapshot=config_snapshot,
            current_config_fn=self._read_config_snapshot,
            on_config_drift=lambda msg: logger.warning("%s", msg),
        )
        log_ui = _DaemonLogUI(logger, control_task)
        failover_cli = FailoverCLI(ui=log_ui, service=self.service)  # type: ignore[arg-type]

        worker_tasks: list[WatchTask] = [control_task]
        heartbeat_task: Optional[FailoverHeartbeatTask] = None

        def _on_stop_requested(reason: str) -> None:
            logger.info("Stop requested (reason=%s).", reason)
            if heartbeat_task is not None:
                heartbeat_task.set_stop_reason(reason)

        control_task._on_stop_requested = _on_stop_requested

        try:
            for task_name in resolved_tasks:
                if task_name == "auto-accept":
                    supported, reason = check_auto_accept_support()
                    if not supported:
                        logger.error("Auto-accept unsupported on this platform: %s", reason)
                        return 1
                    if reason:
                        logger.warning("%s", reason)
                    try:
                        resolved_log = (
                            Path(dota_log_path).expanduser()
                            if dota_log_path is not None
                            else self.service.get_console_log_path()
                        )
                    except ConsoleLogNotFoundError as exc:
                        logger.error("Cannot enable auto-accept: %s", exc)
                        return 1
                    auto_task = MatchAutoAcceptTask(
                        log_path=resolved_log,
                        accept_action=self.service.accept_found_match,
                        restore_action=self.service.restore_previous_window_focus,
                        restore_focus_on_match_accept=resolved_restore,
                        dry_run=False,
                        on_event=lambda ev: (
                            log_ui.print_info(msg) if (msg := _format_match_event(ev)) else None
                        ),
                        on_info=log_ui.print_info,
                        on_success=log_ui.print_success,
                        on_warning=log_ui.print_warning,
                    )
                    worker_tasks.append(auto_task)
                    logger.info(
                        "Registered task: auto-accept (log=%s, restore_focus=%s)",
                        resolved_log,
                        resolved_restore,
                    )

                elif task_name == "failover-send":
                    token = failover_cli._resolve_token()
                    target_url = failover_cli._resolve_target_url(None)
                    if not token or not target_url:
                        logger.error("Cannot enable failover-send: missing failover_token or failover.target_url.")
                        return 1
                    try:
                        interval = float(self.service.get_config("failover.interval_seconds"))
                        ready_mode = str(self.service.get_config("failover.ready_mode"))
                        if not (FAILOVER_MIN_INTERVAL_SECONDS <= interval <= FAILOVER_MAX_INTERVAL_SECONDS):
                            raise ValueError(
                                f"failover.interval_seconds must be between {FAILOVER_MIN_INTERVAL_SECONDS:g}s "
                                f"and {FAILOVER_MAX_INTERVAL_SECONDS:g}s."
                            )
                        client = self.service.create_failover_client(target_url, token)
                    except (ValueError, ConfigError, FailoverAuthError) as exc:
                        logger.error("Cannot enable failover-send: %s", exc)
                        return 1
                    sender_id = (socket.gethostname() or "primary").strip()[:64]

                    def _resolve_log() -> Optional[Path]:
                        if dota_log_path is not None:
                            return Path(dota_log_path).expanduser()
                        return self.service.get_console_log_path()

                    heartbeat_task = FailoverHeartbeatTask(
                        client=client,
                        sender_id=sender_id,
                        ready_mode=ready_mode,
                        interval_seconds=interval,
                        is_running_fn=self.service.is_dota_running,
                        log_path_resolver=_resolve_log,
                        on_info=log_ui.print_info,
                        on_success=log_ui.print_success,
                        on_warning=log_ui.print_warning,
                    )
                    worker_tasks.append(heartbeat_task)
                    logger.info(
                        "Registered task: failover-send (target=%s, ready_mode=%s, interval=%gs)",
                        target_url,
                        ready_mode,
                        interval,
                    )

                elif task_name == "failover-server":
                    token = failover_cli._resolve_token()
                    if not token:
                        logger.error("Cannot enable failover-server: missing failover_token.")
                        return 1
                    try:
                        host = str(self.service.get_config("failover.bind_host"))
                        port = int(self.service.get_config("failover.port"))
                        timeout = float(self.service.get_config("failover.timeout_seconds"))
                        launch_mode = str(self.service.get_config("failover.launch_mode"))
                        steam_id_cfg = str(self.service.get_config("failover.steam_id") or "").strip() or None
                        if not (1 <= port <= 65535):
                            raise ValueError(f"Invalid failover.port: {port}")
                        if not (FAILOVER_MIN_TIMEOUT_SECONDS <= timeout <= FAILOVER_MAX_TIMEOUT_SECONDS):
                            raise ValueError(
                                f"failover.timeout_seconds must be between {FAILOVER_MIN_TIMEOUT_SECONDS:g}s "
                                f"and {FAILOVER_MAX_TIMEOUT_SECONDS:g}s."
                            )
                    except (ValueError, ConfigError) as exc:
                        logger.error("Cannot enable failover-server: %s", exc)
                        return 1

                    webhook_url = failover_cli._resolve_discord_webhook(None)
                    bind_label = f"{host}:{port}"
                    state_machine = self.service.create_failover_state_machine(
                        timeout_seconds=timeout,
                        launch_mode=launch_mode,
                        bind_label=bind_label,
                        dry_run=False,
                        launch_fn=failover_cli._build_launch_action(launch_mode, None, steam_id=steam_id_cfg),
                        notify_fn=failover_cli._build_discord_notifier(webhook_url),
                        progress_notify_fn=failover_cli._build_discord_progress_notifier(webhook_url),
                        progress_notify_delay_seconds=FAILOVER_PROGRESS_NOTIFY_DELAY_SECONDS,
                        discord_webhook_configured=bool(webhook_url),
                        on_info=log_ui.print_info,
                        on_warning=log_ui.print_warning,
                        on_recovered=lambda sender: failover_cli._notify_recovery(webhook_url, sender),
                    )
                    server = self.service.create_failover_server(
                        token=token,
                        state_machine=state_machine,
                        host=host,
                        port=port,
                    )
                    worker_tasks.append(FailoverStandbyTask(server=server, state_machine=state_machine))
                    logger.info(
                        "Registered task: failover-server (bind=%s, launch_mode=%s)",
                        bind_label,
                        launch_mode,
                    )

                elif task_name == "archive":
                    try:
                        raw_profile = str(self.service.get_config("archive.profile_id") or "").strip()
                        if not raw_profile:
                            raise ValueError(
                                "archive.profile_id is not set. Run: "
                                "dotacore config set archive.profile_id <ID_OR_URL>"
                            )
                        account_id = int(raw_profile)
                        interval_hours = float(self.service.get_config("archive.interval_hours"))
                        limit = int(self.service.get_config("archive.scan_limit"))
                        raw_dir = str(self.service.get_config("archive.dir") or "").strip()
                        archive_dir = (
                            Path(raw_dir).expanduser()
                            if raw_dir
                            else self.service.default_output_dir
                        )
                        no_parse = bool(self.service.get_config("archive.no_parse"))
                    except (ValueError, ConfigError) as exc:
                        logger.error("Cannot enable archive: %s", exc)
                        return 1

                    archive_task = MatchArchiveTask(
                        service=self.service,
                        profile_id=account_id,
                        archive_dir=archive_dir,
                        interval_hours=interval_hours,
                        limit=limit,
                        auto_decompress=False,
                        keep_archive=False,
                        auto_parse=not no_parse,
                        stop_event=event,
                        on_info=log_ui.print_info,
                        on_success=log_ui.print_success,
                        on_warning=log_ui.print_warning,
                    )
                    worker_tasks.append(archive_task)
                    logger.info(
                        "Registered task: archive (profile=%d, interval=%gh, limit=%d, dir=%s)",
                        account_id,
                        interval_hours,
                        limit,
                        archive_dir,
                    )

            prev_sigterm = None
            if threading.current_thread() is threading.main_thread() and hasattr(signal, "SIGTERM"):
                prev_sigterm = signal.getsignal(signal.SIGTERM)

                def _on_sigterm(_sig, _frame) -> None:
                    if heartbeat_task is not None:
                        heartbeat_task.set_stop_reason("graceful_shutdown")
                    event.set()

                signal.signal(signal.SIGTERM, _on_sigterm)

            def _on_task_error(task: WatchTask, exc: Exception) -> None:
                msg = f"Task '{task.name}' error: {exc}"
                logger.error("%s", msg)
                control_task.record_error(msg)
                if isinstance(exc, FailoverAuthError):
                    if heartbeat_task is not None:
                        heartbeat_task.set_stop_reason("auth_error")
                    event.set()

            logger.info(
                "DotaCore daemon started (pid=%d, tasks=%s, source=%s).",
                control_task.pid,
                ", ".join(resolved_tasks),
                config_source,
            )
            engine = self.service.create_watch_engine(tasks=worker_tasks, on_error=_on_task_error)
            try:
                engine.run(stop_event=event)
            except Exception as exc:
                logger.exception("Fatal daemon error: %s", exc)
                control_task.record_error(str(exc))
                return 1
            finally:
                if prev_sigterm is not None:
                    signal.signal(signal.SIGTERM, prev_sigterm)
                logger.info("DotaCore daemon stopped (pid=%d).", control_task.pid)
            return 0
        finally:
            release_task_locks(paths, resolved_tasks)

    def run_ephemeral_worker_command(
        self,
        *,
        task_key: str,
        forwarded_argv: Sequence[str],
        runner: Callable[[list[str], threading.Event], int],
    ) -> int:
        """Internal foreground host for an isolated ephemeral `-d` daemon command."""
        if task_key not in DAEMON_LOCKABLE_TASKS:
            return 2

        paths = DaemonPaths.resolve()
        eph_paths = paths.ephemeral_paths(task_key)
        logger = create_daemon_logger(eph_paths.log_file, logger_name=f"dotacore.daemon.{task_key}")

        acquired, conflict = acquire_task_locks(paths, (task_key,), owner="ephemeral")
        if not acquired and conflict is not None:
            logger.error("%s", format_lock_conflict(conflict))
            return 1

        my_pid = os.getpid()
        started_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        started_mono = time.monotonic()
        stop_event = threading.Event()
        done_event = threading.Event()

        remove_file_quietly(eph_paths.stop_file)
        write_pid_file(eph_paths.pid_file, my_pid)
        write_status_file(
            eph_paths.status_file,
            {
                "running": True,
                "state": "running",
                "owner": "ephemeral",
                "pid": my_pid,
                "tasks": [task_key],
                "started_at": started_at,
                "uptime_seconds": 0.0,
                "updated_at": started_at,
                "last_event": None,
                "last_error": None,
            },
        )

        def _monitor_stop() -> None:
            next_write = time.monotonic() + 2.0
            while not done_event.is_set():
                if eph_paths.stop_file.is_file():
                    remove_file_quietly(eph_paths.stop_file)
                    logger.info("Stop requested for ephemeral task '%s'.", task_key)
                    stop_event.set()
                    return
                now = time.monotonic()
                if now >= next_write:
                    try:
                        write_status_file(
                            eph_paths.status_file,
                            {
                                "running": True,
                                "state": "running",
                                "owner": "ephemeral",
                                "pid": my_pid,
                                "tasks": [task_key],
                                "started_at": started_at,
                                "uptime_seconds": round(max(0.0, now - started_mono), 1),
                                "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                "last_event": None,
                                "last_error": None,
                            },
                        )
                    except OSError:
                        pass
                    next_write = now + 2.0
                done_event.wait(0.25)

        prev_sigterm = None
        if threading.current_thread() is threading.main_thread() and hasattr(signal, "SIGTERM"):
            prev_sigterm = signal.getsignal(signal.SIGTERM)
            signal.signal(signal.SIGTERM, lambda _s, _f: stop_event.set())

        monitor_thread = threading.Thread(target=_monitor_stop, daemon=True)
        monitor_thread.start()

        old_stdout, old_stderr = sys.stdout, sys.stderr
        stdout_sink = _LoggerStream(logger, logging.INFO)
        stderr_sink = _LoggerStream(logger, logging.WARNING)
        sys.stdout = stdout_sink  # type: ignore[assignment]
        sys.stderr = stderr_sink  # type: ignore[assignment]
        exit_code = 0
        try:
            logger.info("Ephemeral daemon started (task=%s, pid=%d).", task_key, my_pid)
            exit_code = int(runner(list(forwarded_argv), stop_event))
            return exit_code
        except Exception as exc:
            logger.exception("Ephemeral daemon error (task=%s): %s", task_key, exc)
            return 1
        finally:
            done_event.set()
            monitor_thread.join(timeout=1.0)
            stdout_sink.flush()
            stderr_sink.flush()
            sys.stdout = old_stdout
            sys.stderr = old_stderr
            if prev_sigterm is not None:
                signal.signal(signal.SIGTERM, prev_sigterm)
            try:
                write_status_file(
                    eph_paths.status_file,
                    {
                        "running": False,
                        "state": "stopped",
                        "owner": "ephemeral",
                        "pid": my_pid,
                        "tasks": [task_key],
                        "started_at": started_at,
                        "uptime_seconds": round(max(0.0, time.monotonic() - started_mono), 1),
                        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                        "last_event": f"Exited with code {exit_code}",
                        "last_error": None if exit_code == 0 else f"Exit code {exit_code}",
                    },
                )
            except OSError:
                pass
            remove_file_quietly(eph_paths.pid_file)
            remove_file_quietly(eph_paths.stop_file)
            release_task_locks(paths, (task_key,))
            logger.info("Ephemeral daemon stopped (task=%s, pid=%d, code=%d).", task_key, my_pid, exit_code)
