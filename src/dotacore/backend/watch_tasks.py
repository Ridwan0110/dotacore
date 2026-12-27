"""Reusable WatchTask implementations for DotaCore's WatchEngine."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import threading
import time
from typing import Any, Callable, Optional, Set, Tuple

from .archive_filters import (
    ArchiveFilterConfig,
    evaluate_match_filters,
    evaluate_summary_filters,
)
from .config import (
    ARCHIVE_INTERVAL_HOURS_DEFAULT,
    ARCHIVE_MATCH_LIMIT_DEFAULT,
    AUTO_ACCEPT_DELAY_SECONDS,
    AUTO_ACCEPT_MAX_RETRIES,
    AUTO_ACCEPT_RETRY_INTERVAL_SECONDS,
    FAILOVER_DEFAULT_READY_MODE,
    FAILOVER_HEARTBEAT_INTERVAL_SECONDS,
    VALVE_EXPIRY_THRESHOLD_DAYS,
    WATCH_POLL_INTERVAL_SECONDS,
    resolve_default_replay_dir,
)
from .downloads_store import DownloadRecord, DownloadsStore, utc_now_iso
from .exceptions import (
    ConsoleLogNotFoundError,
    DotaCoreError,
    FailoverAuthError,
    FailoverTransportError,
    ParseTimeoutError,
)
from .failover import (
    FailoverClient,
    FailoverHeartbeat,
    FailoverServerBackend,
    FailoverStandbyStateMachine,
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


@dataclass(frozen=True)
class ArchiveCycleReport:
    """Summary counts from a single profile replay archive check."""

    profile_id: int
    checked: int = 0
    downloaded: int = 0
    skipped: int = 0
    filtered: int = 0
    unavailable: int = 0
    failed: int = 0


def run_archive_cycle(
    service: Any,
    profile_id: int,
    *,
    archive_dir: Optional[Path] = None,
    limit: int = ARCHIVE_MATCH_LIMIT_DEFAULT,
    auto_decompress: bool = False,
    keep_archive: bool = False,
    auto_parse: bool = True,
    filters: Optional[ArchiveFilterConfig] = None,
    stop_event: Optional[threading.Event] = None,
    on_info: Optional[MessageCallback] = None,
    on_success: Optional[MessageCallback] = None,
    on_warning: Optional[MessageCallback] = None,
) -> ArchiveCycleReport:
    """
    Scan a player's recent matches once and archive any downloadable replays into
    `<archive_dir>/<profile_id>/<match_id>/` without copying to Dota 2.

    Every downloaded replay is indexed in `<archive_dir>/downloads.json`.
    """
    root_dir = Path(archive_dir) if archive_dir is not None else resolve_default_replay_dir()
    store = DownloadsStore(root_dir=root_dir)

    def emit_info(msg: str) -> None:
        if on_info is not None:
            on_info(msg)

    def emit_success(msg: str) -> None:
        if on_success is not None:
            on_success(msg)

    def emit_warning(msg: str) -> None:
        if on_warning is not None:
            on_warning(msg)

    emit_info(f"Checking recent matches for profile #{profile_id} (limit={limit})...")
    summaries = service.fetch_player_matches(profile_id, limit=limit, offset=0)
    if not summaries:
        emit_warning(
            f"No matches returned for profile #{profile_id}. "
            "History may be private or empty."
        )
        return ArchiveCycleReport(profile_id=profile_id)

    checked = 0
    downloaded = 0
    skipped = 0
    filtered = 0
    unavailable = 0
    failed = 0

    for summary in summaries:
        if stop_event is not None and stop_event.is_set():
            break

        match_id = summary.match_id
        checked += 1

        if store.has_match(match_id):
            skipped += 1
            continue

        if filters is not None and not filters.is_empty:
            stage1 = evaluate_summary_filters(summary, filters)
            if not stage1.passed:
                filtered += 1
                emit_info(f"Skipping match {match_id}: filtered out ({stage1.summary}).")
                continue

        try:
            match = service.fetch_match(match_id)

            if filters is not None and not filters.is_empty:
                stage2 = evaluate_match_filters(summary, match, filters)
                if not stage2.passed:
                    filtered += 1
                    emit_info(f"Skipping match {match_id}: filtered out ({stage2.summary}).")
                    continue

            if match.age_days > VALVE_EXPIRY_THRESHOLD_DAYS:
                unavailable += 1
                emit_info(f"Match {match_id} is expired ({match.age_days:.0f}d old); skipping.")
                continue

            source = service.resolve_replay_source(match, on_info=emit_info)
            if source is None:
                if not auto_parse:
                    unavailable += 1
                    emit_info(
                        f"Match {match_id} has no replay info and --no-parse is set; skipping."
                    )
                    continue
                emit_info(f"Match {match_id} missing replay info; requesting {service.provider_display_name} parse...")
                try:
                    job_id = service.trigger_parse_job(match_id)
                    service.wait_for_parse(job_id)
                    refreshed = service.fetch_match(match_id)
                    source = service.resolve_replay_source(refreshed, on_info=emit_info)
                except ParseTimeoutError:
                    unavailable += 1
                    emit_warning(f"Parse request timed out for match {match_id}; will retry next cycle.")
                    continue
                if source is None:
                    unavailable += 1
                    emit_warning(f"Replay coordinates still unavailable for match {match_id}.")
                    continue

            is_live, _file_size = service.check_valve_replay_status(source.url)
            if not is_live:
                unavailable += 1
                emit_info(f"Match {match_id} replay is no longer hosted on Valve's CDN; skipping.")
                continue

            match_dir = store.match_directory(profile_id, match_id)
            match_dir.mkdir(parents=True, exist_ok=True)
            archive_path = match_dir / source.archive_filename

            emit_info(f"Archiving match {match_id} -> {match_dir}")
            service.download_replay(url=source.url, dest_path=archive_path)

            final_file = archive_path
            fmt = service.detect_format(archive_path)
            decompressed = False

            if auto_decompress:
                final_file = service.decompress_replay(
                    archive_file=archive_path,
                    delete_archive=not keep_archive,
                )
                fmt = "dem" if final_file.name.endswith(".dem") else fmt
                decompressed = final_file.name.endswith(".dem")

            record = DownloadRecord(
                match_id=match_id,
                profile_id=profile_id,
                file_path=store.make_relative_path(final_file),
                filename=final_file.name,
                archive_filename=source.archive_filename,
                format=fmt,
                decompressed=decompressed,
                size_bytes=final_file.stat().st_size,
                source_url=source.url,
                downloaded_at=utc_now_iso(),
            )
            store.record(record)
            downloaded += 1
            emit_success(f"Archived match {match_id}: {final_file}")
        except (DotaCoreError, OSError) as exc:
            failed += 1
            emit_warning(f"Failed archiving match {match_id}: {exc}")

    report = ArchiveCycleReport(
        profile_id=profile_id,
        checked=checked,
        downloaded=downloaded,
        skipped=skipped,
        filtered=filtered,
        unavailable=unavailable,
        failed=failed,
    )
    emit_info(
        f"Archive cycle complete for #{profile_id}: "
        f"downloaded={downloaded}, skipped={skipped}, filtered={filtered}, "
        f"unavailable={unavailable}, failed={failed}."
    )
    return report


class MatchArchiveTask(WatchTask):
    """
    Periodically monitors a player's recent matches and archives downloadable
    replays to `<archive_dir>/<profile_id>/<match_id>/`.

    WatchEngine executes the first tick immediately at startup and subsequent
    ticks every `interval_hours` (default: 6 hours).
    """

    name = "archive_matches"

    def __init__(
        self,
        service: Any,
        profile_id: int,
        *,
        archive_dir: Optional[Path] = None,
        interval_hours: float = ARCHIVE_INTERVAL_HOURS_DEFAULT,
        limit: int = ARCHIVE_MATCH_LIMIT_DEFAULT,
        auto_decompress: bool = False,
        keep_archive: bool = False,
        auto_parse: bool = True,
        filters: Optional[ArchiveFilterConfig] = None,
        stop_event: Optional[threading.Event] = None,
        on_info: Optional[MessageCallback] = None,
        on_success: Optional[MessageCallback] = None,
        on_warning: Optional[MessageCallback] = None,
    ):
        if interval_hours <= 0:
            raise ValueError("interval_hours must be greater than 0.")
        self.service = service
        self.profile_id = int(profile_id)
        self.archive_dir = Path(archive_dir) if archive_dir is not None else resolve_default_replay_dir()
        self.interval_hours = float(interval_hours)
        self.interval_seconds = self.interval_hours * 3600.0
        self.limit = int(limit)
        self.auto_decompress = bool(auto_decompress)
        self.keep_archive = bool(keep_archive)
        self.auto_parse = bool(auto_parse)
        self.filters = filters
        self._stop_event = stop_event
        self._on_info = on_info
        self._on_success = on_success
        self._on_warning = on_warning

    def tick(self) -> None:
        run_archive_cycle(
            service=self.service,
            profile_id=self.profile_id,
            archive_dir=self.archive_dir,
            limit=self.limit,
            auto_decompress=self.auto_decompress,
            keep_archive=self.keep_archive,
            auto_parse=self.auto_parse,
            filters=self.filters,
            stop_event=self._stop_event,
            on_info=self._on_info,
            on_success=self._on_success,
            on_warning=self._on_warning,
        )


class FailoverHeartbeatTask(WatchTask):
    """
    Periodically monitors primary Dota 2 state and sends HMAC-signed heartbeats
    to the backup failover standby server.

    - Graceful stop() sends POST /api/v1/stand-down so normal exits never trigger backup.
    - Hard power loss terminates the process without stand-down -> backup launches Dota 2.
    """

    name = "failover_heartbeat"

    def __init__(
        self,
        client: FailoverClient,
        *,
        sender_id: str,
        ready_mode: str = FAILOVER_DEFAULT_READY_MODE,
        interval_seconds: float = FAILOVER_HEARTBEAT_INTERVAL_SECONDS,
        is_running_fn: Callable[[], bool],
        log_path_resolver: Optional[Callable[[], Optional[Path]]] = None,
        watcher_factory: Optional[Callable[[Path], DotaLogWatcher]] = None,
        on_info: Optional[MessageCallback] = None,
        on_success: Optional[MessageCallback] = None,
        on_warning: Optional[MessageCallback] = None,
    ):
        if interval_seconds <= 0:
            raise ValueError("interval_seconds must be greater than 0.")
        self.client = client
        self.sender_id = sender_id
        self.ready_mode = ready_mode
        self.interval_seconds = float(interval_seconds)
        self._is_running_fn = is_running_fn
        self._log_path_resolver = log_path_resolver
        self._watcher_factory = watcher_factory or (lambda p: DotaLogWatcher(p, start_at_end=True))
        self._on_info = on_info
        self._on_success = on_success
        self._on_warning = on_warning

        self._watcher: Optional[DotaLogWatcher] = None
        self._log_missing_warned: bool = False
        self._in_match: bool = False
        self._lobby_id: Optional[str] = None
        self._was_ready: bool = False
        self._had_dota_running: bool = False
        self._link_degraded: bool = False
        self._stand_down_reason_on_stop: str = "user_exit"

    def _emit_info(self, message: str) -> None:
        if self._on_info is not None:
            self._on_info(message)

    def _emit_success(self, message: str) -> None:
        if self._on_success is not None:
            self._on_success(message)

    def _emit_warning(self, message: str) -> None:
        if self._on_warning is not None:
            self._on_warning(message)

    def set_stop_reason(self, reason: str) -> None:
        """Override the stand-down reason emitted during graceful stop()."""
        self._stand_down_reason_on_stop = reason

    def start(self) -> None:
        if self.ready_mode == "match":
            self._try_open_log_watcher()

    def stop(self) -> None:
        if self._watcher is not None:
            self._watcher.close()
            self._watcher = None
        try:
            self.client.send_stand_down(
                sender_id=self.sender_id,
                reason=self._stand_down_reason_on_stop,
            )
            self._emit_info(f"Sent failover stand-down (reason={self._stand_down_reason_on_stop}).")
        except (FailoverTransportError, FailoverAuthError) as exc:
            self._emit_warning(f"Failed sending stand-down on exit: {exc}")
        finally:
            self.client.close()

    def _try_open_log_watcher(self) -> None:
        if self._watcher is not None or self._log_path_resolver is None:
            return
        try:
            log_path = self._log_path_resolver()
        except ConsoleLogNotFoundError as exc:
            if not self._log_missing_warned:
                self._log_missing_warned = True
                self._emit_warning(str(exc))
            return
        if log_path is None:
            if not self._log_missing_warned:
                self._log_missing_warned = True
                self._emit_warning(
                    "Dota 2 console.log path could not be resolved. "
                    "Add '-condebug' to Dota 2 launch options, pass --dota-log-path, "
                    "or use --ready-mode dota."
                )
            return

        watcher = self._watcher_factory(log_path)
        try:
            watcher.open()
        except ConsoleLogNotFoundError:
            if not self._log_missing_warned:
                self._log_missing_warned = True
                self._emit_warning(
                    f"Console log not found at {log_path}. Waiting for Dota 2 to create it "
                    "(make sure '-condebug' is in Steam Launch Options, or use --ready-mode dota)."
                )
            return
        self._watcher = watcher
        self._log_missing_warned = False
        self._emit_info(f"Tailing Dota 2 console log for match detection: {log_path}")

    def _poll_match_events(self, dota_running: bool) -> None:
        if not dota_running:
            if self._in_match or self._lobby_id is not None:
                self._in_match = False
                self._lobby_id = None
            return

        if self._watcher is None:
            self._try_open_log_watcher()
        if self._watcher is None:
            return

        for event in self._watcher.poll_once():
            if event.type in (
                DotaMatchEventType.MATCH_FOUND,
                DotaMatchEventType.LOBBY_LAUNCHED,
                DotaMatchEventType.READY_UP_PROGRESS,
                DotaMatchEventType.READY_UP_SENT,
            ):
                if not self._in_match:
                    self._in_match = True
                    self._lobby_id = event.lobby_id or self._lobby_id
                    self._emit_info(
                        f"Active match/lobby detected ({self._lobby_id or 'unknown'}); "
                        "marking backup READY."
                    )
                elif event.lobby_id:
                    self._lobby_id = event.lobby_id
            elif event.type is DotaMatchEventType.LOBBY_LEFT:
                if self._in_match:
                    self._emit_info(
                        f"Left lobby {event.lobby_id or self._lobby_id or 'unknown'}; "
                        "standing backup down."
                    )
                self._in_match = False
                self._lobby_id = None

    def _compute_ready(self, dota_running: bool) -> bool:
        if self.ready_mode == "always":
            return True
        if self.ready_mode == "dota":
            return dota_running
        return dota_running and self._in_match

    def tick(self) -> None:
        dota_running = bool(self._is_running_fn())
        if self.ready_mode == "match":
            self._poll_match_events(dota_running)
        elif not dota_running:
            self._in_match = False
            self._lobby_id = None

        ready = self._compute_ready(dota_running)
        hb = FailoverHeartbeat(
            sender_id=self.sender_id,
            ready=ready,
            ready_mode=self.ready_mode,
            dota_running=dota_running,
            in_match=self._in_match,
            lobby_id=self._lobby_id,
        )

        try:
            if self._was_ready and not ready:
                reason = "dota_closed" if (self._had_dota_running and not dota_running) else "match_ended"
                self.client.send_stand_down(sender_id=self.sender_id, reason=reason)
                self._emit_info(f"Backup stood down (reason={reason}).")
            else:
                self.client.send_heartbeat(hb)
                if ready and not self._was_ready:
                    self._emit_success(f"Backup marked READY [mode={self.ready_mode}].")

            if self._link_degraded:
                self._link_degraded = False
                self._emit_success("Reconnected to failover standby server.")

            self._was_ready = ready
            self._had_dota_running = dota_running
        except FailoverAuthError as exc:
            self._emit_warning(f"Failover authentication error: {exc}")
            raise
        except FailoverTransportError as exc:
            if not self._link_degraded:
                self._link_degraded = True
                self._emit_warning(f"Failover heartbeat failed: {exc}")


class FailoverStandbyTask(WatchTask):
    """
    Hosts a FailoverServerBackend and periodically evaluates the dead-man timer
    inside DotaCore's WatchEngine.
    """

    name = "failover_standby"

    def __init__(
        self,
        server: FailoverServerBackend,
        state_machine: FailoverStandbyStateMachine,
        *,
        poll_interval: float = WATCH_POLL_INTERVAL_SECONDS,
    ):
        self.server = server
        self.state_machine = state_machine
        self.interval_seconds = max(0.05, float(poll_interval))

    def start(self) -> None:
        self.server.start()

    def tick(self) -> None:
        self.state_machine.evaluate()

    def stop(self) -> None:
        self.server.stop()
