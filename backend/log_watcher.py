"""Real-time Dota 2 console.log tailer and matchmaking lifecycle parser."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import os
from pathlib import Path
import re
from typing import List, Optional

from .exceptions import ConsoleLogNotFoundError

# Regex patterns adapted from Dota-OverES (game/dota/console.log with -condebug)
RE_TIMESTAMP = re.compile(r"^(\d{2}/\d{2}\s\d{2}:\d{2}:\d{2})")
RE_QUEUE_STARTED = re.compile(r"k_EMsgGCStartFindingMatchResponse")
RE_LOBBY_SUBSCRIBED = re.compile(r"CGCSOCacheSubscribedJob\(owner=<Lobby:(\d+)>\)")
RE_LOBBY_LAUNCHED = re.compile(r"k_EMsgGCPracticeLobbyLaunch")
RE_LOBBY_UNSUBSCRIBED = re.compile(r"CGCSOCacheUnsubscribedJob\(owner=<Lobby:(\d+)>\)")
RE_READY_UP_STATUS = re.compile(r"k_EMsgGCReadyUpStatus")
RE_READY_UP_SENT = re.compile(r"Send msg \d+ \(k_EMsgGCReadyUp\)")


class DotaMatchEventType(str, Enum):
    """Matchmaking lifecycle events parsed from Dota 2's console.log."""

    QUEUE_STARTED = "queue_started"
    MATCH_FOUND = "match_found"
    LOBBY_LAUNCHED = "lobby_launched"
    READY_UP_PROGRESS = "ready_up_progress"
    READY_UP_SENT = "ready_up_sent"
    LOBBY_LEFT = "lobby_left"


@dataclass(frozen=True)
class DotaMatchEvent:
    """Structured matchmaking event extracted from a single console.log line."""

    type: DotaMatchEventType
    timestamp: str
    lobby_id: Optional[str] = None
    raw_line: str = ""


class DotaLogParser:
    """Stateful line parser translating Dota 2 console output into DotaMatchEvent objects."""

    def __init__(self) -> None:
        self.current_lobby_id: Optional[str] = None

    def reset(self) -> None:
        """Reset tracked lobby state."""
        self.current_lobby_id = None

    def parse_line(self, line: str) -> Optional[DotaMatchEvent]:
        """Parse a single console.log line and return a DotaMatchEvent if relevant."""
        if not line or not line.strip():
            return None

        ts_match = RE_TIMESTAMP.match(line)
        timestamp = ts_match.group(1) if ts_match else ""

        if RE_QUEUE_STARTED.search(line):
            return DotaMatchEvent(
                type=DotaMatchEventType.QUEUE_STARTED,
                timestamp=timestamp,
                raw_line=line,
            )

        lobby_sub = RE_LOBBY_SUBSCRIBED.search(line)
        if lobby_sub:
            lobby_id = lobby_sub.group(1)
            self.current_lobby_id = lobby_id
            return DotaMatchEvent(
                type=DotaMatchEventType.MATCH_FOUND,
                timestamp=timestamp,
                lobby_id=lobby_id,
                raw_line=line,
            )

        if RE_LOBBY_LAUNCHED.search(line):
            return DotaMatchEvent(
                type=DotaMatchEventType.LOBBY_LAUNCHED,
                timestamp=timestamp,
                lobby_id=self.current_lobby_id,
                raw_line=line,
            )

        if RE_READY_UP_STATUS.search(line):
            return DotaMatchEvent(
                type=DotaMatchEventType.READY_UP_PROGRESS,
                timestamp=timestamp,
                lobby_id=self.current_lobby_id,
                raw_line=line,
            )

        if RE_READY_UP_SENT.search(line):
            return DotaMatchEvent(
                type=DotaMatchEventType.READY_UP_SENT,
                timestamp=timestamp,
                lobby_id=self.current_lobby_id,
                raw_line=line,
            )

        lobby_unsub = RE_LOBBY_UNSUBSCRIBED.search(line)
        if lobby_unsub:
            lobby_id = lobby_unsub.group(1)
            if self.current_lobby_id == lobby_id:
                self.current_lobby_id = None
            return DotaMatchEvent(
                type=DotaMatchEventType.LOBBY_LEFT,
                timestamp=timestamp,
                lobby_id=lobby_id,
                raw_line=line,
            )

        return None


class DotaLogWatcher:
    """
    Tails Dota 2's game/dota/console.log reliably across Windows, Linux, and macOS.

    On Windows, calling os.stat(path) on a file another process (dota2.exe) holds open
    for writing can return stale sizes. Keeping one persistent file descriptor open and
    calling os.fstat(fd).st_size avoids that staleness and reports live appended bytes.
    """

    def __init__(
        self,
        log_path: Path,
        *,
        start_at_end: bool = True,
        parser: Optional[DotaLogParser] = None,
    ):
        self.log_path = Path(log_path)
        self.start_at_end = start_at_end
        self.parser = parser or DotaLogParser()
        self._fd: Optional[int] = None
        self._offset: int = 0
        self._buffer: str = ""

    @property
    def is_open(self) -> bool:
        return self._fd is not None

    def open(self) -> None:
        """Open the console.log file descriptor for live tailing."""
        if self._fd is not None:
            return
        if not self.log_path.is_file():
            raise ConsoleLogNotFoundError(
                f"Dota 2 console log not found at: {self.log_path}\n"
                "Make sure Dota 2 has '-condebug' added to its Steam Launch Options "
                "and has been launched at least once."
            )

        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
        fd = os.open(str(self.log_path), flags)
        self._fd = fd
        self._offset = os.fstat(fd).st_size if self.start_at_end else 0
        self._buffer = ""

    def close(self) -> None:
        """Close the persistent file descriptor if open."""
        if self._fd is not None:
            try:
                os.close(self._fd)
            finally:
                self._fd = None
                self._buffer = ""

    def __enter__(self) -> DotaLogWatcher:
        self.open()
        return self

    def __exit__(self, _exc_type, _exc, _tb) -> None:
        self.close()

    def poll_once(self) -> List[DotaMatchEvent]:
        """Read any newly appended bytes and return parsed DotaMatchEvent objects."""
        if self._fd is None:
            raise RuntimeError("DotaLogWatcher is not open. Call open() before poll_once().")

        current_size = os.fstat(self._fd).st_size

        # File truncated/recreated on a fresh Dota 2 launch -> rewind to start.
        if current_size < self._offset:
            self._offset = 0
            self._buffer = ""
            self.parser.reset()

        if current_size == self._offset:
            return []

        bytes_to_read = current_size - self._offset
        os.lseek(self._fd, self._offset, os.SEEK_SET)
        chunk = os.read(self._fd, bytes_to_read)
        if not chunk:
            return []

        self._offset += len(chunk)
        text = self._buffer + chunk.decode("utf-8", errors="replace")
        lines = text.splitlines(keepends=False)

        # If the chunk did not end with a newline, keep the trailing fragment buffered.
        if text.endswith(("\n", "\r")):
            self._buffer = ""
        elif lines:
            self._buffer = lines.pop()
        else:
            self._buffer = ""

        events: List[DotaMatchEvent] = []
        for line in lines:
            event = self.parser.parse_line(line)
            if event is not None:
                events.append(event)
        return events
