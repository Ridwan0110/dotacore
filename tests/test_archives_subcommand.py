from __future__ import annotations

import bz2
import json
from pathlib import Path
import time
from unittest.mock import patch

import pytest

import dotacore.cli as dotacore
from dotacore.backend.downloads_store import DownloadRecord, DownloadsStore, utc_now_iso
from dotacore.backend.models import MatchDetails


def _seed_record(
    store: DownloadsStore,
    *,
    profile_id: int = 86745124,
    match_id: int = 9001,
    filename: str | None = None,
    payload: bytes | None = None,
    size_override: int | None = None,
    source_url: str | None = None,
) -> tuple[DownloadRecord, Path]:
    fname = filename or f"{match_id}_123.dem.bz2"
    raw = payload if payload is not None else bz2.compress(f"PBDEMS2\x00match-{match_id}".encode())
    match_dir = store.match_directory(profile_id, match_id)
    match_dir.mkdir(parents=True, exist_ok=True)
    file_path = match_dir / fname
    file_path.write_bytes(raw)
    rec = DownloadRecord(
        match_id=match_id,
        profile_id=profile_id,
        file_path=store.make_relative_path(file_path),
        filename=fname,
        archive_filename=fname,
        format="dem" if fname.endswith(".dem") else "bz2",
        decompressed=fname.endswith(".dem"),
        size_bytes=size_override if size_override is not None else len(raw),
        source_url=source_url or f"http://replay123.valve.net/570/{fname}",
        downloaded_at=utc_now_iso(),
    )
    store.record(rec)
    return rec, file_path


def test_archive_help_and_validation(capsys):
    assert dotacore.main(["archive"]) == 0
    out = capsys.readouterr().out
    assert "list" in out
    assert "ls" in out
    assert "--watch" in out
    assert "Examples:" not in out
    assert "--examples" in out

    assert dotacore.main(["archive", "--examples"]) == 0
    examples_out = capsys.readouterr().out
    assert "Examples:" in examples_out

    # Top-level --help should not carry archive examples or top-level --archive-dir.
    assert dotacore.main([]) == 0
    root_help = capsys.readouterr().out
    assert "--archive-dir" not in root_help
    assert "archive copy" not in root_help
    for alias in ("archives", "replay", "replays"):
        assert alias in root_help

    for alias in ("archives", "replay", "replays"):
        assert dotacore.main([alias]) == 0
        assert "list" in capsys.readouterr().out

    with pytest.raises(SystemExit) as exc:
        dotacore.main(["archive", "-p", "386771075"])
    assert exc.value.code == 2
    assert "--profile requires --watch" in capsys.readouterr().err

    with pytest.raises(SystemExit) as exc:
        dotacore.main(["archive", "--watch"])
    assert exc.value.code == 2
    assert "--watch requires --profile" in capsys.readouterr().err

    with pytest.raises(SystemExit) as exc:
        dotacore.main(["archive", "--watch", "list"])
    assert exc.value.code == 2
    assert "--watch cannot be used with 'archive list'" in capsys.readouterr().err

    with pytest.raises(SystemExit) as exc:
        dotacore.main(["archive", "copy"])
    assert exc.value.code == 2

    with pytest.raises(SystemExit) as exc:
        dotacore.main(["archive", "copy", "--match-id", "123", "--all"])
    assert exc.value.code == 2

    with pytest.raises(SystemExit) as exc:
        dotacore.main(["-m", "123", "archive", "list"])
    assert exc.value.code == 2


def test_archive_watch_dispatches_runner(tmp_path: Path):
    archive_dir = tmp_path / "store"
    with patch("dotacore.cli.MatchWatchRunner") as mock_runner_cls, patch("dotacore.cli.launch_ui") as mock_launch:
        mock_runner_cls.return_value.run.return_value = 0
        code = dotacore.main(
            [
                "archive",
                "-p",
                "386771075",
                "--watch",
                "--archive-interval",
                "3.5",
                "--limit",
                "20",
                "--no-parse",
                "--archive-dir",
                str(archive_dir),
            ]
        )
    assert code == 0
    mock_launch.assert_not_called()
    kwargs = mock_runner_cls.call_args.kwargs
    assert kwargs["archive_matches"] is True
    assert kwargs["profile_id"] == "386771075"
    assert kwargs["archive_interval_hours"] == 3.5
    assert kwargs["archive_limit"] == 20
    assert kwargs["archive_dir"] == archive_dir
    assert kwargs["auto_decompress"] is False
    assert kwargs["keep_archive"] is False
    assert kwargs["auto_parse"] is False


