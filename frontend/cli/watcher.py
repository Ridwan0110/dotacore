"""CLI runner for DotaCore's explicit --watch background task loop."""

from __future__ import annotations

from pathlib import Path
import threading
from typing import Optional

from backend.exceptions import ConsoleLogNotFoundError
from backend.interfaces import BaseUI
from backend.log_watcher import DotaMatchEvent, DotaMatchEventType
from backend.service import DotaCoreService
from backend.watch_engine import WatchTask
from backend.watch_tasks import MatchAutoAcceptTask
from backend.window_control import check_auto_accept_support


class MatchWatchRunner:
    """Wires enabled CLI watch tasks into DotaCore's shared WatchEngine."""

    def __init__(
        self,
        ui: BaseUI,
        service: Optional[DotaCoreService] = None,
        *,
        api_key: Optional[str] = None,
        auto_accept_match: bool = False,
        restore_focus_on_match_accept: bool = False,
        dry_run_auto_accept: bool = False,
        dota_log_path: Optional[Path] = None,
    ):
        self.ui = ui
        self.service = service or DotaCoreService(api_key=api_key)
        self.auto_accept_match = auto_accept_match
        self.restore_focus_on_match_accept = restore_focus_on_match_accept
        self.dry_run_auto_accept = dry_run_auto_accept
        self.dota_log_path = Path(dota_log_path).expanduser() if dota_log_path else None

    def _format_event(self, event: DotaMatchEvent) -> Optional[str]:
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

    def _on_task_error(self, task: WatchTask, exc: Exception) -> None:
        self.ui.print_error(f"Watch task '{task.name}' error: {exc}")

    def build_tasks(self) -> list[WatchTask]:
        """Construct enabled WatchTask instances based on CLI flags."""
        tasks: list[WatchTask] = []
        if self.auto_accept_match:
            log_path = (
                self.dota_log_path
                if self.dota_log_path is not None
                else self.service.get_console_log_path()
            )
            task = MatchAutoAcceptTask(
                log_path=log_path,
                accept_action=self.service.accept_found_match,
                restore_action=self.service.restore_previous_window_focus,
                restore_focus_on_match_accept=self.restore_focus_on_match_accept,
                dry_run=self.dry_run_auto_accept,
                on_event=lambda ev: (
                    self.ui.print_info(msg) if (msg := self._format_event(ev)) else None
                ),
                on_info=self.ui.print_info,
                on_success=self.ui.print_success,
                on_warning=self.ui.print_warning,
            )
            tasks.append(task)
        return tasks

    def run(self, stop_event: Optional[threading.Event] = None) -> int:
        """Start WatchEngine with all enabled tasks; return exit code."""
        if self.auto_accept_match and not self.dry_run_auto_accept:
            supported, reason = check_auto_accept_support()
            if not supported:
                self.ui.print_error(reason or "Auto-accept is not supported on this platform.")
                return 1
            if reason:
                self.ui.print_warning(reason)

        try:
            tasks = self.build_tasks()
        except ConsoleLogNotFoundError as exc:
            self.ui.print_error(str(exc))
            return 1

        if not tasks:
            self.ui.print_warning(
                "Watch mode started with no tasks enabled. "
                "Pass a watch-capable flag (e.g., --auto-accept-match)."
            )
            return 1

        mode_suffix = " (dry-run)" if self.dry_run_auto_accept else ""
        self.ui.print_section("Watch Mode")
        for task in tasks:
            self.ui.print_info(f"Enabled task: {task.name}{mode_suffix}")
        if self.auto_accept_match:
            target_log = self.dota_log_path or self.service.get_console_log_path()
            self.ui.print_info(f"Monitoring log: {target_log}")
            if self.restore_focus_on_match_accept:
                self.ui.print_info("Will restore focus to the previous window after match accept.")
        self.ui.print_info("Running watch loop. Press Ctrl+C to stop.")

        engine = self.service.create_watch_engine(tasks=tasks, on_error=self._on_task_error)
        try:
            engine.run(stop_event=stop_event)
        except ConsoleLogNotFoundError as exc:
            self.ui.print_error(str(exc))
            return 1
        except KeyboardInterrupt:
            pass

        self.ui.print_info("Watch mode stopped.")
        return 0
