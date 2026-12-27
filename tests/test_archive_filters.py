from __future__ import annotations

import bz2
from datetime import datetime, timezone
from pathlib import Path
import time
from unittest.mock import patch

import pytest

import dotacore.cli as dotacore
from dotacore.backend.archive_filters import (
    build_filter_config,
    evaluate_archive_filters,
    evaluate_match_filters,
    evaluate_summary_filters,
)
from dotacore.backend.models import MatchDetails, PlayerMatchSummary, PlayerScore
from dotacore.backend.service import DotaCoreService
from dotacore.backend.watch_tasks import run_archive_cycle

HEROES_MAP = {1: "Anti-Mage", 2: "Axe", 8: "Juggernaut"}


def _summary(**overrides) -> PlayerMatchSummary:
    defaults = dict(
        match_id=1001,
        start_time=int(time.time() - 3600),
        radiant_win=True,
        radiant_score=35,
        dire_score=28,
        player_slot=0,  # Radiant
        kills=12,
        deaths=2,
        assists=10,
        hero_id=1,  # Anti-Mage
        duration_seconds=2400,  # 40 min
        game_mode_id=22,  # Ranked All Pick
        lobby_type_id=7,  # Ranked
        party_size=1,  # Solo
        leaver_status=0,
    )
    defaults.update(overrides)
    return PlayerMatchSummary(**defaults)


def _match(**overrides) -> MatchDetails:
    defaults = dict(
        match_id=1001,
        duration_seconds=2400,
        start_time=int(time.time() - 3600),
        radiant_win=True,
        radiant_score=35,
        dire_score=28,
        game_mode_id=22,
        lobby_type_id=7,
        cluster=123,
        replay_salt=456,
        patch_name="7.41",
        players=[
            PlayerScore(
                slot=0,
                name="Player",
                hero_name="Anti-Mage",
                level=25,
                kills=12,
                deaths=2,
                assists=10,
                last_hits=350,
                denies=12,
                net_worth=28000,
                gpm=700,
                xpm=750,
                is_radiant=True,
            )
        ],
    )
    defaults.update(overrides)
    return MatchDetails(**defaults)


def test_player_match_summary_helper_properties():
    rad_win = _summary(player_slot=0, radiant_win=True, kills=10, deaths=0, assists=5)
    assert rad_win.is_radiant is True
    assert rad_win.player_won is True
    assert rad_win.kda_ratio == 15.0

    dire_win = _summary(player_slot=128, radiant_win=False, kills=6, deaths=3, assists=6)
    assert dire_win.is_radiant is False
    assert dire_win.player_won is True
    assert dire_win.kda_ratio == 4.0

    dire_loss = _summary(player_slot=130, radiant_win=True)
    assert dire_loss.player_won is False


def test_build_filter_config_resolves_names_and_validates():
    cfg = build_filter_config(
        result="win",
        lobby_types=("ranked", "7"),
        game_modes=("Ranked All Pick",),
        exclude_game_modes=("turbo",),
        heroes=("anti-mage", "axe"),
        min_duration_minutes=20,
        max_duration_minutes=60,
        patch="Dota 7.41",
        since="2026-12-01",
        heroes_map=HEROES_MAP,
    )
    assert cfg.lobby_type_ids == (7,)
    assert cfg.game_mode_ids == (22,)
    assert cfg.exclude_game_mode_ids == (23,)
    assert cfg.hero_ids == (1, 2)
    assert cfg.min_duration_seconds == 1200
    assert cfg.max_duration_seconds == 3600
    assert cfg.patch == "7.41"
    assert cfg.since_timestamp == int(datetime(2026, 12, 1, tzinfo=timezone.utc).timestamp())
    assert "result=win" in cfg.describe(heroes_map=HEROES_MAP)
    assert "Anti-Mage,Axe" in cfg.describe(heroes_map=HEROES_MAP)

    with pytest.raises(ValueError, match="Unknown hero"):
        build_filter_config(heroes=("not_a_hero",), heroes_map=HEROES_MAP)
    with pytest.raises(ValueError, match="Unknown game mode"):
        build_filter_config(game_modes=("fake_mode",))
    with pytest.raises(ValueError, match="Unknown lobby type"):
        build_filter_config(lobby_types=("fake_lobby",))
    with pytest.raises(ValueError, match="--min-duration cannot be greater"):
        build_filter_config(min_duration_minutes=50, max_duration_minutes=20)
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        build_filter_config(since="12-01-2026")


