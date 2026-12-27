from __future__ import annotations

import time
from pathlib import Path
from unittest.mock import patch
import pytest

import dotacore.cli as dotacore
from dotacore.backend.exceptions import MatchNotFoundError, NetworkError, ProfileNotFoundError
from dotacore.backend.models import MatchDetails, PlayerMatchSummary, PlayerScore, ReplaySource
from dotacore.frontend.cli.app import CLIApp


def _make_match(
    match_id: int = 9032315904,
    *,
    start_time: int | None = None,
    radiant_win: bool = True,
    radiant_score: int = 40,
    dire_score: int = 35,
    patch_name: str = "7.41",
    players: list[PlayerScore] | None = None,
) -> MatchDetails:
    return MatchDetails(
        match_id=match_id,
        duration_seconds=2400,
        start_time=int(time.time()) if start_time is None else start_time,
        radiant_win=radiant_win,
        radiant_score=radiant_score,
        dire_score=dire_score,
        patch_name=patch_name,
        players=players or [],
    )


def test_no_args_prints_help_and_exits_zero(capsys):
    with patch("builtins.input", side_effect=AssertionError("input() must not be called")):
        code = dotacore.main([])
    assert code == 0
    out = capsys.readouterr().out
    assert "usage:" in out
    assert "match" in out
    assert "--match-id" not in out
    assert "--expanded-scoreboard" not in out
    assert "--download-replay" not in out
    assert "--force" not in out

    # `dotacore match` with no args prints match help and exits 0
    code_match = dotacore.main(["match"])
    assert code_match == 0
    match_out = capsys.readouterr().out
    assert "--match-id" in match_out
    assert "--match" in match_out
    assert "-m" in match_out
    assert "--expanded-scoreboard" in match_out
    assert "--download-replay" in match_out
    assert "--force" in match_out


def test_match_card_only(capsys):
    player = PlayerScore(
        slot=0,
        name="HiddenPlayer",
        hero_name="Tiny",
        level=20,
        kills=5,
        deaths=2,
        assists=10,
        last_hits=150,
        denies=5,
        net_worth=15000,
        gpm=450,
        xpm=500,
        is_radiant=True,
    )
    app = CLIApp(match_id="9032315904")
    with patch.object(app.api, "fetch_match", return_value=_make_match(players=[player])), \
         patch("builtins.input", side_effect=AssertionError("input() must not be called")):
        code = app.start()

    assert code == 0
    out = capsys.readouterr().out
    assert "9032315904" in out
    assert "Radiant Victory" in out
    assert "HiddenPlayer" not in out


def test_match_url_and_expanded_scoreboard(capsys):
    player = PlayerScore(
        slot=0,
        name="AncientPlayer",
        hero_name="Tiny",
        level=20,
        kills=5,
        deaths=2,
        assists=10,
        last_hits=150,
        denies=5,
        net_worth=15000,
        gpm=450,
        xpm=500,
        is_radiant=True,
    )
    app = CLIApp(
        match_id="https://www.dotabuff.com/matches/1234567",
        expanded_scoreboard=True,
    )
    with patch.object(app.api, "fetch_match", return_value=_make_match(1234567, players=[player])) as mock_fetch:
        code = app.start()

    assert code == 0
    mock_fetch.assert_called_once_with(1234567)
    out = capsys.readouterr().out
    assert "1234567" in out
    assert "Radiant Victory" in out
    assert "AncientPlayer" in out
    assert "RADIANT VICTORY" in out


