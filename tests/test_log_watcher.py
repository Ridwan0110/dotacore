from __future__ import annotations

from pathlib import Path
import threading
import time
from typing import List, Optional, Tuple

import pytest

from dotacore.backend.exceptions import ConsoleLogNotFoundError
from dotacore.backend.log_watcher import (
    DotaLogParser,
    DotaLogWatcher,
    DotaMatchEvent,
    DotaMatchEventType,
)
from dotacore.backend.watch_engine import WatchEngine, WatchTask
from dotacore.backend.watch_tasks import MatchAutoAcceptTask
from dotacore.backend.window_control import FocusPressResult


class _FakeClock:
    def __init__(self, start: float = 0.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def test_parser_detects_all_lifecycle_events():
    parser = DotaLogParser()

    ev1 = parser.parse_line("12/22 23:10:01 k_EMsgGCStartFindingMatchResponse")
    assert ev1 is not None
    assert ev1.type is DotaMatchEventType.QUEUE_STARTED
    assert ev1.timestamp == "12/22 23:10:01"

    ev2 = parser.parse_line("12/22 23:10:45 CGCSOCacheSubscribedJob(owner=<Lobby:1234567890>)")
    assert ev2 is not None
    assert ev2.type is DotaMatchEventType.MATCH_FOUND
    assert ev2.lobby_id == "1234567890"
    assert parser.current_lobby_id == "1234567890"

    ev_launch = parser.parse_line("12/22 23:10:45 [GCClient] Send msg 7041 (k_EMsgGCPracticeLobbyLaunch), 11 bytes")
    assert ev_launch is not None
    assert ev_launch.type is DotaMatchEventType.LOBBY_LAUNCHED
    assert ev_launch.lobby_id == "1234567890"

    ev3 = parser.parse_line("12/22 23:10:46 k_EMsgGCReadyUpStatus")
    assert ev3 is not None
    assert ev3.type is DotaMatchEventType.READY_UP_PROGRESS
    assert ev3.lobby_id == "1234567890"

    ev4 = parser.parse_line("12/22 23:10:47 Send msg 7004 (k_EMsgGCReadyUp)")
    assert ev4 is not None
    assert ev4.type is DotaMatchEventType.READY_UP_SENT
    assert ev4.lobby_id == "1234567890"

    ev5 = parser.parse_line("12/22 23:11:00 CGCSOCacheUnsubscribedJob(owner=<Lobby:1234567890>)")
    assert ev5 is not None
    assert ev5.type is DotaMatchEventType.LOBBY_LEFT
    assert ev5.lobby_id == "1234567890"
    assert parser.current_lobby_id is None

    assert parser.parse_line("   ") is None
    assert parser.parse_line("12/22 23:11:01 unrelated engine message") is None


def test_watcher_missing_file_raises_helpful_error(tmp_path: Path):
    watcher = DotaLogWatcher(tmp_path / "missing_console.log")
    with pytest.raises(ConsoleLogNotFoundError, match="-condebug"):
        watcher.open()


def test_watcher_starts_at_eof_buffers_partial_lines_and_handles_truncation(tmp_path: Path):
    log_file = tmp_path / "console.log"
    log_file.write_text(
        "12/22 22:00:00 CGCSOCacheSubscribedJob(owner=<Lobby:111>)\n",
        encoding="utf-8",
    )

    with DotaLogWatcher(log_file, start_at_end=True) as watcher:
        # Existing line before open must be ignored.
        assert watcher.poll_once() == []

        # Write a partial line without newline and invalid UTF-8 byte.
        with open(log_file, "ab") as f:
            f.write(b"12/22 23:00:00 \xff k_EMsgGCStart")
        assert watcher.poll_once() == []

        # Finish the line with CRLF.
        with open(log_file, "ab") as f:
            f.write(b"FindingMatchResponse\r\n")
        events = watcher.poll_once()
        assert len(events) == 1
        assert events[0].type is DotaMatchEventType.QUEUE_STARTED

        # Simulate Dota 2 restarting and truncating console.log.
        log_file.write_text(
            "12/22 23:05:00 CGCSOCacheSubscribedJob(owner=<Lobby:222>)\n",
            encoding="utf-8",
        )
        events = watcher.poll_once()
        assert len(events) == 1
        assert events[0].type is DotaMatchEventType.MATCH_FOUND
        assert events[0].lobby_id == "222"


def test_watch_engine_schedules_tasks_and_isolates_errors():
    clock = _FakeClock()
    calls: List[str] = []
    errors: List[str] = []

    class RecordingTask(WatchTask):
        def __init__(self, name: str, interval: float, fail_once: bool = False):
            self.name = name
            self.interval_seconds = interval
            self._fail_once = fail_once
            self.started = False
            self.stopped = False

        def start(self) -> None:
            self.started = True

        def tick(self) -> None:
            calls.append(self.name)
            if self._fail_once:
                self._fail_once = False
                raise RuntimeError("boom")

        def stop(self) -> None:
            self.stopped = True

    def fake_wait(sleep_for: float, _ev: threading.Event) -> bool:
        clock.advance(sleep_for)
        return False

    t_fast = RecordingTask("fast", 0.25, fail_once=True)
    t_slow = RecordingTask("slow", 1.0)
    engine = WatchEngine(
        tasks=[t_fast, t_slow],
        idle_sleep_cap=0.25,
        on_error=lambda task, exc: errors.append(f"{task.name}:{exc}"),
        clock=clock,
        wait_fn=fake_wait,
    )

    engine.run(max_cycles=5)

    assert t_fast.started and t_fast.stopped
    assert t_slow.started and t_slow.stopped
    assert errors == ["fast:boom"]
    assert calls.count("fast") == 5
    assert calls.count("slow") == 2  # at t=0.0 and t=1.0


def test_auto_accept_task_state_guard_retry_and_restore(tmp_path: Path):
    log_file = tmp_path / "console.log"
    log_file.write_text("", encoding="utf-8")
    clock = _FakeClock()

    accept_calls: List[bool] = []
    restore_calls: List[Tuple[Optional[int], bool]] = []
    warnings: List[str] = []
    infos: List[str] = []

    def fake_accept(dry_run: bool) -> FocusPressResult:
        accept_calls.append(dry_run)
        return FocusPressResult(
            ok=True,
            message="Focused and pressed Enter.",
            previous_window=4242,
            dota_window=9999,
        )

    def fake_restore(handle: Optional[int], dry_run: bool) -> Tuple[bool, str]:
        restore_calls.append((handle, dry_run))
        return False, "Previous window no longer exists (it may have been closed); keeping focus on Dota 2."

    task = MatchAutoAcceptTask(
        log_file,
        accept_action=fake_accept,
        restore_action=fake_restore,
        restore_focus_on_match_accept=True,
        accept_delay=1.0,
        retry_interval=2.0,
        max_retries=1,
        on_info=infos.append,
        on_warning=warnings.append,
        clock=clock,
    )
    task.start()
    try:
        # Lobby without queue event should NOT immediately schedule accept.
        with open(log_file, "a", encoding="utf-8") as f:
            f.write("12/22 23:10:00 CGCSOCacheSubscribedJob(owner=<Lobby:500>)\n")
        task.tick()
        clock.advance(5.0)
        task.tick()
        assert accept_calls == []

        # Queue started + match found DOES schedule accept.
        with open(log_file, "a", encoding="utf-8") as f:
            f.write("12/22 23:11:00 k_EMsgGCStartFindingMatchResponse\n")
            f.write("12/22 23:11:10 CGCSOCacheSubscribedJob(owner=<Lobby:600>)\n")
        task.tick()
        assert accept_calls == []

        # First attempt after accept_delay.
        clock.advance(1.0)
        task.tick()
        assert len(accept_calls) == 1

        # Second attempt (retry) after retry_interval when not confirmed.
        clock.advance(2.0)
        task.tick()
        assert len(accept_calls) == 2
        assert any("Stopped retrying" in w for w in warnings)

        # Confirmation arrives -> restores previous window (which reports closed -> warning!).
        with open(log_file, "a", encoding="utf-8") as f:
            f.write("12/22 23:11:14 Send msg 7004 (k_EMsgGCReadyUp)\n")
        task.tick()
        assert restore_calls == [(4242, False)]
        assert any("no longer exists" in w for w in warnings)
    finally:
        task.stop()


def test_auto_accept_task_triggers_on_ready_up_status_mid_queue_and_cancels_on_leave(tmp_path: Path):
    log_file = tmp_path / "console.log"
    log_file.write_text("", encoding="utf-8")
    clock = _FakeClock()
    accept_calls: List[bool] = []

    task = MatchAutoAcceptTask(
        log_file,
        accept_action=lambda dr: (
            accept_calls.append(dr)
            or FocusPressResult(ok=True, message="ok", previous_window=1, dota_window=2)
        ),
        accept_delay=1.5,
        clock=clock,
    )
    task.start()
    try:
        # Started watching mid-queue or Arcade custom lobby launch:
        # lobby launch schedules accept even without a prior queue event.
        with open(log_file, "a", encoding="utf-8") as f:
            f.write("12/22 23:15:00 [SOCache] CGCSOCacheSubscribedJob(owner=<Lobby:777>) [in cache]\n")
            f.write("12/22 23:15:01 [GCClient] Send msg 7041 (k_EMsgGCPracticeLobbyLaunch), 11 bytes\n")
        task.tick()
        assert accept_calls == []
        clock.advance(1.5)
        task.tick()
        assert len(accept_calls) == 1

        # Lobby closes cleanly.
        with open(log_file, "a", encoding="utf-8") as f:
            f.write("12/22 23:15:03 CGCSOCacheUnsubscribedJob(owner=<Lobby:777>)\n")
        task.tick()

        # Started watching mid-queue: ready-up status schedules accept, and lobby close cancels it.
        with open(log_file, "a", encoding="utf-8") as f:
            f.write("12/22 23:16:00 k_EMsgGCReadyUpStatus\n")
        task.tick()
        assert len(accept_calls) == 1

        with open(log_file, "a", encoding="utf-8") as f:
            f.write("12/22 23:16:01 CGCSOCacheUnsubscribedJob(owner=<Lobby:888>)\n")
        task.tick()
        clock.advance(5.0)
        task.tick()
        assert len(accept_calls) == 1
    finally:
        task.stop()
