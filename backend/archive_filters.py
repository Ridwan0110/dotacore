"""Composable two-stage filter engine for DotaCore background match archiving."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import re
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from .models import GAME_MODES, LOBBY_TYPES, MatchDetails, PlayerMatchSummary, PlayerScore


def _normalize_token(value: str) -> str:
    """Normalize names like 'Anti-Mage', 'anti mage', or 'Ranked All Pick' for matching."""
    return re.sub(r"[\s_\-]+", " ", value.strip().lower())


def parse_since_date(raw: str) -> int:
    """Parse YYYY-MM-DD as a UTC midnight Unix timestamp."""
    cleaned = raw.strip()
    try:
        dt = datetime.strptime(cleaned, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise ValueError(f"Invalid --since date '{raw}'. Expected YYYY-MM-DD format.") from exc
    return int(dt.timestamp())


def normalize_patch_string(raw: str) -> str:
    """Normalize patch text such as 'Dota 7.41' or ' 7.41 ' -> '7.41'."""
    cleaned = raw.strip().lower()
    if cleaned.startswith("dota "):
        cleaned = cleaned[5:].strip()
    return cleaned


def resolve_mapping_id(
    raw: str,
    mapping: Dict[int, str],
    label: str,
) -> int:
    """Resolve a numeric ID or friendly name against a `{id: name}` mapping."""
    cleaned = raw.strip()
    if cleaned.isdigit():
        num = int(cleaned)
        if num in mapping:
            return num
        available = ", ".join(f"{k}={v}" for k, v in sorted(mapping.items()))
        raise ValueError(f"Unknown {label} ID '{raw}'. Known values: {available}")

    norm = _normalize_token(cleaned)
    for item_id, item_name in mapping.items():
        if _normalize_token(item_name) == norm:
            return item_id

    # Allow unambiguous substring/prefix? Better: exact match with clear error listing choices.
    available = ", ".join(f"{v} ({k})" for k, v in sorted(mapping.items()))
    raise ValueError(f"Unknown {label} '{raw}'. Known values: {available}")


def resolve_hero_id(raw: str, heroes_map: Dict[int, str]) -> int:
    """Resolve a numeric hero ID or localized hero name (case-insensitive)."""
    cleaned = raw.strip()
    if cleaned.isdigit():
        hero_id = int(cleaned)
        if not heroes_map or hero_id in heroes_map:
            return hero_id
        raise ValueError(f"Unknown hero ID '{raw}'.")

    if not heroes_map:
        raise ValueError(
            f"Cannot resolve hero name '{raw}' because hero constants could not be loaded. "
            "Pass a numeric hero ID instead."
        )

    norm = _normalize_token(cleaned)
    for hero_id, hero_name in heroes_map.items():
        if _normalize_token(hero_name) == norm:
            return hero_id

    raise ValueError(f"Unknown hero name '{raw}'. Check spelling or pass a numeric hero ID.")


@dataclass(frozen=True)
class FilterResult:
    """Outcome of evaluating archive filter criteria against a match."""

    passed: bool
    reasons: Tuple[str, ...] = ()

    @property
    def summary(self) -> str:
        return "; ".join(self.reasons)


@dataclass(frozen=True)
class ArchiveFilterConfig:
    """
    Filter criteria applied during an `archive -p <id> --watch` session.

    All specified filters combine with logical AND; repeatable tuple filters
    (`hero_ids`, `game_mode_ids`, `exclude_game_mode_ids`, `lobby_type_ids`)
    combine with logical OR within the same field.
    """

    # Tier 1: core filters
    result: Optional[str] = None  # "win" | "loss"
    lobby_type_ids: Tuple[int, ...] = ()
    game_mode_ids: Tuple[int, ...] = ()
    exclude_game_mode_ids: Tuple[int, ...] = ()
    hero_ids: Tuple[int, ...] = ()
    min_duration_seconds: Optional[int] = None
    max_duration_seconds: Optional[int] = None
    min_kills: Optional[int] = None
    max_deaths: Optional[int] = None
    min_assists: Optional[int] = None
    min_kda: Optional[float] = None
    side: Optional[str] = None  # "radiant" | "dire"

    # Tier 2: extended filters
    exclude_abandons: bool = False
    party_mode: Optional[str] = None  # "solo" | "party"
    max_score_diff: Optional[int] = None
    min_gpm: Optional[int] = None
    min_xpm: Optional[int] = None
    min_net_worth: Optional[int] = None
    min_last_hits: Optional[int] = None
    patch: Optional[str] = None
    max_age_days: Optional[float] = None
    since_timestamp: Optional[int] = None

    @property
    def is_empty(self) -> bool:
        return not any(
            (
                self.result is not None,
                bool(self.lobby_type_ids),
                bool(self.game_mode_ids),
                bool(self.exclude_game_mode_ids),
                bool(self.hero_ids),
                self.min_duration_seconds is not None,
                self.max_duration_seconds is not None,
                self.min_kills is not None,
                self.max_deaths is not None,
                self.min_assists is not None,
                self.min_kda is not None,
                self.side is not None,
                self.exclude_abandons,
                self.party_mode is not None,
                self.max_score_diff is not None,
                self.min_gpm is not None,
                self.min_xpm is not None,
                self.min_net_worth is not None,
                self.min_last_hits is not None,
                self.patch is not None,
                self.max_age_days is not None,
                self.since_timestamp is not None,
            )
        )

    def describe(self, heroes_map: Optional[Dict[int, str]] = None) -> str:
        """Render a concise human-readable description of active filters."""
        parts: List[str] = []
        if self.result is not None:
            parts.append(f"result={self.result}")
        if self.side is not None:
            parts.append(f"side={self.side}")
        if self.lobby_type_ids:
            labels = [LOBBY_TYPES.get(i, str(i)) for i in self.lobby_type_ids]
            parts.append(f"lobby={','.join(labels)}")
        if self.game_mode_ids:
            labels = [GAME_MODES.get(i, str(i)) for i in self.game_mode_ids]
            parts.append(f"mode={','.join(labels)}")
        if self.exclude_game_mode_ids:
            labels = [GAME_MODES.get(i, str(i)) for i in self.exclude_game_mode_ids]
            parts.append(f"exclude_mode={','.join(labels)}")
        if self.hero_ids:
            hmap = heroes_map or {}
            labels = [hmap.get(i, str(i)) for i in self.hero_ids]
            parts.append(f"hero={','.join(labels)}")
        if self.min_duration_seconds is not None:
            parts.append(f"min_duration={self.min_duration_seconds / 60:g}m")
        if self.max_duration_seconds is not None:
            parts.append(f"max_duration={self.max_duration_seconds / 60:g}m")
        if self.min_kills is not None:
            parts.append(f"min_kills={self.min_kills}")
        if self.max_deaths is not None:
            parts.append(f"max_deaths={self.max_deaths}")
        if self.min_assists is not None:
            parts.append(f"min_assists={self.min_assists}")
        if self.min_kda is not None:
            parts.append(f"min_kda={self.min_kda:g}")
        if self.exclude_abandons:
            parts.append("exclude_abandons=true")
        if self.party_mode is not None:
            parts.append(f"party_mode={self.party_mode}")
        if self.max_score_diff is not None:
            parts.append(f"max_score_diff={self.max_score_diff}")
        if self.min_gpm is not None:
            parts.append(f"min_gpm={self.min_gpm}")
        if self.min_xpm is not None:
            parts.append(f"min_xpm={self.min_xpm}")
        if self.min_net_worth is not None:
            parts.append(f"min_net_worth={self.min_net_worth}")
        if self.min_last_hits is not None:
            parts.append(f"min_last_hits={self.min_last_hits}")
        if self.patch is not None:
            parts.append(f"patch={self.patch}")
        if self.max_age_days is not None:
            parts.append(f"max_age_days={self.max_age_days:g}")
        if self.since_timestamp is not None:
            dt = datetime.fromtimestamp(self.since_timestamp, tz=timezone.utc)
            parts.append(f"since={dt.strftime('%Y-%m-%d')}")
        return ", ".join(parts) if parts else "none"


def build_filter_config(
    *,
    result: Optional[str] = None,
    lobby_types: Iterable[str] = (),
    game_modes: Iterable[str] = (),
    exclude_game_modes: Iterable[str] = (),
    heroes: Iterable[str] = (),
    min_duration_minutes: Optional[float] = None,
    max_duration_minutes: Optional[float] = None,
    min_kills: Optional[int] = None,
    max_deaths: Optional[int] = None,
    min_assists: Optional[int] = None,
    min_kda: Optional[float] = None,
    side: Optional[str] = None,
    exclude_abandons: bool = False,
    party_mode: Optional[str] = None,
    max_score_diff: Optional[int] = None,
    min_gpm: Optional[int] = None,
    min_xpm: Optional[int] = None,
    min_net_worth: Optional[int] = None,
    min_last_hits: Optional[int] = None,
    patch: Optional[str] = None,
    max_age_days: Optional[float] = None,
    since: Optional[str] = None,
    heroes_map: Optional[Dict[int, str]] = None,
) -> ArchiveFilterConfig:
    """Validate and resolve raw CLI/API filter values into an ArchiveFilterConfig."""
    lobby_ids = tuple(
        dict.fromkeys(resolve_mapping_id(v, LOBBY_TYPES, "lobby type") for v in lobby_types)
    )
    mode_ids = tuple(
        dict.fromkeys(resolve_mapping_id(v, GAME_MODES, "game mode") for v in game_modes)
    )
    excl_mode_ids = tuple(
        dict.fromkeys(resolve_mapping_id(v, GAME_MODES, "game mode") for v in exclude_game_modes)
    )
    hero_list = list(heroes)
    hero_ids = (
        tuple(dict.fromkeys(resolve_hero_id(v, heroes_map or {}) for v in hero_list))
        if hero_list
        else ()
    )

    min_dur_sec = int(round(min_duration_minutes * 60)) if min_duration_minutes is not None else None
    max_dur_sec = int(round(max_duration_minutes * 60)) if max_duration_minutes is not None else None
    if min_dur_sec is not None and max_dur_sec is not None and min_dur_sec > max_dur_sec:
        raise ValueError("--min-duration cannot be greater than --max-duration.")

    since_ts = parse_since_date(since) if since is not None else None
    norm_patch = normalize_patch_string(patch) if patch is not None else None

    return ArchiveFilterConfig(
        result=result,
        lobby_type_ids=lobby_ids,
        game_mode_ids=mode_ids,
        exclude_game_mode_ids=excl_mode_ids,
        hero_ids=hero_ids,
        min_duration_seconds=min_dur_sec,
        max_duration_seconds=max_dur_sec,
        min_kills=min_kills,
        max_deaths=max_deaths,
        min_assists=min_assists,
        min_kda=min_kda,
        side=side,
        exclude_abandons=exclude_abandons,
        party_mode=party_mode,
        max_score_diff=max_score_diff,
        min_gpm=min_gpm,
        min_xpm=min_xpm,
        min_net_worth=min_net_worth,
        min_last_hits=min_last_hits,
        patch=norm_patch,
        max_age_days=max_age_days,
        since_timestamp=since_ts,
    )


def evaluate_summary_filters(
    summary: PlayerMatchSummary,
    config: ArchiveFilterConfig,
    *,
    now_timestamp: Optional[float] = None,
) -> FilterResult:
    """
    Stage 1 filter check using only PlayerMatchSummary data.
    Rejects non-matching matches before fetching extra details, parsing, or downloading.
    """
    if config.is_empty:
        return FilterResult(passed=True)

    reasons: List[str] = []
    now_ts = time.time() if now_timestamp is None else now_timestamp

    if config.result is not None:
        won = summary.player_won
        if won is None:
            reasons.append(f"result unknown (required {config.result})")
        elif config.result == "win" and not won:
            reasons.append("result=loss (required win)")
        elif config.result == "loss" and won:
            reasons.append("result=win (required loss)")

    if config.side is not None:
        is_rad = summary.is_radiant
        if is_rad is None:
            reasons.append(f"side unknown (required {config.side})")
        elif config.side == "radiant" and not is_rad:
            reasons.append("side=dire (required radiant)")
        elif config.side == "dire" and is_rad:
            reasons.append("side=radiant (required dire)")

    if config.hero_ids:
        if summary.hero_id is None or summary.hero_id not in config.hero_ids:
            reasons.append(f"hero_id={summary.hero_id} not in allowed list")

    if config.game_mode_ids and summary.game_mode_id is not None:
        if summary.game_mode_id not in config.game_mode_ids:
            mode_label = GAME_MODES.get(summary.game_mode_id, str(summary.game_mode_id))
            reasons.append(f"game_mode={mode_label} not in allowed list")

    if config.exclude_game_mode_ids and summary.game_mode_id is not None:
        if summary.game_mode_id in config.exclude_game_mode_ids:
            mode_label = GAME_MODES.get(summary.game_mode_id, str(summary.game_mode_id))
            reasons.append(f"game_mode={mode_label} is excluded")

    if config.lobby_type_ids and summary.lobby_type_id is not None:
        if summary.lobby_type_id not in config.lobby_type_ids:
            lobby_label = LOBBY_TYPES.get(summary.lobby_type_id, str(summary.lobby_type_id))
            reasons.append(f"lobby_type={lobby_label} not in allowed list")

    if config.min_duration_seconds is not None and summary.duration_seconds is not None:
        if summary.duration_seconds < config.min_duration_seconds:
            reasons.append(
                f"duration={summary.duration_seconds / 60:.1f}m < {config.min_duration_seconds / 60:g}m"
            )

    if config.max_duration_seconds is not None and summary.duration_seconds is not None:
        if summary.duration_seconds > config.max_duration_seconds:
            reasons.append(
                f"duration={summary.duration_seconds / 60:.1f}m > {config.max_duration_seconds / 60:g}m"
            )

    if config.min_kills is not None:
        if summary.kills is None or summary.kills < config.min_kills:
            reasons.append(f"kills={summary.kills} < {config.min_kills}")

    if config.max_deaths is not None:
        if summary.deaths is None or summary.deaths > config.max_deaths:
            reasons.append(f"deaths={summary.deaths} > {config.max_deaths}")

    if config.min_assists is not None:
        if summary.assists is None or summary.assists < config.min_assists:
            reasons.append(f"assists={summary.assists} < {config.min_assists}")

    if config.min_kda is not None:
        kda = summary.kda_ratio
        if kda is None or kda < config.min_kda:
            kda_str = f"{kda:.2f}" if kda is not None else "unknown"
            reasons.append(f"kda={kda_str} < {config.min_kda:g}")

    if config.exclude_abandons:
        if summary.leaver_status is not None and summary.leaver_status > 0:
            reasons.append(f"leaver_status={summary.leaver_status} (abandon excluded)")

    if config.party_mode is not None:
        ps = summary.party_size
        if ps is None:
            reasons.append(f"party_size unknown (required {config.party_mode})")
        elif config.party_mode == "solo" and ps != 1:
            reasons.append(f"party_size={ps} (required solo)")
        elif config.party_mode == "party" and ps < 2:
            reasons.append(f"party_size={ps} (required party)")

    if config.max_score_diff is not None:
        if summary.radiant_score is not None and summary.dire_score is not None:
            diff = abs(summary.radiant_score - summary.dire_score)
            if diff > config.max_score_diff:
                reasons.append(f"score_diff={diff} > {config.max_score_diff}")

    if config.max_age_days is not None:
        if summary.start_time is None:
            reasons.append(f"start_time unknown (required max_age_days={config.max_age_days:g})")
        else:
            age_days = max(0.0, (now_ts - summary.start_time) / 86400.0)
            if age_days > config.max_age_days:
                reasons.append(f"age={age_days:.1f}d > {config.max_age_days:g}d")

    if config.since_timestamp is not None:
        if summary.start_time is None or summary.start_time < config.since_timestamp:
            reasons.append(f"played before {datetime.fromtimestamp(config.since_timestamp, tz=timezone.utc).strftime('%Y-%m-%d')}")

    return FilterResult(passed=not reasons, reasons=tuple(reasons))


def _find_player_score(summary: PlayerMatchSummary, match: MatchDetails) -> Optional[PlayerScore]:
    if summary.player_slot is None:
        return None
    for player in match.players:
        if player.slot == summary.player_slot:
            return player
    return None


def evaluate_match_filters(
    summary: PlayerMatchSummary,
    match: MatchDetails,
    config: ArchiveFilterConfig,
) -> FilterResult:
    """
    Stage 2 filter check using full MatchDetails (mode/lobby/duration fallbacks,
    patch, score diff, and player GPM/XPM/net worth/last hits).
    """
    if config.is_empty:
        return FilterResult(passed=True)

    reasons: List[str] = []

    if config.game_mode_ids and summary.game_mode_id is None:
        if match.game_mode_id is None or match.game_mode_id not in config.game_mode_ids:
            label = GAME_MODES.get(match.game_mode_id or -1, str(match.game_mode_id))
            reasons.append(f"game_mode={label} not in allowed list")

    if config.exclude_game_mode_ids and summary.game_mode_id is None:
        if match.game_mode_id is not None and match.game_mode_id in config.exclude_game_mode_ids:
            label = GAME_MODES.get(match.game_mode_id, str(match.game_mode_id))
            reasons.append(f"game_mode={label} is excluded")

    if config.lobby_type_ids and summary.lobby_type_id is None:
        if match.lobby_type_id is None or match.lobby_type_id not in config.lobby_type_ids:
            label = LOBBY_TYPES.get(match.lobby_type_id or -1, str(match.lobby_type_id))
            reasons.append(f"lobby_type={label} not in allowed list")

    if config.min_duration_seconds is not None and summary.duration_seconds is None:
        if match.duration_seconds < config.min_duration_seconds:
            reasons.append(
                f"duration={match.duration_seconds / 60:.1f}m < {config.min_duration_seconds / 60:g}m"
            )

    if config.max_duration_seconds is not None and summary.duration_seconds is None:
        if match.duration_seconds > config.max_duration_seconds:
            reasons.append(
                f"duration={match.duration_seconds / 60:.1f}m > {config.max_duration_seconds / 60:g}m"
            )

    if config.max_score_diff is not None and (
        summary.radiant_score is None or summary.dire_score is None
    ):
        if match.radiant_score is None or match.dire_score is None:
            reasons.append(f"score_diff unknown (required <= {config.max_score_diff})")
        else:
            diff = abs(match.radiant_score - match.dire_score)
            if diff > config.max_score_diff:
                reasons.append(f"score_diff={diff} > {config.max_score_diff}")

    if config.patch is not None:
        actual = normalize_patch_string(match.patch_name or "")
        if not actual or actual != config.patch:
            reasons.append(f"patch={match.patch_name or 'unknown'} (required {config.patch})")

    needs_player = any(
        (
            config.min_gpm is not None,
            config.min_xpm is not None,
            config.min_net_worth is not None,
            config.min_last_hits is not None,
        )
    )
    if needs_player:
        player = _find_player_score(summary, match)
        if player is None:
            reasons.append("player scoreboard stats unavailable for performance filter")
        else:
            if config.min_gpm is not None and player.gpm < config.min_gpm:
                reasons.append(f"gpm={player.gpm} < {config.min_gpm}")
            if config.min_xpm is not None and player.xpm < config.min_xpm:
                reasons.append(f"xpm={player.xpm} < {config.min_xpm}")
            if config.min_net_worth is not None and player.net_worth < config.min_net_worth:
                reasons.append(f"net_worth={player.net_worth} < {config.min_net_worth}")
            if config.min_last_hits is not None and player.last_hits < config.min_last_hits:
                reasons.append(f"last_hits={player.last_hits} < {config.min_last_hits}")

    return FilterResult(passed=not reasons, reasons=tuple(reasons))


def evaluate_archive_filters(
    summary: PlayerMatchSummary,
    match: Optional[MatchDetails],
    config: ArchiveFilterConfig,
    *,
    now_timestamp: Optional[float] = None,
) -> FilterResult:
    """Run both Stage 1 (summary) and Stage 2 (full match) filter checks."""
    stage1 = evaluate_summary_filters(summary, config, now_timestamp=now_timestamp)
    if not stage1.passed or match is None:
        return stage1
    return evaluate_match_filters(summary, match, config)
