"""Persistent JSON database tracking locally archived Dota 2 replays."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .config import DOWNLOADS_DB_FILENAME, resolve_default_replay_dir
from .exceptions import DownloadError

DOWNLOADS_SCHEMA_VERSION = 1


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format with 'Z' suffix."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


@dataclass(frozen=True)
class DownloadRecord:
    """Metadata entry stored in replays/downloads.json for an archived match replay."""

    match_id: int
    profile_id: Optional[int]
    file_path: str
    filename: str
    archive_filename: str
    format: str
    decompressed: bool
    size_bytes: int
    source_url: str
    downloaded_at: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "match_id": self.match_id,
            "profile_id": self.profile_id,
            "file_path": self.file_path,
            "filename": self.filename,
            "archive_filename": self.archive_filename,
            "format": self.format,
            "decompressed": self.decompressed,
            "size_bytes": self.size_bytes,
            "source_url": self.source_url,
            "downloaded_at": self.downloaded_at,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> DownloadRecord:
        return cls(
            match_id=int(data["match_id"]),
            profile_id=int(data["profile_id"]) if data.get("profile_id") is not None else None,
            file_path=str(data["file_path"]),
            filename=str(data["filename"]),
            archive_filename=str(data.get("archive_filename") or data["filename"]),
            format=str(data.get("format") or "unknown"),
            decompressed=bool(data.get("decompressed", False)),
            size_bytes=int(data.get("size_bytes", 0)),
            source_url=str(data.get("source_url") or ""),
            downloaded_at=str(data.get("downloaded_at") or ""),
        )


class DownloadsStore:
    """
    Manages the JSON index at `<root_dir>/downloads.json`.

    Paths are stored relative to `root_dir` (POSIX slashes) so the archive
    directory can be moved without breaking references. Writes are atomic via
    a temporary file and `replace()`.
    """

    def __init__(self, root_dir: Optional[Path] = None, db_filename: str = DOWNLOADS_DB_FILENAME):
        self.root_dir = Path(root_dir) if root_dir is not None else resolve_default_replay_dir()
        self.db_path = self.root_dir / db_filename

    def match_directory(self, profile_id: int, match_id: int) -> Path:
        """Return the archive directory `<root_dir>/<profile_id>/<match_id>`."""
        return self.root_dir / str(profile_id) / str(match_id)

    def _read_raw(self) -> Dict[str, Any]:
        if not self.db_path.is_file():
            return {"schema_version": DOWNLOADS_SCHEMA_VERSION, "downloads": {}}
        try:
            data = json.loads(self.db_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise DownloadError(f"Failed reading downloads database '{self.db_path}': {exc}") from exc

        if not isinstance(data, dict):
            raise DownloadError(f"Invalid downloads database format in '{self.db_path}'.")
        downloads = data.get("downloads")
        if not isinstance(downloads, dict):
            data["downloads"] = {}
        data.setdefault("schema_version", DOWNLOADS_SCHEMA_VERSION)
        return data

    def _write_raw(self, data: Dict[str, Any]) -> None:
        self.root_dir.mkdir(parents=True, exist_ok=True)
        temp_path = self.db_path.with_suffix(self.db_path.suffix + ".tmp")
        payload = json.dumps(data, indent=2, sort_keys=True) + "\n"
        try:
            temp_path.write_text(payload, encoding="utf-8", newline="\n")
            temp_path.replace(self.db_path)
        except OSError as exc:
            temp_path.unlink(missing_ok=True)
            raise DownloadError(f"Failed writing downloads database '{self.db_path}': {exc}") from exc

    def resolve_path(self, record: DownloadRecord) -> Path:
        """Resolve a record's stored path relative to `root_dir`."""
        stored = Path(record.file_path)
        if stored.is_absolute():
            return stored
        return self.root_dir / stored

    def make_relative_path(self, path: Path) -> str:
        """Convert a file path under `root_dir` to a portable POSIX string."""
        try:
            return path.resolve().relative_to(self.root_dir.resolve()).as_posix()
        except ValueError:
            return str(path.resolve())

    def get(self, match_id: int) -> Optional[DownloadRecord]:
        """Fetch a DownloadRecord by match ID, or None if not present."""
        data = self._read_raw()
        entry = data["downloads"].get(str(match_id))
        if not isinstance(entry, dict):
            return None
        return DownloadRecord.from_dict(entry)

    def find_existing_file(self, match_id: int) -> Optional[Tuple[DownloadRecord, Path]]:
        """
        Return `(record, resolved_path)` if `match_id` is recorded in downloads.json
        and the file still exists and is non-empty on disk.
        """
        record = self.get(match_id)
        if record is None:
            return None
        path = self.resolve_path(record)
        if path.is_file() and path.stat().st_size > 0:
            return record, path
        return None

    def has_match(self, match_id: int) -> bool:
        """Return True when the match replay is recorded and present on disk."""
        return self.find_existing_file(match_id) is not None

    def record(self, entry: DownloadRecord) -> Path:
        """Insert or update a DownloadRecord atomically and return the database path."""
        data = self._read_raw()
        data["schema_version"] = DOWNLOADS_SCHEMA_VERSION
        data["downloads"][str(entry.match_id)] = entry.to_dict()
        self._write_raw(data)
        return self.db_path

    def remove(self, match_id: int) -> bool:
        """Delete a record by match ID. Returns True if an entry was removed."""
        data = self._read_raw()
        removed = data["downloads"].pop(str(match_id), None) is not None
        if removed:
            self._write_raw(data)
        return removed

    def list_records(self, profile_id: Optional[int] = None) -> List[DownloadRecord]:
        """Return all stored records, optionally filtered by profile ID."""
        data = self._read_raw()
        records: List[DownloadRecord] = []
        for entry in data["downloads"].values():
            if not isinstance(entry, dict):
                continue
            rec = DownloadRecord.from_dict(entry)
            if profile_id is None or rec.profile_id == profile_id:
                records.append(rec)
        records.sort(key=lambda r: r.match_id, reverse=True)
        return records