def test_download_replay_saves_directly_to_dota_folder(tmp_path: Path, capsys):
    mock_dota_dir = tmp_path / "dota_install"
    replays_dir = mock_dota_dir / "game" / "dota" / "replays"
    replays_dir.mkdir(parents=True)
    fallback_dir = tmp_path / "script_replays"

    mock_source = ReplaySource(
        match_id=9032315904,
        url="http://replay152.valve.net/570/9032315904_1640825826.dem.bz2",
    )
    target_archive = replays_dir / mock_source.archive_filename
    target_dem = replays_dir / "9032315904_1640825826.dem"

    def fake_download(url: str, dest_path: Path, progress_cb=None) -> Path:
        dest_path.write_bytes(b"fake-compressed")
        return dest_path

    def fake_decompress(archive_file: Path, output_file=None, delete_archive=False, progress_cb=None) -> Path:
        assert archive_file == target_archive
        assert delete_archive is True
        target_dem.write_bytes(b"PBDEMS2\x00")
        archive_file.unlink(missing_ok=True)
        return target_dem

    app = CLIApp(match_id="9032315904", download_replay=True)
    app.output_directory = fallback_dir

    with patch.object(app.api, "fetch_match", return_value=_make_match()), \
         patch.object(app.api, "resolve_replay_source", return_value=mock_source), \
         patch.object(app.api, "check_valve_replay_status", return_value=(True, 50000000)), \
         patch.object(app.downloader, "download", side_effect=fake_download), \
         patch.object(app.downloader, "detect_format", return_value="zstd"), \
         patch.object(app.downloader, "decompress", side_effect=fake_decompress), \
         patch.object(
             app.downloader,
             "inspect_demo_header",
             return_value={"server_version": "v6944", "engine_build": 10836},
         ), \
         patch("dotacore.backend.game_finder.DotaGameFinder.find_installation", return_value=mock_dota_dir), \
         patch("dotacore.backend.game_finder.DotaGameFinder.read_steam_inf", return_value={"clientversion": "6944"}):
        code = app.start()

    assert code == 0
    assert target_dem.is_file()
    assert not target_archive.exists()
    assert not fallback_dir.exists()
    out = capsys.readouterr().out
    assert "playdemo replays/9032315904_1640825826" in out
    assert "Compressed archive file was cleaned up." in out


def test_download_replay_skips_existing_unless_force(tmp_path: Path, capsys):
    mock_dota_dir = tmp_path / "dota_install"
    replays_dir = mock_dota_dir / "game" / "dota" / "replays"
    replays_dir.mkdir(parents=True)

    mock_source = ReplaySource(
        match_id=9032315904,
        url="http://replay152.valve.net/570/9032315904_1640825826.dem.bz2",
    )
    existing_dem = replays_dir / "9032315904_1640825826.dem"
    existing_dem.write_bytes(b"PBDEMS2\x00already-here")

    app_skip = CLIApp(match_id="9032315904", download_replay=True, force=False)
    with patch.object(app_skip.api, "fetch_match", return_value=_make_match()), \
         patch.object(app_skip.api, "resolve_replay_source", return_value=mock_source), \
         patch.object(app_skip.api, "check_valve_replay_status") as mock_head, \
         patch.object(app_skip.downloader, "download") as mock_dl, \
         patch.object(app_skip.downloader, "inspect_demo_header", return_value={"server_version": "v6944"}), \
         patch("dotacore.backend.game_finder.DotaGameFinder.find_installation", return_value=mock_dota_dir), \
         patch("dotacore.backend.game_finder.DotaGameFinder.read_steam_inf", return_value={"clientversion": "6944"}):
        code = app_skip.start()

    assert code == 0
    mock_head.assert_not_called()
    mock_dl.assert_not_called()
    out = capsys.readouterr().out
    assert "Replay already exists" in out
    assert "--force" in out

    app_force = CLIApp(match_id="9032315904", download_replay=True, force=True)
    with patch.object(app_force.api, "fetch_match", return_value=_make_match()), \
         patch.object(app_force.api, "resolve_replay_source", return_value=mock_source), \
         patch.object(app_force.api, "check_valve_replay_status", return_value=(True, 1000)), \
         patch.object(app_force.downloader, "download") as mock_dl_force, \
         patch.object(app_force.downloader, "detect_format", return_value="zstd"), \
         patch.object(app_force.downloader, "decompress", return_value=existing_dem), \
         patch.object(app_force.downloader, "inspect_demo_header", return_value={"server_version": "v6944"}), \
         patch("dotacore.backend.game_finder.DotaGameFinder.find_installation", return_value=mock_dota_dir), \
         patch("dotacore.backend.game_finder.DotaGameFinder.read_steam_inf", return_value={"clientversion": "6944"}):
        mock_dl_force.side_effect = lambda url, dest_path, progress_cb=None: (
            dest_path.write_bytes(b"new") or dest_path
        )
        code = app_force.start()

    assert code == 0
    mock_dl_force.assert_called_once()