def test_tier1_and_tier2_summary_and_match_filters():
    base_s = _summary()
    base_m = _match()

    # Passing everything combined (AND across fields, OR within repeatable hero list)
    cfg = build_filter_config(
        result="win",
        side="radiant",
        lobby_types=("ranked",),
        game_modes=("Ranked All Pick", "All Pick"),
        exclude_game_modes=("turbo",),
        heroes=("axe", "anti-mage"),
        min_duration_minutes=30,
        max_duration_minutes=60,
        min_kills=10,
        max_deaths=3,
        min_assists=5,
        min_kda=5.0,
        exclude_abandons=True,
        party_mode="solo",
        max_score_diff=10,
        min_gpm=650,
        min_xpm=700,
        min_net_worth=25000,
        min_last_hits=300,
        patch="7.41",
        max_age_days=2,
        heroes_map=HEROES_MAP,
    )
    assert evaluate_archive_filters(base_s, base_m, cfg).passed is True

    # Each failing dimension rejects cleanly with a reason.
    assert not evaluate_summary_filters(_summary(radiant_win=False), cfg).passed
    assert not evaluate_summary_filters(_summary(player_slot=128, radiant_win=False), cfg).passed
    assert not evaluate_summary_filters(_summary(hero_id=8), cfg).passed
    assert not evaluate_summary_filters(_summary(game_mode_id=23), cfg).passed
    assert not evaluate_summary_filters(_summary(lobby_type_id=0), cfg).passed
    assert not evaluate_summary_filters(_summary(duration_seconds=900), cfg).passed
    assert not evaluate_summary_filters(_summary(kills=5), cfg).passed
    assert not evaluate_summary_filters(_summary(deaths=8), cfg).passed
    assert not evaluate_summary_filters(_summary(leaver_status=1), cfg).passed
    assert not evaluate_summary_filters(_summary(party_size=3), cfg).passed
    assert not evaluate_summary_filters(_summary(radiant_score=50, dire_score=10), cfg).passed
    assert not evaluate_summary_filters(
        _summary(start_time=int(time.time() - 5 * 86400)), cfg
    ).passed

    assert not evaluate_match_filters(base_s, _match(patch_name="7.40"), cfg).passed
    low_stats_player = PlayerScore(
        slot=0,
        name="Player",
        hero_name="Anti-Mage",
        level=18,
        kills=12,
        deaths=2,
        assists=10,
        last_hits=150,
        denies=2,
        net_worth=12000,
        gpm=400,
        xpm=450,
        is_radiant=True,
    )
    res = evaluate_match_filters(base_s, _match(players=[low_stats_player]), cfg)
    assert not res.passed
    assert "gpm=" in res.summary and "xpm=" in res.summary


