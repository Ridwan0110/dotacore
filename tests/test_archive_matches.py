from __future__ import annotations

import bz2
import json
from pathlib import Path
import threading
import time
from unittest.mock import MagicMock, patch

import pytest

from dotacore.backend.downloads_store import DownloadRecord, DownloadsStore, utc_now_iso
from dotacore.backend.exceptions import DownloadError
from dotacore.backend.models import MatchDetails, PlayerMatchSummary, ReplaySource
from dotacore.backend.service import DotaCoreService
from dotacore.backend.watch_tasks import MatchArchiveTask, run_archive_cycle
from dotacore.frontend.cli.app import CLIApp


def _make_match(
    match_id: int,
    *,
    age_days: float = 1.0,
    cluster: int = 123,
    replay_salt: int = 456,
) -> MatchDetails:
    return MatchDetails(
        match_id=match_id,
        duration_seconds=2100,
        start_time=int(time.time() - age_days * 86400),
        radiant_win=True,
        radiant_score=30,
        dire_score=20,
        cluster=cluster,
        replay_salt=replay_salt,
    )


def test_downloads_store_crud_and_relative_paths(tmp_path: Path):
    store = DownloadsStore(root_dir=tmp_path)
    assert store.list_records() == []
    assert store.has_match(9001) is False

    match_dir = store.match_directory(86745124, 9001)
    match_dir.mkdir(parents=True)
    demo_file = match_dir / "9001_456.dem"
    demo_file.write_bytes(b"PBDEMS2\x00demo-data")

    rec = DownloadRecord(
        match_id=9001,
        profile_id=86745124,
        file_path=store.make_relative_path(demo_file),
        filename=demo_file.name,
        archive_filename="9001_456.dem.bz2",
        format="dem",
        decompressed=True,
        size_bytes=demo_file.stat().st_size,
        source_url="http://replay123.valve.net/570/9001_456.dem.bz2",
        downloaded_at=utc_now_iso(),
    )
    db_path = store.record(rec)
    assert db_path == tmp_path / "downloads.json"
    assert rec.file_path == "86745124/9001/9001_456.dem"

    found = store.find_existing_file(9001)
    assert found is not None
    assert found[0].match_id == 9001
    assert found[1] == demo_file
    assert store.has_match(9001) is True
    assert len(store.list_records(profile_id=86745124)) == 1
    assert store.list_records(profile_id=999) == []

    # Deleting the file invalidates has_match / find_existing_file.
    demo_file.unlink()
    assert store.has_match(9001) is False
    assert store.remove(9001) is True
    assert store.remove(9001) is False


def test_downloads_store_corrupt_json_raises_domain_error(tmp_path: Path):
    db_path = tmp_path / "downloads.json"
    db_path.write_text("{not valid json", encoding="utf-8")
    store = DownloadsStore(root_dir=tmp_path)
    with pytest.raises(DownloadError, match="Failed reading downloads database"):
        store.get(1)


def test_run_archive_cycle_downloads_skips_and_indexes(tmp_path: Path):
    service = DotaCoreService()
    profile_id = 86745124
    store = DownloadsStore(root_dir=tmp_path)

    # Pre-create an already-archived match (should be skipped).
    existing_dir = store.match_directory(profile_id, 1001)
    existing_dir.mkdir(parents=True)
    existing_file = existing_dir / "1001_1.dem"
    existing_file.write_bytes(b"PBDEMS2\x00existing")
    store.record(
        DownloadRecord(
            match_id=1001,
            profile_id=profile_id,
            file_path=store.make_relative_path(existing_file),
            filename=existing_file.name,
            archive_filename="1001_1.dem.bz2",
            format="dem",
            decompressed=True,
            size_bytes=existing_file.stat().st_size,
            source_url="http://replay/1001_1.dem.bz2",
            downloaded_at=utc_now_iso(),
        )
    )

    summaries = [
        PlayerMatchSummary(match_id=1001),  # already archived -> skip
        PlayerMatchSummary(match_id=1002),  # fresh & live -> archive
        PlayerMatchSummary(match_id=1003),  # expired (>14d) -> unavailable
        PlayerMatchSummary(match_id=1004),  # download error -> failed
    ]

    def fake_fetch_match(mid: int) -> MatchDetails:
        if mid == 1003:
            return _make_match(mid, age_days=20.0)
        return _make_match(mid, age_days=1.0)

    def fake_download(url: str, dest_path: Path, progress_cb=None) -> Path:
        if "1004" in url:
            raise DownloadError("simulated network drop")
        dest_path.write_bytes(bz2.compress(b"PBDEMS2\x00match1002"))
        return dest_path

    with patch.object(service, "fetch_player_matches", return_value=summaries), \
         patch.object(service, "fetch_match", side_effect=fake_fetch_match), \
         patch.object(service, "check_valve_replay_status", return_value=(True, 1024)), \
         patch.object(service, "download_replay", side_effect=fake_download), \
         patch.object(service, "decompress_replay") as mock_decompress, \
         patch.object(service, "copy_replay_to_game") as mock_copy_game:
        report = run_archive_cycle(
            service,
            profile_id,
            archive_dir=tmp_path,
            limit=10,
        )

    assert report.checked == 4
    assert report.downloaded == 1
    assert report.skipped == 1
    assert report.unavailable == 1
    assert report.failed == 1
    mock_decompress.assert_not_called()
    mock_copy_game.assert_not_called()

    archived_bz2 = tmp_path / str(profile_id) / "1002" / "1002_456.dem.bz2"
    assert archived_bz2.is_file()
    assert not (tmp_path / str(profile_id) / "1002" / "1002_456.dem").exists()

    raw_db = json.loads((tmp_path / "downloads.json").read_text(encoding="utf-8"))
    assert "1002" in raw_db["downloads"]
    assert raw_db["downloads"]["1002"]["file_path"] == f"{profile_id}/1002/1002_456.dem.bz2"
    assert raw_db["downloads"]["1002"]["format"] == "bz2"
    assert raw_db["downloads"]["1002"]["decompressed"] is False


