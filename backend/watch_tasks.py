"""Reusable WatchTask implementations for DotaCore's WatchEngine."""

from __future__ import annotations

from pathlib import Path
import time
from typing import Callable, Optional, Set, Tuple

from .config import (
    AUTO_ACCEPT_DELAY_SECONDS,
    AUTO_ACCEPT_MAX_RETRIES,
    AUTO_ACCEPT_RETRY_INTERVAL_SECONDS,
    WATCH_POLL_INTERVAL_SECONDS,
)
from .log_watcher import DotaLogWatcher, DotaMatchEvent, DotaMatchEventType
from .watch_engine import WatchTask
from .window_control import FocusPressResult

EventCallback = Callable[[DotaMatchEvent], None]
MessageCallback = Callable[[str], None]
AcceptAction = Callable[[bool], FocusPressResult]
RestoreAction = Callable[[Optional[int], bool], Tuple[bool, str]]


class MatchAutoAcceptTask(WatchTask):
    """
    Monitors Dota 2's console.log via DotaLogWatcher and automatically focuses
    Dota 2 + presses Enter when a match ready-up popup is active.

    All delays and retries are scheduled via monotonic timestamps inside `tick()`,
    avoiding extra timer threads and keeping cancellation deterministic.
    """

    name = "auto_accept_match"

    def __init__(
        self,
        log_path: Path,
        *,
        accept_action: AcceptAction,
        restore_action: Optional[RestoreAction] = None,
        restore_focus_on_match_accept: bool = False,
        dry_run: bool = False,
        poll_interval: float = WATCH_POLL_INTERVAL_SECONDS,
        accept_delay: float = AUTO_ACCEPT_DELAY_SECONDS,
        retry_interval: float = AUTO_ACCEPT_RETRY_INTERVAL_SECONDS,
        max_retries: int = AUTO_ACCEPT_MAX_RETRIES,
        on_event: Optional[EventCallback] = None,
        on_info: Optional[MessageCallback] = None,
        on_success: Optional[MessageCallback] = None,
        on_warning: Optional[MessageCallback] = None,
        clock: Callable[[], float] = time.monotonic,
        watcher: Optional[DotaLogWatcher] = None,
    ):
        self.log_path = Path(log_path)
        self.interval_seconds = float(poll_interval)
        self.accept_delay = max(0.0, float(accept_delay))
        self.retry_interval = max(0.1, float(retry_interval))
        self.max_retries = max(0, int(max_retries))
        self.restore_focus_on_match_accept = bool(restore_focus_on_match_accept)
        self.dry_run = bool(dry_run)

        self._accept_action = accept_action
        self._restore_action = restore_action
        self._on_event = on_event
        self._on_info = on_info
        self._on_success = on_success
        self._on_warning = on_warning
        self._clock = clock
        self._watcher = watcher or DotaLogWatcher(self.log_path)

        # Matchmaking lifecycle state
        self._expecting_match: bool = False
        self._current_lobby_id: Optional[str] = None
        self._accepted_lobbies: Set[str] = set()
        self._exhausted_lobbies: Set[str] = set()
        self._next_accept_at: Optional[float] = None
        self._attempts_for_lobby: int = 0
        self._previous_window: Optional[int] = None
        self._dota_window: Optional[int] = None
        self._restore_pending: bool = False

    def start(self) -> None:
        self._watcher.open()

    def stop(self) -> None:
        self._clear_pending_lobby()
        self._watcher.close()

    def tick(self) -> None:
        events = self._watcher.poll_once()
        for event in events:
            self._handle_event(event)

        if self._next_accept_at is not None and self._clock() >= self._next_accept_at:
            self._execute_accept_attempt()

    def _emit_info(self, message: str) -> None:
        if self._on_info is not None:
            self._on_info(message)

    def _emit_success(self, message: str) -> None:
        if self._on_success is not None:
            self._on_success(message)

    def _emit_warning(self, message: str) -> None:
        if self._on_warning is not None:
            self._on_warning(message)

    def _clear_pending_lobby(self) -> None:
        self._next_accept_at = None
        self._attempts_for_lobby = 0
        self._previous_window = None
        self._dota_window = None
        self._restore_pending = False

    def _schedule_accept(self, delay: float) -> None:
        lobby_id = self._current_lobby_id or ""
        if lobby_id in self._accepted_lobbies or lobby_id in self._exhausted_lobbies:
            return
        if self._next_accept_at is not None:
            return
        self._next_accept_at = self._clock() + delay

    def _handle_event(self, event: DotaMatchEvent) -> None:
        if self._on_event is not None:
            self._on_event(event)

        if event.type is DotaMatchEventType.QUEUE_STARTED:
            self._expecting_match = True
            return

        if event.type is DotaMatchEventType.MATCH_FOUND:
            lobby_id = event.lobby_id or ""
            self._clear_pending_lobby()
            self._current_lobby_id = lobby_id
            if self._expecting_match:
                self._expecting_match = False
                self._schedule_accept(self.accept_delay)
                self._emit_info(
                    f"Match found (Lobby {lobby_id or 'unknown'}); accepting in {self.accept_delay:.1f}s..."
                )
            else:
                self._emit_info(
                    f"Lobby detected ({lobby_id or 'unknown'}) without a prior queue event; "
                    "waiting for ready-up status before auto-accepting."
                )
            return

        if event.type is DotaMatchEventType.LOBBY_LAUNCHED:
            lobby_id = event.lobby_id or self._current_lobby_id or ""
            if (
                lobby_id not in self._accepted_lobbies
                and lobby_id not in self._exhausted_lobbies
                and self._next_accept_at is None
                and self._attempts_for_lobby == 0
            ):
                self._schedule_accept(self.accept_delay)
                self._emit_info(
                    f"Custom lobby launched (Lobby {lobby_id or 'unknown'}); "
                    f"accepting in {self.accept_delay:.1f}s..."
                )
            return

        if event.type is DotaMatchEventType.READY_UP_PROGRESS:
            lobby_id = event.lobby_id or self._current_lobby_id or ""
            if lobby_id and lobby_id != self._current_lobby_id:
                self._clear_pending_lobby()
                self._current_lobby_id = lobby_id
            if (
                lobby_id not in self._accepted_lobbies
                and lobby_id not in self._exhausted_lobbies
                and self._next_accept_at is None
                and self._attempts_for_lobby == 0
            ):
                self._schedule_accept(self.accept_delay)
                self._emit_info(
                    f"Ready-up status detected (Lobby {lobby_id or 'unknown'}); "
                    f"accepting in {self.accept_delay:.1f}s..."
                )
            return

        if event.type is DotaMatchEventType.READY_UP_SENT:
            lobby_id = event.lobby_id or self._current_lobby_id or ""
            if lobby_id:
                self._accepted_lobbies.add(lobby_id)
            self._next_accept_at = None
            self._attempts_for_lobby = 0
            self._emit_success("Ready-up response sent to Dota 2 (accept/decline).")
            self._maybe_restore_focus()
            return

        if event.type is DotaMatchEventType.LOBBY_LEFT:
            lobby_id = event.lobby_id or ""
            if self._current_lobby_id == lobby_id or not self._current_lobby_id:
                if self._next_accept_at is not None:
                    self._emit_info(f"Lobby {lobby_id or 'unknown'} closed; cancelled pending accept.")
                self._current_lobby_id = None
                self._clear_pending_lobby()
            return

    def _execute_accept_attempt(self) -> None:
        lobby_id = self._current_lobby_id or ""
        if lobby_id in self._accepted_lobbies or lobby_id in self._exhausted_lobbies:
            self._next_accept_at = None
            return

        attempt_num = self._attempts_for_lobby + 1
        self._attempts_for_lobby = attempt_num
        result = self._accept_action(self.dry_run)

        # Preserve the original foreground window from before Dota 2 was focused.
        if self._previous_window is None and result.previous_window:
            if result.dota_window is None or result.previous_window != result.dota_window:
                self._previous_window = result.previous_window
                self._restore_pending = True
        if result.dota_window is not None:
            self._dota_window = result.dota_window

        if result.ok:
            self._emit_info(f"[Attempt {attempt_num}] {result.message}")
            if self.dry_run:
                self._next_accept_at = None
                if lobby_id:
                    self._accepted_lobbies.add(lobby_id)
                self._maybe_restore_focus()
                return
        else:
            self._emit_warning(f"[Attempt {attempt_num}] {result.message}")

        if self._attempts_for_lobby <= self.max_retries:
            self._next_accept_at = self._clock() + self.retry_interval
        else:
            self._next_accept_at = None
            if lobby_id:
                self._exhausted_lobbies.add(lobby_id)
            self._emit_warning(
                f"Stopped retrying auto-accept after {self._attempts_for_lobby} attempt(s) "
                f"for Lobby {lobby_id or 'unknown'}."
            )

    def _maybe_restore_focus(self) -> None:
        if not self.restore_focus_on_match_accept or self._restore_action is None:
            return
        if not self._restore_pending:
            return
        prev_win = self._previous_window
        self._restore_pending = False
        self._previous_window = None

        if prev_win is None:
            return
        if self._dota_window is not None and prev_win == self._dota_window:
            return

        ok, msg = self._restore_action(prev_win, self.dry_run)
        if ok:
            self._emit_info(msg)
        else:
            self._emit_warning(msg)