def test_run_archive_cycle_short_circuits_before_parse_and_download(tmp_path: Path):
    service = DotaCoreService()
    loss_summary = _summary(match_id=5001, radiant_win=False)  # Stage 1 fail
    low_gpm_summary = _summary(match_id=5002, radiant_win=True)  # Stage 2 fail
    good_summary = _summary(match_id=5003, radiant_win=True)  # Passes both

    low_gpm_match = _match(
        match_id=5002,
        players=[
            PlayerScore(
                slot=0,
                name="P",
                hero_name="Anti-Mage",
                level=20,
                kills=12,
                deaths=2,
                assists=10,
                last_hits=200,
                denies=5,
                net_worth=15000,
                gpm=400,
                xpm=500,
                is_radiant=True,
            )
        ],
    )
    good_match = _match(match_id=5003)

    cfg = build_filter_config(result="win", min_gpm=650)

    def fake_fetch_match(mid: int) -> MatchDetails:
        if mid == 5001:
            raise AssertionError("Stage 1 failure must not call fetch_match!")
        return low_gpm_match if mid == 5002 else good_match

    def fake_download(url: str, dest_path: Path, progress_cb=None) -> Path:
        assert "5003" in url
        dest_path.write_bytes(bz2.compress(b"PBDEMS2\x00win"))
        return dest_path

    with patch.object(
        service, "fetch_player_matches", return_value=[loss_summary, low_gpm_summary, good_summary]
    ), patch.object(service, "fetch_match", side_effect=fake_fetch_match), patch.object(
        service, "trigger_parse_job"
    ) as mock_parse, patch.object(
        service, "check_valve_replay_status", return_value=(True, 100)
    ), patch.object(service, "download_replay", side_effect=fake_download) as mock_dl:
        report = run_archive_cycle(service, 86745124, archive_dir=tmp_path, filters=cfg)

    assert report.checked == 3
    assert report.downloaded == 1
    assert report.filtered == 2
    mock_parse.assert_not_called()
    assert mock_dl.call_count == 1
    assert (tmp_path / "86745124" / "5003" / "5003_456.dem.bz2").is_file()


def test_cli_archive_filter_validation_and_dispatch(tmp_path: Path):
    # Filters require --watch
    with pytest.raises(SystemExit) as exc:
        dotacore.main(["archive", "-p", "123", "--result", "win"])
    assert exc.value.code == 2

    # Filters rejected on leaf commands
    with pytest.raises(SystemExit) as exc:
        dotacore.main(["archive", "list", "--result", "win"])
    assert exc.value.code == 2

    # Negative numeric value rejected
    with pytest.raises(SystemExit) as exc:
        dotacore.main(["archive", "-p", "123", "--watch", "--min-gpm", "-5"])
    assert exc.value.code == 2

    # Invalid --since date rejected
    with pytest.raises(SystemExit) as exc:
        dotacore.main(["archive", "-p", "123", "--watch", "--since", "bad-date"])
    assert exc.value.code == 2

    # Valid repeatable + Tier 1 + Tier 2 dispatch
    with patch("dotacore.cli.MatchWatchRunner") as mock_runner_cls, patch(
        "dotacore.backend.service.DotaCoreService.get_heroes_map", return_value=HEROES_MAP
    ):
        mock_runner_cls.return_value.run.return_value = 0
        code = dotacore.main(
            [
                "archive",
                "-p",
                "386771075",
                "--watch",
                "--archive-dir",
                str(tmp_path),
                "--result",
                "win",
                "--side",
                "radiant",
                "--hero",
                "Anti-Mage",
                "--hero",
                "axe",
                "--lobby-type",
                "ranked",
                "--exclude-game-mode",
                "turbo",
                "--min-duration",
                "25",
                "--max-duration",
                "60",
                "--min-kills",
                "8",
                "--max-deaths",
                "4",
                "--min-assists",
                "5",
                "--min-kda",
                "3.5",
                "--exclude-abandons",
                "--party-mode",
                "solo",
                "--max-score-diff",
                "12",
                "--min-gpm",
                "600",
                "--min-xpm",
                "650",
                "--min-net-worth",
                "20000",
                "--min-last-hits",
                "250",
                "--patch",
                "7.41",
                "--max-age-days",
                "7",
                "--since",
                "2026-12-01",
            ]
        )

    assert code == 0
    cfg = mock_runner_cls.call_args.kwargs["archive_filters"]
    assert cfg is not None
    assert cfg.result == "win"
    assert cfg.side == "radiant"
    assert cfg.hero_ids == (1, 2)
    assert cfg.lobby_type_ids == (7,)
    assert cfg.exclude_game_mode_ids == (23,)
    assert cfg.exclude_abandons is True
    assert cfg.party_mode == "solo"
    assert cfg.patch == "7.41"
