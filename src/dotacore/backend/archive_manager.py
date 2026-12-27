"""Integrity checking, repair, and local copy operations for DotaCore's replay archive store."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import shutil
from typing import Any, Callable, Dict, List, Optional, Tuple

from .config import VALVE_EXPIRY_THRESHOLD_DAYS, resolve_default_replay_dir
from .downloads_store import DownloadRecord, DownloadsStore, utc_now_iso
from .exceptions import DotaCoreError, ParseTimeoutError

MessageCallback = Callable[[str], None]

ARCHIVE_FILE_EXTENSIONS = (".dem", ".bz2", ".zst", ".gz")


def expected_dem_filename(archive_filename: str) -> str:
    """Derive the decompressed .dem filename matching Downloader.decompress()."""
    stem = archive_filename
    for ext in (".bz2", ".zst", ".gz"):
        if stem.endswith(ext):
            stem = stem[: -len(ext)]
            break
    if not stem.endswith(".dem"):
        stem = f"{stem}.dem"
    return stem


@dataclass(frozen=True)
class ArchiveCheckIssue:
    """A single integrity issue detected inside a replay archive directory."""

    match_id: int
    profile_id: Optional[int]
    issue: str
    path: str
    expected_size: Optional[int] = None
    actual_size: Optional[int] = None
    detail: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "match_id": self.match_id,
            "profile_id": self.profile_id,
            "issue": self.issue,
            "path": self.path,
            "expected_size": self.expected_size,
            "actual_size": self.actual_size,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class ArchiveCheckReport:
    """Result of validating downloads.json entries against files on disk."""

    archive_dir: str
    db_path: str
    total_records: int
    healthy: int
    issues: List[ArchiveCheckIssue] = field(default_factory=list)

    @property
    def is_healthy(self) -> bool:
        return len(self.issues) == 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema_version": 1,
            "archive_dir": self.archive_dir,
            "db_path": self.db_path,
            "total_records": self.total_records,
            "healthy": self.healthy,
            "issue_count": len(self.issues),
            "issues": [i.to_dict() for i in self.issues],
        }


@dataclass(frozen=True)
class ArchiveRepairItem:
    """Outcome of attempting to repair one detected archive issue."""

    match_id: int
    issue: str
    status: str  # "redownloaded" | "reindexed" | "size_updated" | "unfixable" | "failed"
    detail: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "match_id": self.match_id,
            "issue": self.issue,
            "status": self.status,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class ArchiveRepairReport:
    """Aggregated outcome from repairing archive issues."""

    archive_dir: str
    total_issues: int
    repaired: int
    unfixable: int
    failed: int
    results: List[ArchiveRepairItem] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema_version": 1,
            "archive_dir": self.archive_dir,
            "total_issues": self.total_issues,
            "repaired": self.repaired,
            "unfixable": self.unfixable,
            "failed": self.failed,
            "results": [r.to_dict() for r in self.results],
        }


@dataclass(frozen=True)
class ArchiveCopyItem:
    """Outcome of copying or decompressing one archived replay to the target folder."""

    match_id: int
    status: str  # "copied" | "decompressed" | "skipped" | "failed"
    destination: Optional[str] = None
    detail: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "match_id": self.match_id,
            "status": self.status,
            "destination": self.destination,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class ArchiveCopyReport:
    """Aggregated outcome of copying archived replays to Dota 2 or a custom folder."""

    target_dir: str
    copied: int
    skipped: int
    failed: int
    results: List[ArchiveCopyItem] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema_version": 1,
            "target_dir": self.target_dir,
            "copied": self.copied,
            "skipped": self.skipped,
            "failed": self.failed,
            "results": [r.to_dict() for r in self.results],
        }


@dataclass(frozen=True)
class ArchiveDeleteItem:
    """Outcome of deleting one archived replay entry."""

    match_id: int
    profile_id: Optional[int]
    status: str  # "deleted" | "record_removed" | "not_found" | "failed"
    freed_bytes: int = 0
    path: Optional[str] = None
    detail: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "match_id": self.match_id,
            "profile_id": self.profile_id,
            "status": self.status,
            "freed_bytes": self.freed_bytes,
            "path": self.path,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class ArchiveDeleteReport:
    """Aggregated outcome of deleting archived replays from disk and downloads.json."""

    archive_dir: str
    deleted: int
    records_removed: int
    failed: int
    freed_bytes: int
    results: List[ArchiveDeleteItem] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema_version": 1,
            "archive_dir": self.archive_dir,
            "deleted": self.deleted,
            "records_removed": self.records_removed,
            "failed": self.failed,
            "freed_bytes": self.freed_bytes,
            "results": [r.to_dict() for r in self.results],
        }


def _scan_untracked_files(
    store: DownloadsStore,
    tracked_paths: set[Path],
) -> List[ArchiveCheckIssue]:
    """Detect replay files under `<archive_dir>/<profile_id>/<match_id>/` missing from downloads.json."""
    issues: List[ArchiveCheckIssue] = []
    if not store.root_dir.is_dir():
        return issues

    for profile_dir in sorted(store.root_dir.iterdir()):
        if not profile_dir.is_dir() or not profile_dir.name.isdigit():
            continue
        profile_id = int(profile_dir.name)
        for match_dir in sorted(profile_dir.iterdir()):
            if not match_dir.is_dir() or not match_dir.name.isdigit():
                continue
            match_id = int(match_dir.name)
            for candidate in sorted(match_dir.iterdir()):
                if not candidate.is_file():
                    continue
                if candidate.name.endswith((".part", ".dpart", ".tmp")):
                    continue
                if not candidate.name.endswith(ARCHIVE_FILE_EXTENSIONS):
                    continue
                resolved = candidate.resolve()
                if resolved in tracked_paths:
                    continue
                issues.append(
                    ArchiveCheckIssue(
                        match_id=match_id,
                        profile_id=profile_id,
                        issue="untracked_file",
                        path=str(resolved),
                        actual_size=candidate.stat().st_size,
                        detail="Replay file exists on disk but is missing from downloads.json.",
                    )
                )
    return issues


def check_archive_store(archive_dir: Optional[Path] = None) -> ArchiveCheckReport:
    """Validate every downloads.json record against disk and report untracked archive files."""
    root_dir = Path(archive_dir) if archive_dir is not None else resolve_default_replay_dir()
    store = DownloadsStore(root_dir=root_dir)
    records = store.list_records()

    issues: List[ArchiveCheckIssue] = []
    tracked_paths: set[Path] = set()
    healthy = 0

    for record in records:
        resolved = store.resolve_path(record)
        try:
            tracked_paths.add(resolved.resolve())
        except OSError:
            tracked_paths.add(resolved)

        if not resolved.is_file():
            issues.append(
                ArchiveCheckIssue(
                    match_id=record.match_id,
                    profile_id=record.profile_id,
                    issue="missing_file",
                    path=str(resolved),
                    expected_size=record.size_bytes,
                    actual_size=None,
                    detail="Recorded replay file is missing from disk.",
                )
            )
            continue

        actual_size = resolved.stat().st_size
        if actual_size == 0:
            issues.append(
                ArchiveCheckIssue(
                    match_id=record.match_id,
                    profile_id=record.profile_id,
                    issue="empty_file",
                    path=str(resolved),
                    expected_size=record.size_bytes,
                    actual_size=0,
                    detail="Recorded replay file is empty (0 bytes).",
                )
            )
            continue

        if record.size_bytes > 0 and actual_size != record.size_bytes:
            issues.append(
                ArchiveCheckIssue(
                    match_id=record.match_id,
                    profile_id=record.profile_id,
                    issue="size_mismatch",
                    path=str(resolved),
                    expected_size=record.size_bytes,
                    actual_size=actual_size,
                    detail=(
                        f"File size mismatch (expected {record.size_bytes} bytes, "
                        f"found {actual_size} bytes)."
                    ),
                )
            )
            continue

        healthy += 1

    issues.extend(_scan_untracked_files(store, tracked_paths))

    return ArchiveCheckReport(
        archive_dir=str(store.root_dir.resolve()),
        db_path=str(store.db_path.resolve()),
        total_records=len(records),
        healthy=healthy,
        issues=issues,
    )


def _redownload_archived_match(
    service: Any,
    store: DownloadsStore,
    match_id: int,
    profile_id: Optional[int],
    existing_record: Optional[DownloadRecord],
    *,
    auto_parse: bool = True,
) -> Tuple[str, str]:
    """Attempt to re-download a missing or corrupted replay as a compressed archive."""
    source_url: Optional[str] = existing_record.source_url if existing_record else None
    archive_filename: Optional[str] = existing_record.archive_filename if existing_record else None

    if source_url:
        is_live, _sz = service.check_valve_replay_status(source_url)
        if not is_live:
            source_url = None

    if not source_url:
        match = service.fetch_match(match_id)
        if match.age_days > VALVE_EXPIRY_THRESHOLD_DAYS:
            return (
                "unfixable",
                f"Match {match_id} is expired ({match.age_days:.0f}d old); Valve no longer hosts the replay.",
            )
        source = service.resolve_replay_source(match, on_info=on_info)
        if source is None:
            if not auto_parse:
                return (
                    "unfixable",
                    f"Replay coordinates unavailable for match {match_id} (--no-parse set).",
                )
            try:
                job_id = service.trigger_parse_job(match_id)
                service.wait_for_parse(job_id)
                refreshed = service.fetch_match(match_id)
                source = service.resolve_replay_source(refreshed, on_info=on_info)
            except ParseTimeoutError:
                return "failed", f"{service.provider_display_name} parse request timed out for match {match_id}."
            if source is None:
                return "unfixable", f"Replay coordinates remain unavailable for match {match_id}."

        is_live, _sz = service.check_valve_replay_status(source.url)
        if not is_live:
            return "unfixable", f"Replay is no longer hosted on Valve's CDN ({source.url})."
        source_url = source.url
        archive_filename = source.archive_filename

    if not archive_filename:
        archive_filename = source_url.rsplit("/", 1)[-1]

    if profile_id is not None:
        dest_dir = store.match_directory(profile_id, match_id)
    elif existing_record is not None:
        dest_dir = store.resolve_path(existing_record).parent
    else:
        return "unfixable", f"Cannot determine archive folder for match {match_id} (missing profile_id)."

    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_path = dest_dir / archive_filename
    service.download_replay(url=source_url, dest_path=dest_path)

    fmt = service.detect_format(dest_path)
    new_record = DownloadRecord(
        match_id=match_id,
        profile_id=profile_id,
        file_path=store.make_relative_path(dest_path),
        filename=dest_path.name,
        archive_filename=archive_filename,
        format=fmt,
        decompressed=dest_path.name.endswith(".dem"),
        size_bytes=dest_path.stat().st_size,
        source_url=source_url,
        downloaded_at=utc_now_iso(),
    )
    store.record(new_record)
    return "redownloaded", f"Re-downloaded compressed replay to {dest_path}."


def repair_archive_store(
    service: Any,
    archive_dir: Optional[Path] = None,
    *,
    auto_parse: bool = True,
    on_info: Optional[MessageCallback] = None,
    on_success: Optional[MessageCallback] = None,
    on_warning: Optional[MessageCallback] = None,
) -> ArchiveRepairReport:
    """
    Inspect the archive store using check_archive_store()'s JSON payload and
    attempt to repair each detected issue (re-indexing, updating sizes, or
    re-downloading missing/corrupted files as compressed archives).
    """
    root_dir = Path(archive_dir) if archive_dir is not None else resolve_default_replay_dir()
    store = DownloadsStore(root_dir=root_dir)
    check_payload = check_archive_store(root_dir).to_dict()
    issues = check_payload["issues"]

    def emit_info(msg: str) -> None:
        if on_info is not None:
            on_info(msg)

    def emit_success(msg: str) -> None:
        if on_success is not None:
            on_success(msg)

    def emit_warning(msg: str) -> None:
        if on_warning is not None:
            on_warning(msg)

    results: List[ArchiveRepairItem] = []
    repaired = 0
    unfixable = 0
    failed = 0

    for issue in issues:
        match_id = int(issue["match_id"])
        profile_id = int(issue["profile_id"]) if issue.get("profile_id") is not None else None
        issue_type = str(issue["issue"])
        file_path = Path(issue["path"])
        existing_record = store.get(match_id)

        try:
            if issue_type == "untracked_file":
                if not file_path.is_file() or file_path.stat().st_size == 0:
                    unfixable += 1
                    msg = f"Untracked file {file_path} is empty or missing; skipped."
                    results.append(ArchiveRepairItem(match_id, issue_type, "unfixable", msg))
                    emit_warning(msg)
                    continue

                fmt = service.detect_format(file_path)
                is_dem = file_path.name.endswith(".dem")
                new_record = DownloadRecord(
                    match_id=match_id,
                    profile_id=profile_id,
                    file_path=store.make_relative_path(file_path),
                    filename=file_path.name,
                    archive_filename=file_path.name,
                    format="dem" if is_dem else fmt,
                    decompressed=is_dem,
                    size_bytes=file_path.stat().st_size,
                    source_url=existing_record.source_url if existing_record else "",
                    downloaded_at=utc_now_iso(),
                )
                store.record(new_record)
                repaired += 1
                msg = f"Re-indexed untracked file into downloads.json: {file_path}"
                results.append(ArchiveRepairItem(match_id, issue_type, "reindexed", msg))
                emit_success(msg)
                continue

            if issue_type == "size_mismatch" and file_path.is_file() and file_path.stat().st_size > 0:
                fmt = service.detect_format(file_path)
                if fmt != "unknown" and existing_record is not None:
                    updated = DownloadRecord(
                        match_id=existing_record.match_id,
                        profile_id=existing_record.profile_id,
                        file_path=existing_record.file_path,
                        filename=existing_record.filename,
                        archive_filename=existing_record.archive_filename,
                        format="dem" if file_path.name.endswith(".dem") else fmt,
                        decompressed=file_path.name.endswith(".dem"),
                        size_bytes=file_path.stat().st_size,
                        source_url=existing_record.source_url,
                        downloaded_at=existing_record.downloaded_at or utc_now_iso(),
                    )
                    store.record(updated)
                    repaired += 1
                    msg = (
                        f"Updated recorded size for match {match_id} "
                        f"({existing_record.size_bytes} -> {updated.size_bytes} bytes)."
                    )
                    results.append(ArchiveRepairItem(match_id, issue_type, "size_updated", msg))
                    emit_success(msg)
                    continue
                emit_info(f"Match {match_id} file has unknown header; attempting re-download...")

            if issue_type == "empty_file" and file_path.exists():
                file_path.unlink(missing_ok=True)

            status, detail = _redownload_archived_match(
                service,
                store,
                match_id,
                profile_id,
                existing_record,
                auto_parse=auto_parse,
            )
            results.append(ArchiveRepairItem(match_id, issue_type, status, detail))
            if status == "redownloaded":
                repaired += 1
                emit_success(detail)
            elif status == "unfixable":
                unfixable += 1
                emit_warning(detail)
            else:
                failed += 1
                emit_warning(detail)
        except (DotaCoreError, OSError) as exc:
            failed += 1
            msg = f"Failed repairing match {match_id}: {exc}"
            results.append(ArchiveRepairItem(match_id, issue_type, "failed", msg))
            emit_warning(msg)

    return ArchiveRepairReport(
        archive_dir=str(store.root_dir.resolve()),
        total_issues=len(issues),
        repaired=repaired,
        unfixable=unfixable,
        failed=failed,
        results=results,
    )


def copy_archived_replays(
    service: Any,
    target_dir: Path,
    *,
    archive_dir: Optional[Path] = None,
    match_id: Optional[int] = None,
    copy_all: bool = False,
    auto_decompress: bool = True,
    force: bool = False,
    on_info: Optional[MessageCallback] = None,
    on_success: Optional[MessageCallback] = None,
    on_warning: Optional[MessageCallback] = None,
) -> ArchiveCopyReport:
    """
    Copy (and optionally decompress) one or all archived replays into `target_dir`
    while leaving the archive store intact.
    """
    if (match_id is None and not copy_all) or (match_id is not None and copy_all):
        raise ValueError("Specify either match_id or copy_all=True (not both).")

    root_dir = Path(archive_dir) if archive_dir is not None else resolve_default_replay_dir()
    store = DownloadsStore(root_dir=root_dir)
    dest_root = Path(target_dir).expanduser().resolve()

    def emit_info(msg: str) -> None:
        if on_info is not None:
            on_info(msg)

    def emit_success(msg: str) -> None:
        if on_success is not None:
            on_success(msg)

    def emit_warning(msg: str) -> None:
        if on_warning is not None:
            on_warning(msg)

    if copy_all:
        targets = store.list_records()
    else:
        rec = store.get(int(match_id))  # type: ignore[arg-type]
        if rec is None:
            msg = f"Match {match_id} is not present in '{store.db_path}'."
            emit_warning(msg)
            return ArchiveCopyReport(
                target_dir=str(dest_root),
                copied=0,
                skipped=0,
                failed=1,
                results=[ArchiveCopyItem(int(match_id), "failed", None, msg)],  # type: ignore[arg-type]
            )
        targets = [rec]

    copied = 0
    skipped = 0
    failed = 0
    results: List[ArchiveCopyItem] = []

    dest_root.mkdir(parents=True, exist_ok=True)

    for record in targets:
        src_path = store.resolve_path(record)
        if not src_path.is_file() or src_path.stat().st_size == 0:
            failed += 1
            msg = f"Archived file for match {record.match_id} is missing or empty: {src_path}"
            results.append(ArchiveCopyItem(record.match_id, "failed", None, msg))
            emit_warning(msg)
            continue

        src_is_dem = src_path.name.endswith(".dem")
        try:
            if not src_is_dem and auto_decompress:
                dest_file = dest_root / expected_dem_filename(src_path.name)
                if dest_file.is_file() and dest_file.stat().st_size > 0 and not force:
                    skipped += 1
                    msg = f"Match {record.match_id} already exists at {dest_file}; skipped."
                    results.append(ArchiveCopyItem(record.match_id, "skipped", str(dest_file), msg))
                    emit_info(msg)
                    continue
                emit_info(f"Decompressing match {record.match_id} -> {dest_file}")
                out_path = service.decompress_replay(
                    archive_file=src_path,
                    output_file=dest_file,
                    delete_archive=False,
                )
                copied += 1
                msg = f"Decompressed match {record.match_id} to {out_path}."
                results.append(ArchiveCopyItem(record.match_id, "decompressed", str(out_path), msg))
                emit_success(msg)
            else:
                dest_file = dest_root / src_path.name
                if src_path.resolve() == dest_file.resolve():
                    skipped += 1
                    msg = f"Match {record.match_id} already resides at {dest_file}; skipped."
                    results.append(ArchiveCopyItem(record.match_id, "skipped", str(dest_file), msg))
                    emit_info(msg)
                    continue
                if dest_file.is_file() and dest_file.stat().st_size > 0 and not force:
                    skipped += 1
                    msg = f"Match {record.match_id} already exists at {dest_file}; skipped."
                    results.append(ArchiveCopyItem(record.match_id, "skipped", str(dest_file), msg))
                    emit_info(msg)
                    continue
                shutil.copy2(src_path, dest_file)
                copied += 1
                msg = f"Copied match {record.match_id} to {dest_file}."
                results.append(ArchiveCopyItem(record.match_id, "copied", str(dest_file), msg))
                emit_success(msg)
        except (DotaCoreError, OSError) as exc:
            failed += 1
            msg = f"Failed copying match {record.match_id}: {exc}"
            results.append(ArchiveCopyItem(record.match_id, "failed", None, msg))
            emit_warning(msg)

    return ArchiveCopyReport(
        target_dir=str(dest_root),
        copied=copied,
        skipped=skipped,
        failed=failed,
        results=results,
    )


def _prune_empty_archive_dirs(file_path: Path, archive_root: Path) -> None:
    """Remove empty parent directories up to (but not including) `archive_root`."""
    try:
        root_resolved = archive_root.resolve()
        current = file_path.resolve().parent
    except OSError:
        return

    while current != root_resolved and root_resolved in current.parents:
        try:
            current.rmdir()
        except OSError:
            break
        current = current.parent


def delete_archived_replays(
    archive_dir: Optional[Path] = None,
    *,
    match_id: Optional[int] = None,
    profile_id: Optional[int] = None,
    delete_all: bool = False,
    on_info: Optional[MessageCallback] = None,
    on_success: Optional[MessageCallback] = None,
    on_warning: Optional[MessageCallback] = None,
) -> ArchiveDeleteReport:
    """
    Delete one, one profile's, or all archived replays tracked in downloads.json
    and remove their database entries. Cleans up empty match/profile folders.
    """
    selected = sum(
        (match_id is not None, profile_id is not None, bool(delete_all))
    )
    if selected != 1:
        raise ValueError("Specify exactly one of match_id, profile_id, or delete_all=True.")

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

    if delete_all:
        targets = store.list_records()
    elif profile_id is not None:
        targets = store.list_records(profile_id=int(profile_id))
        if not targets:
            msg = f"No archived replays found for profile #{profile_id} in '{store.db_path}'."
            emit_warning(msg)
            return ArchiveDeleteReport(
                archive_dir=str(store.root_dir.resolve()),
                deleted=0,
                records_removed=0,
                failed=1,
                freed_bytes=0,
                results=[ArchiveDeleteItem(0, int(profile_id), "not_found", 0, None, msg)],
            )
    else:
        rec = store.get(int(match_id))  # type: ignore[arg-type]
        if rec is None:
            msg = f"Match {match_id} is not present in '{store.db_path}'."
            emit_warning(msg)
            return ArchiveDeleteReport(
                archive_dir=str(store.root_dir.resolve()),
                deleted=0,
                records_removed=0,
                failed=1,
                freed_bytes=0,
                results=[ArchiveDeleteItem(int(match_id), None, "not_found", 0, None, msg)],  # type: ignore[arg-type]
            )
        targets = [rec]

    deleted = 0
    records_removed = 0
    failed = 0
    freed_bytes = 0
    results: List[ArchiveDeleteItem] = []

    if delete_all and not targets:
        emit_info("No archived replays found; nothing to delete.")
        return ArchiveDeleteReport(
            archive_dir=str(store.root_dir.resolve()),
            deleted=0,
            records_removed=0,
            failed=0,
            freed_bytes=0,
            results=[],
        )

    for record in targets:
        file_path = store.resolve_path(record)
        try:
            if file_path.is_file():
                size = file_path.stat().st_size
                file_path.unlink()
                _prune_empty_archive_dirs(file_path, store.root_dir)
                store.remove(record.match_id)
                deleted += 1
                records_removed += 1
                freed_bytes += size
                msg = f"Deleted archived replay for match {record.match_id}: {file_path}"
                results.append(
                    ArchiveDeleteItem(
                        record.match_id,
                        record.profile_id,
                        "deleted",
                        size,
                        str(file_path),
                        msg,
                    )
                )
                emit_success(msg)
            else:
                _prune_empty_archive_dirs(file_path, store.root_dir)
                store.remove(record.match_id)
                records_removed += 1
                msg = (
                    f"File for match {record.match_id} was already missing; "
                    "removed stale entry from downloads.json."
                )
                results.append(
                    ArchiveDeleteItem(
                        record.match_id,
                        record.profile_id,
                        "record_removed",
                        0,
                        str(file_path),
                        msg,
                    )
                )
                emit_info(msg)
        except (DotaCoreError, OSError) as exc:
            failed += 1
            msg = f"Failed deleting match {record.match_id}: {exc}"
            results.append(
                ArchiveDeleteItem(
                    record.match_id,
                    record.profile_id,
                    "failed",
                    0,
                    str(file_path),
                    msg,
                )
            )
            emit_warning(msg)

    return ArchiveDeleteReport(
        archive_dir=str(store.root_dir.resolve()),
        deleted=deleted,
        records_removed=records_removed,
        failed=failed,
        freed_bytes=freed_bytes,
        results=results,
    )