def test_archive_cycle_no_parse_and_stop_event(tmp_path: Path):
    service = DotaCoreService()
    summaries = [PlayerMatchSummary(match_id=2001), PlayerMatchSummary(match_id=2002)]
    stop_event = threading.Event()
    stop_event.set()

    with patch.object(service, "fetch_player_matches", return_value=summaries):
        report_stopped = run_archive_cycle(
            service, 123, archive_dir=tmp_path, stop_event=stop_event
        )
    assert report_stopped.checked == 0

    match_no_source = MatchDetails(
        match_id=2001,
        duration_seconds=1800,
        start_time=int(time.time()),
        cluster=None,
        replay_salt=None,
    )
    with patch.object(service, "fetch_player_matches", return_value=[summaries[0]]), \
         patch.object(service, "fetch_match", return_value=match_no_source), \
         patch.object(service, "trigger_parse_job") as mock_parse:
        report_no_parse = run_archive_cycle(
            service, 123, archive_dir=tmp_path, auto_parse=False
        )
    assert report_no_parse.unavailable == 1
    mock_parse.assert_not_called()


def test_match_archive_task_interval_and_validation(tmp_path: Path):
    service = DotaCoreService()
    task = MatchArchiveTask(service, 86745124, archive_dir=tmp_path)
    assert task.interval_seconds == 6 * 3600

    with pytest.raises(ValueError, match="greater than 0"):
        MatchArchiveTask(service, 86745124, archive_dir=tmp_path, interval_hours=0)

    with patch("dotacore.backend.watch_tasks.run_archive_cycle") as mock_cycle:
        task.tick()
    mock_cycle.assert_called_once()


def test_manual_download_reuses_archived_dem_even_if_expired(tmp_path: Path, capsys):
    archive_root = tmp_path / "archive"
    target_dir = tmp_path / "dota_replays"
    store = DownloadsStore(root_dir=archive_root)
    match_id = 3001
    match_dir = store.match_directory(86745124, match_id)
    match_dir.mkdir(parents=True)
    archived_dem = match_dir / f"{match_id}_999.dem"
    archived_dem.write_bytes(b"PBDEMS2\x00archived-demo-content")
    store.record(
        DownloadRecord(
            match_id=match_id,
            profile_id=86745124,
            file_path=store.make_relative_path(archived_dem),
            filename=archived_dem.name,
            archive_filename=f"{match_id}_999.dem.bz2",
            format="dem",
            decompressed=True,
            size_bytes=archived_dem.stat().st_size,
            source_url=f"http://replay/{match_id}_999.dem.bz2",
            downloaded_at=utc_now_iso(),
        )
    )

    expired_match = _make_match(match_id, age_days=30.0, replay_salt=999)
    app = CLIApp(
        match_id=str(match_id),
        download_replay=True,
        output_dir=target_dir,
        archive_dir=archive_root,
    )
    with patch.object(app.service, "fetch_match", return_value=expired_match), \
         patch.object(app.service, "check_valve_replay_status") as mock_cdn, \
         patch.object(app.service, "download_replay") as mock_dl:
        code = app.start()

    assert code == 0
    mock_cdn.assert_not_called()
    mock_dl.assert_not_called()
    copied = target_dir / archived_dem.name
    assert copied.is_file()
    assert copied.read_bytes() == archived_dem.read_bytes()
    out = capsys.readouterr().out
    assert "saved bandwidth" in out