def test_download_replay_fallback_when_dota_not_found(tmp_path: Path, capsys):
    fallback_dir = tmp_path / "fallback_replays"
    mock_source = ReplaySource(
        match_id=9032315904,
        url="http://replay152.valve.net/570/9032315904_1640825826.dem.bz2",
    )
    fallback_dem = fallback_dir / "9032315904_1640825826.dem"

    app = CLIApp(match_id="9032315904", download_replay=True)
    app.output_directory = fallback_dir

    with patch.object(app.api, "fetch_match", return_value=_make_match()), \
         patch.object(app.api, "resolve_replay_source", return_value=mock_source), \
         patch.object(app.api, "check_valve_replay_status", return_value=(True, 1000)), \
         patch.object(app.downloader, "download") as mock_dl, \
         patch.object(app.downloader, "detect_format", return_value="zstd"), \
         patch.object(app.downloader, "decompress", return_value=fallback_dem), \
         patch.object(app.downloader, "inspect_demo_header", return_value={}), \
         patch("dotacore.backend.game_finder.DotaGameFinder.find_installation", return_value=None):
        def fake_download(url: str, dest_path: Path, progress_cb=None) -> Path:
            dest_path.write_bytes(b"data")
            fallback_dem.write_bytes(b"PBDEMS2\x00")
            return dest_path

        mock_dl.side_effect = fake_download
        code = app.start()

    assert code == 0
    assert fallback_dem.is_file()
    out = capsys.readouterr().out
    assert "Dota 2 installation not found" in out


def test_download_replay_custom_output_dir_overrides_dota_folder(tmp_path: Path):
    custom_dir = tmp_path / "custom_out"
    mock_dota_dir = tmp_path / "dota_install"
    (mock_dota_dir / "game" / "dota" / "replays").mkdir(parents=True)

    mock_source = ReplaySource(
        match_id=9032315904,
        url="http://replay152.valve.net/570/9032315904_1640825826.dem.bz2",
    )

    app = CLIApp(
        match_id="9032315904",
        download_replay=True,
        output_dir=custom_dir,
        keep_archive=True,
    )

    with patch.object(app.api, "fetch_match", return_value=_make_match()), \
         patch.object(app.api, "resolve_replay_source", return_value=mock_source), \
         patch.object(app.api, "check_valve_replay_status", return_value=(True, 1000)), \
         patch.object(app.downloader, "download") as mock_dl, \
         patch.object(app.downloader, "detect_format", return_value="bz2"), \
         patch.object(app.downloader, "decompress") as mock_dec, \
         patch.object(app.downloader, "inspect_demo_header", return_value={}), \
         patch("dotacore.backend.game_finder.DotaGameFinder.find_installation", return_value=mock_dota_dir) as mock_find:
        def fake_dl(url, dest_path, progress_cb=None):
            assert dest_path.parent == custom_dir.resolve()
            dest_path.write_bytes(b"archive")
            return dest_path

        def fake_dec(archive_file, output_file=None, delete_archive=False, progress_cb=None):
            assert delete_archive is False
            dem = custom_dir.resolve() / "9032315904_1640825826.dem"
            dem.write_bytes(b"PBDEMS2\x00")
            return dem

        mock_dl.side_effect = fake_dl
        mock_dec.side_effect = fake_dec
        code = app.start()

    assert code == 0
    mock_find.assert_not_called()
    assert (custom_dir / "9032315904_1640825826.dem").is_file()
    assert (custom_dir / mock_source.archive_filename).is_file()
    assert not list((mock_dota_dir / "game" / "dota" / "replays").iterdir())