def test_archive_list_text_and_json_and_profile_filter(tmp_path: Path, capsys):
    store = DownloadsStore(root_dir=tmp_path)
    rec1, _p1 = _seed_record(store, profile_id=111, match_id=1001)
    rec2, _p2 = _seed_record(store, profile_id=222, match_id=1002)

    # --archive-dir after subcommand
    assert dotacore.main(["archive", "list", "--archive-dir", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "1001" in out and "1002" in out
    assert "Total disk usage:" in out

    # --archive-dir before subcommand + ls alias + --json + --profile
    assert (
        dotacore.main(
            ["archive", "--archive-dir", str(tmp_path), "ls", "--profile", "111", "--json"]
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 1
    assert payload["total_size_bytes"] == rec1.size_bytes
    assert payload["downloads"][0]["match_id"] == 1001


def test_archive_check_healthy_and_issues_json(tmp_path: Path, capsys):
    store = DownloadsStore(root_dir=tmp_path)
    _seed_record(store, profile_id=111, match_id=2001)

    assert dotacore.main(["archive", "check", "--archive-dir", str(tmp_path), "--json"]) == 0
    ok_payload = json.loads(capsys.readouterr().out)
    assert ok_payload["healthy"] == 1
    assert ok_payload["issue_count"] == 0

    # Introduce 4 distinct issues: missing, empty, size_mismatch, untracked
    _rec_miss, p_miss = _seed_record(store, profile_id=111, match_id=2002)
    p_miss.unlink()
    _seed_record(store, profile_id=111, match_id=2003, payload=b"", size_override=50)
    _seed_record(store, profile_id=111, match_id=2004, size_override=999999)
    untracked_dir = store.match_directory(111, 2005)
    untracked_dir.mkdir(parents=True)
    (untracked_dir / "2005_1.dem.bz2").write_bytes(bz2.compress(b"PBDEMS2\x00untracked"))

    assert dotacore.main(["archive", "check", "--archive-dir", str(tmp_path), "--json"]) == 1
    bad_payload = json.loads(capsys.readouterr().out)
    issue_map = {item["match_id"]: item["issue"] for item in bad_payload["issues"]}
    assert issue_map == {
        2002: "missing_file",
        2003: "empty_file",
        2004: "size_mismatch",
        2005: "untracked_file",
    }


def test_archive_repair_reindexes_updates_size_and_redownloads(tmp_path: Path, capsys):
    store = DownloadsStore(root_dir=tmp_path)
    # 1. missing -> re-downloaded (compressed)
    _rec_miss, p_miss = _seed_record(store, profile_id=111, match_id=3001)
    p_miss.unlink()
    # 2. size mismatch on valid bz2 -> size updated in DB without download
    _rec_sz, p_sz = _seed_record(store, profile_id=111, match_id=3002, size_override=123456)
    # 3. untracked valid file -> re-indexed into downloads.json
    untracked_dir = store.match_directory(111, 3003)
    untracked_dir.mkdir(parents=True)
    (untracked_dir / "3003_1.dem.bz2").write_bytes(bz2.compress(b"PBDEMS2\x00u3003"))

    def fake_dl(self, url: str, dest_path: Path, progress_cb=None) -> Path:
        dest_path.write_bytes(bz2.compress(b"PBDEMS2\x00restored-3001"))
        return dest_path

    with patch("dotacore.backend.service.DotaCoreService.check_valve_replay_status", return_value=(True, 100)), \
         patch("dotacore.backend.service.DotaCoreService.download_replay", new=fake_dl):
        code = dotacore.main(["archive", "repair", "--archive-dir", str(tmp_path), "--json"])

    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["repaired"] == 3
    assert payload["unfixable"] == 0
    assert payload["failed"] == 0

    by_id = {r["match_id"]: r["status"] for r in payload["results"]}
    assert by_id[3001] == "redownloaded"
    assert by_id[3002] == "size_updated"
    assert by_id[3003] == "reindexed"

    # Follow-up check is completely healthy!
    assert store.get(3002).size_bytes == p_sz.stat().st_size
    assert store.has_match(3003) is True
    assert dotacore.main(["archive", "check", "--archive-dir", str(tmp_path), "--json"]) == 0


def test_archive_repair_reports_expired_unfixable(tmp_path: Path, capsys):
    store = DownloadsStore(root_dir=tmp_path)
    _rec, p_miss = _seed_record(store, profile_id=111, match_id=3099)
    p_miss.unlink()

    expired = MatchDetails(
        match_id=3099,
        duration_seconds=2000,
        start_time=int(time.time() - 30 * 86400),
    )
    with patch("dotacore.backend.service.DotaCoreService.check_valve_replay_status", return_value=(False, None)), \
         patch("dotacore.backend.service.DotaCoreService.fetch_match", return_value=expired):
        code = dotacore.main(["archive", "repair", "--archive-dir", str(tmp_path), "--json"])

    assert code == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["unfixable"] == 1
    assert payload["results"][0]["status"] == "unfixable"


def test_archive_copy_single_and_all(tmp_path: Path, capsys):
    archive_dir = tmp_path / "archive"
    target_dir = tmp_path / "dota_replays"
    store = DownloadsStore(root_dir=archive_dir)
    raw_1 = b"PBDEMS2\x00one"
    raw_2 = b"PBDEMS2\x00two"
    _rec1, p1 = _seed_record(store, profile_id=111, match_id=4001, payload=bz2.compress(raw_1))
    _rec2, p2 = _seed_record(store, profile_id=111, match_id=4002, payload=bz2.compress(raw_2))

    # Copy single match via `cp` alias -> decompresses into target, leaves archive intact
    assert (
        dotacore.main(
            [
                "archive",
                "cp",
                "--match-id",
                "4001",
                "--archive-dir",
                str(archive_dir),
                "--output-dir",
                str(target_dir),
            ]
        )
        == 0
    )
    assert p1.is_file()
    assert (target_dir / "4001_123.dem").read_bytes() == raw_1
    assert not (target_dir / "4002_123.dem").exists()

    # Copy --all -> skips 4001, decompresses 4002
    assert (
        dotacore.main(
            [
                "archive",
                "copy",
                "--all",
                "--archive-dir",
                str(archive_dir),
                "--output-dir",
                str(target_dir),
            ]
        )
        == 0
    )
    assert p2.is_file()
    assert (target_dir / "4002_123.dem").read_bytes() == raw_2
    assert "Skipped: 1" in capsys.readouterr().out

    # Missing match returns exit code 1
    assert (
        dotacore.main(
            [
                "archive",
                "copy",
                "--match-id",
                "999999",
                "--archive-dir",
                str(archive_dir),
                "--output-dir",
                str(target_dir),
            ]
        )
        == 1
    )


def test_archive_delete_validation_single_profile_all_and_stale(tmp_path: Path, capsys):
    store = DownloadsStore(root_dir=tmp_path)
    _rec1, p1 = _seed_record(store, profile_id=111, match_id=5001)
    _rec2, p2 = _seed_record(store, profile_id=111, match_id=5002)
    _rec3, p3 = _seed_record(store, profile_id=222, match_id=5003)
    # Stale record whose file was already removed externally
    _rec4, p4 = _seed_record(store, profile_id=222, match_id=5004)
    p4.unlink()

    # Mutually exclusive target validation
    with pytest.raises(SystemExit) as exc:
        dotacore.main(["archive", "delete"])
    assert exc.value.code == 2
    with pytest.raises(SystemExit) as exc:
        dotacore.main(["archive", "del", "--match-id", "5001", "--all"])
    assert exc.value.code == 2

    # Delete single match via `del` alias
    assert (
        dotacore.main(
            ["archive", "del", "--match-id", "5001", "--archive-dir", str(tmp_path), "--json"]
        )
        == 0
    )
    res_single = json.loads(capsys.readouterr().out)
    assert res_single["deleted"] == 1
    assert res_single["records_removed"] == 1
    assert res_single["freed_bytes"] > 0
    assert not p1.exists()
    assert not p1.parent.exists()  # empty match folder pruned
    assert store.get(5001) is None

    # Delete by profile
    assert (
        dotacore.main(
            ["archive", "delete", "--profile", "111", "--archive-dir", str(tmp_path), "--json"]
        )
        == 0
    )
    res_profile = json.loads(capsys.readouterr().out)
    assert res_profile["deleted"] == 1
    assert not p2.exists()
    assert not (tmp_path / "111").exists()  # empty profile folder pruned

    # Delete missing match returns exit code 1
    assert (
        dotacore.main(["archive", "delete", "--match-id", "999999", "--archive-dir", str(tmp_path)])
        == 1
    )
    capsys.readouterr()

    # Delete --all removes remaining file AND stale record
    assert (
        dotacore.main(["archive", "delete", "--all", "--archive-dir", str(tmp_path), "--json"])
        == 0
    )
    res_all = json.loads(capsys.readouterr().out)
    assert res_all["deleted"] == 1
    assert res_all["records_removed"] == 2
    assert res_all["failed"] == 0
    assert not p3.exists()
    assert not (tmp_path / "222").exists()
    assert store.list_records() == []
    assert (tmp_path / "downloads.json").is_file()