def test_manual_download_decompresses_archived_bz2_locally(tmp_path: Path):
    archive_root = tmp_path / "archive"
    target_dir = tmp_path / "out"
    store = DownloadsStore(root_dir=archive_root)
    match_id = 3002
    match_dir = store.match_directory(86745124, match_id)
    match_dir.mkdir(parents=True)
    archived_bz2 = match_dir / f"{match_id}_888.dem.bz2"
    raw_demo = b"PBDEMS2\x00local-decompress"
    archived_bz2.write_bytes(bz2.compress(raw_demo))
    store.record(
        DownloadRecord(
            match_id=match_id,
            profile_id=86745124,
            file_path=store.make_relative_path(archived_bz2),
            filename=archived_bz2.name,
            archive_filename=archived_bz2.name,
            format="bz2",
            decompressed=False,
            size_bytes=archived_bz2.stat().st_size,
            source_url=f"http://replay/{match_id}_888.dem.bz2",
            downloaded_at=utc_now_iso(),
        )
    )

    match = _make_match(match_id, age_days=2.0, replay_salt=888)
    app = CLIApp(
        match_id=str(match_id),
        download_replay=True,
        output_dir=target_dir,
        archive_dir=archive_root,
        auto_decompress=True,
    )
    with patch.object(app.service, "fetch_match", return_value=match), \
         patch.object(app.service, "download_replay") as mock_dl:
        code = app.start()

    assert code == 0
    mock_dl.assert_not_called()
    assert archived_bz2.is_file()  # original archive kept intact
    out_dem = target_dir / f"{match_id}_888.dem"
    assert out_dem.is_file()
    assert out_dem.read_bytes() == raw_demo


def test_manual_download_force_bypasses_archive_reuse(tmp_path: Path):
    archive_root = tmp_path / "archive"
    target_dir = tmp_path / "out"
    store = DownloadsStore(root_dir=archive_root)
    match_id = 3003
    match_dir = store.match_directory(86745124, match_id)
    match_dir.mkdir(parents=True)
    archived_dem = match_dir / f"{match_id}_777.dem"
    archived_dem.write_bytes(b"PBDEMS2\x00old")
    store.record(
        DownloadRecord(
            match_id=match_id,
            profile_id=86745124,
            file_path=store.make_relative_path(archived_dem),
            filename=archived_dem.name,
            archive_filename=f"{match_id}_777.dem.bz2",
            format="dem",
            decompressed=True,
            size_bytes=archived_dem.stat().st_size,
            source_url=f"http://replay/{match_id}_777.dem.bz2",
            downloaded_at=utc_now_iso(),
        )
    )

    match = _make_match(match_id, age_days=1.0, replay_salt=777)
    app = CLIApp(
        match_id=str(match_id),
        download_replay=True,
        output_dir=target_dir,
        archive_dir=archive_root,
        force=True,
    )

    def fake_dl(url: str, dest_path: Path, progress_cb=None) -> Path:
        dest_path.write_bytes(bz2.compress(b"PBDEMS2\x00fresh"))
        return dest_path

    with patch.object(app.service, "fetch_match", return_value=match), \
         patch.object(app.service, "check_valve_replay_status", return_value=(True, 100)), \
         patch.object(app.service, "download_replay", side_effect=fake_dl) as mock_dl:
        code = app.start()

    assert code == 0
    mock_dl.assert_called_once()
    assert (target_dir / archived_dem.name).read_bytes() == b"PBDEMS2\x00fresh"


def test_manual_download_archive_copy_skips_existing_dest(tmp_path: Path, capsys):
    archive_root = tmp_path / "archive"
    target_dir = tmp_path / "dota_replays"
    target_dir.mkdir(parents=True)
    store = DownloadsStore(root_dir=archive_root)
    match_id = 3004
    match_dir = store.match_directory(86745124, match_id)
    match_dir.mkdir(parents=True)
    archived_dem = match_dir / f"{match_id}_555.dem"
    archived_dem.write_bytes(b"PBDEMS2\x00archived")
    existing_dest = target_dir / archived_dem.name
    existing_dest.write_bytes(b"PBDEMS2\x00already-in-dota")
    store.record(
        DownloadRecord(
            match_id=match_id,
            profile_id=86745124,
            file_path=store.make_relative_path(archived_dem),
            filename=archived_dem.name,
            archive_filename=f"{match_id}_555.dem.bz2",
            format="dem",
            decompressed=True,
            size_bytes=archived_dem.stat().st_size,
            source_url=f"http://replay/{match_id}_555.dem.bz2",
            downloaded_at=utc_now_iso(),
        )
    )

    match_no_source = MatchDetails(
        match_id=match_id,
        duration_seconds=1800,
        start_time=int(time.time()),
        cluster=None,
        replay_salt=None,
    )
    app = CLIApp(
        match_id=str(match_id),
        download_replay=True,
        output_dir=target_dir,
        archive_dir=archive_root,
    )
    with patch.object(app.service, "fetch_match", return_value=match_no_source), \
         patch.object(app.service, "download_replay") as mock_dl:
        code = app.start()

    assert code == 0
    mock_dl.assert_not_called()
    assert existing_dest.read_bytes() == b"PBDEMS2\x00already-in-dota"
    assert "Skipping copy" in capsys.readouterr().out