def test_download_replay_auto_parse_and_no_parse(tmp_path: Path, capsys):
    mock_source = ReplaySource(
        match_id=9032315904,
        url="http://replay152.valve.net/570/9032315904_1640825826.dem.bz2",
    )
    out_dir = tmp_path / "out"

    # --no-parse fails fast without triggering OpenDota parse job
    app_no_parse = CLIApp(
        match_id="9032315904",
        download_replay=True,
        output_dir=out_dir,
        auto_parse=False,
    )
    with patch.object(app_no_parse.api, "fetch_match", return_value=_make_match()), \
         patch.object(app_no_parse.api, "resolve_replay_source", return_value=None), \
         patch.object(app_no_parse.service, "trigger_parse_job") as mock_trigger:
        code = app_no_parse.start()

    assert code == 1
    mock_trigger.assert_not_called()
    assert "--no-parse" in capsys.readouterr().out

    # Default auto_parse triggers job, waits, refreshes, and downloads
    app_auto = CLIApp(
        match_id="9032315904",
        download_replay=True,
        output_dir=out_dir,
        auto_decompress=False,
        auto_parse=True,
    )
    with patch.object(app_auto.api, "fetch_match", return_value=_make_match()), \
         patch.object(app_auto.api, "resolve_replay_source", side_effect=[None, mock_source]), \
         patch.object(app_auto.service, "trigger_parse_job", return_value="job-42") as mock_trigger, \
         patch.object(app_auto.service, "wait_for_parse", return_value=True) as mock_wait, \
         patch.object(app_auto.api, "check_valve_replay_status", return_value=(True, 500)), \
         patch.object(app_auto.downloader, "download") as mock_dl:
        mock_dl.side_effect = lambda url, dest_path, progress_cb=None: (
            dest_path.write_bytes(b"raw") or dest_path
        )
        code = app_auto.start()

    assert code == 0
    mock_trigger.assert_called_once_with(9032315904)
    mock_wait.assert_called_once()
    assert (out_dir / mock_source.archive_filename).is_file()


def test_download_replay_expired_match_returns_nonzero(capsys):
    app = CLIApp(match_id="1234567", download_replay=True)
    with patch.object(app.api, "fetch_match", return_value=_make_match(1234567, start_time=1000000)), \
         patch.object(app.api, "resolve_replay_source", return_value=None):
        code = app.start()

    assert code == 1
    assert "Valve purges replay files" in capsys.readouterr().out


def test_profile_lookup_with_pagination(capsys):
    summaries = [
        PlayerMatchSummary(
            match_id=9000000011 + i,
            start_time=1700000000 - i * 3600,
            radiant_win=(i % 2 == 0),
            radiant_score=30 + i,
            dire_score=20 + i,
        )
        for i in range(5)
    ]
    app = CLIApp(
        profile_id="https://www.opendota.com/players/86745124",
        limit=5,
        offset=10,
    )
    with patch.object(app.service, "fetch_player_matches", return_value=summaries) as mock_fetch:
        code = app.start()

    assert code == 0
    mock_fetch.assert_called_once_with(86745124, limit=5, offset=10)
    out = capsys.readouterr().out
    assert "9000000011" in out
    assert "--offset 15" in out
    assert "dotacore match -m <match_id>" in out


def test_error_exit_codes(capsys):
    app_missing = CLIApp(match_id="999999999")
    with patch.object(app_missing.api, "fetch_match", side_effect=MatchNotFoundError("not found")):
        assert app_missing.start() == 1

    app_net = CLIApp(match_id="999999999")
    with patch.object(app_net.api, "fetch_match", side_effect=NetworkError("offline")):
        assert app_net.start() == 1

    app_prof = CLIApp(profile_id="86745124")
    with patch.object(app_prof.service, "fetch_player_matches", side_effect=ProfileNotFoundError("missing")):
        assert app_prof.start() == 1

    app_invalid = CLIApp(match_id="not-a-match")
    assert app_invalid.start() == 1
