"""Reusable single-threaded cooperative watch loop for background DotaCore tasks."""

from __future__ import annotations

from abc import ABC, abstractmethod
import threading
import time
from typing import Callable, Dict, List, Optional

from .config import WATCH_IDLE_SLEEP_CAP_SECONDS


class WatchTask(ABC):
    """
    A non-blocking periodic task executed by WatchEngine.

    Subclasses must implement `tick()` so it returns promptly without owning
    its own endless loop.
    """

    name: str
    interval_seconds: float

    def start(self) -> None:
        """Initialize task resources before the watch loop begins."""

    @abstractmethod
    def tick(self) -> None:
        """Execute a single non-blocking polling or scheduling step."""

    def stop(self) -> None:
        """Release task resources cleanly when the watch loop terminates."""


class WatchEngine:
    """
    Coordinates one or more WatchTask instances on a shared monotonic schedule.

    Keeps normal CLI invocations single-shot; only runs continuously when
    started by continuous commands such as `archive`, `dota auto-accept`, and `failover`.
    """

    def __init__(
        self,
        tasks: Optional[List[WatchTask]] = None,
        *,
        idle_sleep_cap: float = WATCH_IDLE_SLEEP_CAP_SECONDS,
        on_error: Optional[Callable[[WatchTask, Exception], None]] = None,
        clock: Callable[[], float] = time.monotonic,
        wait_fn: Optional[Callable[[float, threading.Event], bool]] = None,
    ):
        self._tasks: List[WatchTask] = list(tasks or [])
        self._idle_sleep_cap = max(0.01, float(idle_sleep_cap))
        self._on_error = on_error
        self._clock = clock
        self._wait_fn = wait_fn

    @property
    def tasks(self) -> List[WatchTask]:
        """Return a shallow copy of registered tasks."""
        return list(self._tasks)

    def add_task(self, task: WatchTask) -> None:
        """Register a WatchTask to run inside this engine."""
        if task.interval_seconds <= 0:
            raise ValueError(f"WatchTask '{task.name}' interval_seconds must be positive.")
        self._tasks.append(task)

    def run(
        self,
        stop_event: Optional[threading.Event] = None,
        max_cycles: Optional[int] = None,
    ) -> None:
        """
        Start all registered tasks and execute due ticks until stopped.

        - Stops cleanly on `stop_event.set()`, `KeyboardInterrupt`, or `max_cycles`.
        - Isolates per-task exceptions during `tick()` so one failing task does not
          terminate unrelated tasks.
        """
        if not self._tasks:
            return

        event = stop_event or threading.Event()
        started: List[WatchTask] = []
        next_due: Dict[int, float] = {}

        try:
            for task in self._tasks:
                task.start()
                started.append(task)
                next_due[id(task)] = self._clock()

            cycles = 0
            while not event.is_set():
                now = self._clock()
                earliest_due: Optional[float] = None

                for task in started:
                    if event.is_set():
                        break
                    task_key = id(task)
                    due = next_due[task_key]
                    if now >= due:
                        try:
                            task.tick()
                        except Exception as exc:
                            if self._on_error is not None:
                                self._on_error(task, exc)
                            else:
                                raise
                        next_due[task_key] = self._clock() + task.interval_seconds
                    due_after = next_due[task_key]
                    if earliest_due is None or due_after < earliest_due:
                        earliest_due = due_after

                cycles += 1
                if max_cycles is not None and cycles >= max_cycles:
                    break
                if event.is_set():
                    break

                if earliest_due is None:
                    sleep_for = self._idle_sleep_cap
                else:
                    sleep_for = max(0.0, min(self._idle_sleep_cap, earliest_due - self._clock()))

                if sleep_for > 0:
                    if self._wait_fn is not None:
                        if self._wait_fn(sleep_for, event):
                            break
                    elif event.wait(timeout=sleep_for):
                        break
        except KeyboardInterrupt:
            pass
        finally:
            for task in reversed(started):
                try:
                    task.stop()
                except Exception as exc:
                    if self._on_error is not None:
                        self._on_error(task, exc)
