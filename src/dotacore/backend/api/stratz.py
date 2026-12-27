"""Stratz GraphQL API provider implementation."""

from __future__ import annotations

from collections import Counter
import json
from pathlib import Path
import time
from typing import Any, Callable, Optional
import requests

from ..config import (
    OPENDOTA_BASE_URL,
    PARSE_POLL_INTERVAL_SECONDS,
    PARSE_POLL_TIMEOUT_SECONDS,
    REQUEST_TIMEOUT_SECONDS,
    STRATZ_CACHE_FILENAME,
    STRATZ_GRAPHQL_URL,
    resolve_default_cache_dir,
)
from ..exceptions import (
    AuthenticationError,
    MatchNotFoundError,
    NetworkError,
    ParseTimeoutError,
    ProfileNotFoundError,
    RateLimitExceededError,
    ReplayNotAvailableError,
)
from ..models import MatchDetails, PlayerMatchSummary, PlayerScore, ReplaySource
from .base import DotaAPIProvider

_STRATZ_GAME_MODE_TO_ID: dict[str, int] = {
    "ALL_PICK": 1,
    "CAPTAINS_MODE": 2,
    "RANDOM_DRAFT": 3,
    "SINGLE_DRAFT": 4,
    "ALL_RANDOM": 5,
    "LEAST_PLAYED": 12,
    "CAPTAINS_DRAFT": 16,
    "ABILITY_DRAFT": 18,
    "ALL_RANDOM_DEATH_MATCH": 20,
    "SOLO_MID": 21,
    "ALL_PICK_RANKED": 22,
    "TURBO": 23,
}

_STRATZ_LOBBY_TYPE_TO_ID: dict[str, int] = {
    "UNRANKED": 0,
    "PRACTICE": 1,
    "TOURNAMENT": 2,
    "COOP_VS_BOTS": 4,
    "RANKED": 7,
    "SOLO_MID": 8,
    "BATTLE_CUP": 12,
}

_STRATZ_LEAVER_STATUS_TO_ID: dict[str, int] = {
    "NONE": 0,
    "DISCONNECTED": 1,
    "DISCONNECTED_TOO_LONG": 2,
    "ABANDONED": 3,
    "AFK": 4,
    "NEVER_CONNECTED": 5,
    "NEVER_CONNECTED_TOO_LONG": 6,
    "FAILED_TO_READY_UP": 7,
    "DECLINED_READY_UP": 8,
}

_MATCH_FIELDS_GQL = """
  id
  startDateTime
  durationSeconds
  didRadiantWin
  radiantKills
  direKills
  gameMode
  lobbyType
  clusterId
  replaySalt
  gameVersionId
  parsedDateTime
  didRequestDownload
  players {
    steamAccountId
    steamAccount { name }
    playerSlot
    isRadiant
    heroId
    level
    kills
    deaths
    assists
    numLastHits
    numDenies
    networth
    goldPerMinute
    experiencePerMinute
    item0Id
    item1Id
    item2Id
    item3Id
    item4Id
    item5Id
    neutral0Id
    leaverStatus
    partyId
  }
"""

_MATCH_QUERY = f"""
query MatchDetails($id: Long!) {{
  match(id: $id) {{
{_MATCH_FIELDS_GQL}
  }}
}}
"""

_PLAYER_MATCHES_QUERY = f"""
query PlayerMatches($accountId: Long!, $take: Int!, $skip: Int!) {{
  player(steamAccountId: $accountId) {{
    steamAccountId
    matches(request: {{ take: $take, skip: $skip }}) {{
{_MATCH_FIELDS_GQL}
    }}
  }}
}}
"""

_CONSTANTS_QUERY = """
query Constants {
  constants {
    gameVersions { id name }
    heroes { id displayName }
    items { id displayName }
  }
}
"""

_RETRY_DOWNLOAD_MUTATION = """
mutation RetryMatchDownload($matchId: Long!) {
  retryMatchDownload(matchId: $matchId)
}
"""

_PARSE_STATUS_QUERY = """
query MatchParseStatus($id: Long!) {
  match(id: $id) {
    id
    parsedDateTime
    clusterId
    replaySalt
  }
}
"""


class StratzClient(DotaAPIProvider):
    """GraphQL client interacting with the Stratz API."""

    provider_id = "stratz"
    display_name = "Stratz"
    api_key_name = "stratz_api_key"
    env_var_name = "STRATZ_API_KEY"
    alternate_provider_id = "opendota"

    def __init__(
        self,
        api_key: Optional[str] = None,
        *,
        opendota_key_provider: Optional[Callable[[], Optional[str]]] = None,
    ):
        super().__init__(api_key=api_key)
        self._opendota_key_provider = opendota_key_provider
        self._heroes_cache: dict[int, str] = {}
        self._items_cache: dict[int, str] = {}
        self._game_versions_cache: dict[int, str] = {}
        self._constants_loaded = False
        self._cache_file = resolve_default_cache_dir() / STRATZ_CACHE_FILENAME

    def _ensure_api_key(self) -> str:
        if not self.api_key:
            raise AuthenticationError(
                "Stratz API key is not configured.",
                hint=self.build_error_tip(),
            )
        return self.api_key

    def _graphql(self, query: str, variables: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        token = self._ensure_api_key()
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        try:
            response = self.session.post(
                STRATZ_GRAPHQL_URL,
                headers=headers,
                json={"query": query, "variables": variables or {}},
                timeout=REQUEST_TIMEOUT_SECONDS,
            )
        except (requests.ConnectionError, requests.Timeout) as exc:
            raise NetworkError(
                f"Could not reach Stratz GraphQL servers: {exc}",
                hint=self.build_error_tip(include_key_tip=False),
            ) from exc

        if response.status_code in (401, 403):
            raise AuthenticationError(
                f"Stratz API authentication failed (HTTP {response.status_code}).",
                hint=self.build_error_tip(),
            )
        if response.status_code == 429:
            reset = response.headers.get("ratelimit-reset") or response.headers.get("Retry-After")
            wait_note = f" Retry after ~{reset}s." if reset else ""
            raise RateLimitExceededError(
                f"Stratz API rate limit reached.{wait_note}",
                hint=self.build_error_tip(),
            )
        if not response.ok:
            raise NetworkError(
                f"Stratz returned unexpected HTTP status {response.status_code}.",
                hint=self.build_error_tip(include_key_tip=False),
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise NetworkError(
                f"Stratz returned invalid JSON: {exc}",
                hint=self.build_error_tip(include_key_tip=False),
            ) from exc

        if isinstance(payload, dict) and payload.get("errors"):
            first = payload["errors"][0]
            message = first.get("message", str(first)) if isinstance(first, dict) else str(first)
            lowered = message.lower()
            if any(tok in lowered for tok in ("unauthorized", "forbidden", "token", "auth")):
                raise AuthenticationError(
                    f"Stratz API error: {message}",
                    hint=self.build_error_tip(),
                )
            if "rate" in lowered and "limit" in lowered:
                raise RateLimitExceededError(
                    f"Stratz API rate limit error: {message}",
                    hint=self.build_error_tip(),
                )
            raise NetworkError(
                f"Stratz GraphQL error: {message}",
                hint=self.build_error_tip(include_key_tip=False),
            )

        data = payload.get("data") if isinstance(payload, dict) else None
        return data if isinstance(data, dict) else {}

    def _load_all_constants(self) -> None:
        if self._constants_loaded:
            return

        if self._cache_file.exists():
            try:
                data = json.loads(self._cache_file.read_text(encoding="utf-8"))
                self._heroes_cache = {int(k): v for k, v in data.get("heroes", {}).items()}
                self._items_cache = {int(k): v for k, v in data.get("items", {}).items()}
                self._game_versions_cache = {
                    int(k): v for k, v in data.get("game_versions", {}).items()
                }
                self._constants_loaded = True
                return
            except Exception:
                pass

        data = self._graphql(_CONSTANTS_QUERY)
        constants = data.get("constants") or {}
        if isinstance(constants, dict):
            heroes = constants.get("heroes") or []
            items = constants.get("items") or []
            game_versions = constants.get("gameVersions") or []
            self._heroes_cache = {
                int(h["id"]): str(h.get("displayName") or h["id"])
                for h in heroes
                if isinstance(h, dict) and h.get("id") is not None
            }
            self._items_cache = {
                int(i["id"]): str(i.get("displayName") or i["id"])
                for i in items
                if isinstance(i, dict) and i.get("id") is not None
            }
            self._game_versions_cache = {
                int(gv["id"]): str(gv.get("name") or gv["id"])
                for gv in game_versions
                if isinstance(gv, dict) and gv.get("id") is not None
            }
            try:
                self._cache_file.parent.mkdir(parents=True, exist_ok=True)
                self._cache_file.write_text(
                    json.dumps(
                        {
                            "heroes": self._heroes_cache,
                            "items": self._items_cache,
                            "game_versions": self._game_versions_cache,
                        }
                    ),
                    encoding="utf-8",
                )
            except OSError:
                pass
            self._constants_loaded = True

    def load_patch_constants(self) -> dict[int, str]:
        try:
            self._load_all_constants()
        except (AuthenticationError, RateLimitExceededError, NetworkError):
            pass
        return self._game_versions_cache

    def resolve_patch_name(self, patch_id: Optional[int]) -> Optional[str]:
        if patch_id is None:
            return None
        return self.load_patch_constants().get(patch_id)

    def load_game_constants(self) -> tuple[dict[int, str], dict[int, str]]:
        try:
            self._load_all_constants()
        except (AuthenticationError, RateLimitExceededError, NetworkError):
            pass
        return self._heroes_cache, self._items_cache

    @staticmethod
    def _sum_team_kills(raw_kills: Any, raw_players: list[dict[str, Any]], *, radiant: bool) -> Optional[int]:
        if isinstance(raw_kills, list) and raw_kills:
            return sum(int(x) for x in raw_kills if isinstance(x, (int, float)))
        if raw_players:
            return sum(
                int(p.get("kills") or 0)
                for p in raw_players
                if isinstance(p, dict) and bool(p.get("isRadiant", (p.get("playerSlot") or 0) < 128)) is radiant
            )
        return None

    def _parse_players(self, raw_players: list[Any]) -> list[PlayerScore]:
        if not raw_players or not isinstance(raw_players, list):
            return []

        heroes_map, items_map = self.load_game_constants()
        players: list[PlayerScore] = []

        for p in raw_players:
            if not isinstance(p, dict):
                continue

            slot = int(p.get("playerSlot") or 0)
            is_radiant = bool(p["isRadiant"]) if p.get("isRadiant") is not None else slot < 128
            steam_account = p.get("steamAccount") or {}
            name = (
                steam_account.get("name")
                if isinstance(steam_account, dict)
                else None
            ) or "Anonymous"
            hero_id = int(p.get("heroId") or 0)
            hero_name = heroes_map.get(hero_id, f"Hero {hero_id}")

            item_list: list[str] = []
            for idx in range(6):
                item_id = p.get(f"item{idx}Id")
                if item_id and int(item_id) in items_map:
                    item_list.append(items_map[int(item_id)])

            neutral_id = p.get("neutral0Id")
            neutral_item = (
                items_map.get(int(neutral_id))
                if neutral_id and int(neutral_id) in items_map
                else None
            )

            players.append(PlayerScore(
                slot=slot,
                name=name,
                hero_name=hero_name,
                level=int(p.get("level") or 1),
                kills=int(p.get("kills") or 0),
                deaths=int(p.get("deaths") or 0),
                assists=int(p.get("assists") or 0),
                last_hits=int(p.get("numLastHits") or 0),
                denies=int(p.get("numDenies") or 0),
                net_worth=int(p.get("networth") or 0),
                gpm=int(p.get("goldPerMinute") or 0),
                xpm=int(p.get("experiencePerMinute") or 0),
                items=item_list,
                neutral_item=neutral_item,
                is_radiant=is_radiant,
            ))

        return players

    def _build_match_details(self, payload: dict[str, Any]) -> MatchDetails:
        match_id = int(payload["id"])
        raw_players = payload.get("players") or []
        game_mode_raw = payload.get("gameMode")
        lobby_type_raw = payload.get("lobbyType")
        patch_id = payload.get("gameVersionId")
        patch_name = self.resolve_patch_name(int(patch_id)) if patch_id is not None else None

        return MatchDetails(
            match_id=match_id,
            duration_seconds=int(payload.get("durationSeconds") or 0),
            radiant_win=payload.get("didRadiantWin"),
            radiant_score=self._sum_team_kills(payload.get("radiantKills"), raw_players, radiant=True),
            dire_score=self._sum_team_kills(payload.get("direKills"), raw_players, radiant=False),
            start_time=payload.get("startDateTime"),
            game_mode_id=_STRATZ_GAME_MODE_TO_ID.get(str(game_mode_raw)) if game_mode_raw else None,
            lobby_type_id=_STRATZ_LOBBY_TYPE_TO_ID.get(str(lobby_type_raw)) if lobby_type_raw else None,
            cluster=payload.get("clusterId"),
            replay_salt=payload.get("replaySalt"),
            direct_replay_url=None,
            patch_id=int(patch_id) if patch_id is not None else None,
            patch_name=patch_name,
            players=self._parse_players(raw_players),
        )

    def fetch_match(self, match_id: int) -> MatchDetails:
        if match_id in self._match_cache:
            return self._match_cache[match_id]

        data = self._graphql(_MATCH_QUERY, {"id": match_id})
        payload = data.get("match")
        if not payload or not isinstance(payload, dict) or payload.get("durationSeconds") is None:
            raise MatchNotFoundError(
                f"Match ID {match_id} was not found on Stratz.",
                hint=self.build_error_tip(include_key_tip=False),
            )

        match = self._build_match_details(payload)
        self._match_cache[match_id] = match
        return match

    def fetch_player_matches(
        self,
        account_id: int,
        limit: int = 10,
        offset: int = 0,
    ) -> list[PlayerMatchSummary]:
        data = self._graphql(
            _PLAYER_MATCHES_QUERY,
            {"accountId": account_id, "take": limit, "skip": offset},
        )
        player_data = data.get("player")
        if not player_data or not isinstance(player_data, dict):
            raise ProfileNotFoundError(
                f"Player profile ID {account_id} was not found on Stratz.",
                hint=self.build_error_tip(include_key_tip=False),
            )

        raw_matches = player_data.get("matches") or []
        if not isinstance(raw_matches, list):
            return []

        summaries: list[PlayerMatchSummary] = []
        for item in raw_matches:
            if not isinstance(item, dict) or item.get("id") is None:
                continue

            match_id = int(item["id"])
            raw_players = item.get("players") or []
            target_player = next(
                (
                    p
                    for p in raw_players
                    if isinstance(p, dict) and p.get("steamAccountId") == account_id
                ),
                None,
            )

            # Compute party size from matching non-null partyId values across players.
            party_size: Optional[int] = None
            if isinstance(target_player, dict) and target_player.get("partyId") is not None:
                party_counts = Counter(
                    p.get("partyId")
                    for p in raw_players
                    if isinstance(p, dict) and p.get("partyId") is not None
                )
                party_size = party_counts.get(target_player["partyId"])

            try:
                self._match_cache[match_id] = self._build_match_details(item)
            except Exception:
                pass

            game_mode_raw = item.get("gameMode")
            lobby_type_raw = item.get("lobbyType")
            leaver_raw = target_player.get("leaverStatus") if isinstance(target_player, dict) else None

            summaries.append(PlayerMatchSummary(
                match_id=match_id,
                start_time=item.get("startDateTime"),
                radiant_win=item.get("didRadiantWin"),
                radiant_score=self._sum_team_kills(item.get("radiantKills"), raw_players, radiant=True),
                dire_score=self._sum_team_kills(item.get("direKills"), raw_players, radiant=False),
                player_slot=target_player.get("playerSlot") if isinstance(target_player, dict) else None,
                kills=target_player.get("kills") if isinstance(target_player, dict) else None,
                deaths=target_player.get("deaths") if isinstance(target_player, dict) else None,
                assists=target_player.get("assists") if isinstance(target_player, dict) else None,
                hero_id=target_player.get("heroId") if isinstance(target_player, dict) else None,
                duration_seconds=item.get("durationSeconds"),
                game_mode_id=_STRATZ_GAME_MODE_TO_ID.get(str(game_mode_raw)) if game_mode_raw else None,
                lobby_type_id=_STRATZ_LOBBY_TYPE_TO_ID.get(str(lobby_type_raw)) if lobby_type_raw else None,
                party_size=party_size,
                leaver_status=_STRATZ_LEAVER_STATUS_TO_ID.get(str(leaver_raw)) if leaver_raw else None,
            ))

        return summaries

    def _query_opendota_replays(
        self,
        match_id: int,
        *,
        api_key: Optional[str] = None,
    ) -> tuple[Optional[str], Optional[int], Optional[int], Optional[str]]:
        """
        Query OpenDota `/matches/{id}` for replay coordinates/URL.

        Returns `(direct_url, cluster, salt, error_reason)`.
        OpenDota removed `/replays`, so `/matches/{id}` is the live source.
        """
        url = f"{OPENDOTA_BASE_URL.rstrip('/')}/matches/{match_id}"
        params: dict[str, Any] = {}
        if api_key:
            params["api_key"] = api_key
        try:
            response = self.session.get(url, params=params, timeout=REQUEST_TIMEOUT_SECONDS)
        except requests.RequestException as exc:
            return None, None, None, f"request error: {exc}"

        if not response.ok:
            return None, None, None, f"HTTP {response.status_code}"

        try:
            data = response.json()
        except ValueError:
            return None, None, None, "invalid JSON response"

        if isinstance(data, dict):
            direct_url = data.get("replay_url")
            cluster = data.get("cluster")
            salt = data.get("replay_salt")
            parsed_cluster = int(cluster) if cluster is not None else None
            parsed_salt = int(salt) if salt is not None else None
            if direct_url or (parsed_cluster is not None and parsed_salt is not None):
                return (
                    str(direct_url) if direct_url else None,
                    parsed_cluster,
                    parsed_salt,
                    None,
                )
        return None, None, None, "no replay coordinates returned"

    @staticmethod
    def _build_replay_source_from_opendota(
        match_id: int,
        direct_url: Optional[str],
        cluster: Optional[int],
        salt: Optional[int],
        note: str,
    ) -> ReplaySource:
        url = direct_url or f"http://replay{cluster}.valve.net/570/{match_id}_{salt}.dem.bz2"
        return ReplaySource(
            match_id=match_id,
            url=url,
            cluster=cluster,
            replay_salt=salt,
            note=note,
        )

    def resolve_replay_source(
        self,
        match: MatchDetails,
        on_info: Optional[Callable[[str], None]] = None,
    ) -> Optional[ReplaySource]:
        """
        Resolve Valve replay URL from Stratz coordinates, falling back to OpenDota's
        `/matches/{id}` endpoint ONLY for missing replay coordinates:
          1. Try OpenDota public API without an API key.
          2. If that fails and a stored `opendota_api_key` exists, retry with it.
          3. Always notify the caller which option was used.
        """
        if match.direct_replay_url:
            return ReplaySource(
                match_id=match.match_id,
                url=match.direct_replay_url,
                cluster=match.cluster,
                replay_salt=match.replay_salt,
                note="Resolved replay URL directly from Stratz.",
            )

        if match.cluster is not None and match.replay_salt is not None:
            valve_url = f"http://replay{match.cluster}.valve.net/570/{match.match_id}_{match.replay_salt}.dem.bz2"
            return ReplaySource(
                match_id=match.match_id,
                url=valve_url,
                cluster=match.cluster,
                replay_salt=match.replay_salt,
                note="Resolved replay coordinates from Stratz.",
            )

        def emit(msg: str) -> None:
            if on_info is not None:
                on_info(msg)

        emit(
            "Stratz did not provide replay coordinates; querying OpenDota public /matches API (without API key)..."
        )
        direct_url, cluster, salt, err = self._query_opendota_replays(match.match_id, api_key=None)
        if direct_url or (cluster is not None and salt is not None):
            note = "Resolved replay coordinates via OpenDota public API (without API key)."
            emit(note)
            return self._build_replay_source_from_opendota(
                match.match_id, direct_url, cluster, salt, note
            )

        stored_od_key = self._opendota_key_provider() if self._opendota_key_provider else None
        if stored_od_key:
            emit(
                f"OpenDota public API failed ({err}); retrying with stored OpenDota API key..."
            )
            direct_url, cluster, salt, key_err = self._query_opendota_replays(
                match.match_id,
                api_key=stored_od_key,
            )
            if direct_url or (cluster is not None and salt is not None):
                note = "Resolved replay coordinates via OpenDota API (using stored API key)."
                emit(note)
                return self._build_replay_source_from_opendota(
                    match.match_id, direct_url, cluster, salt, note
                )
            emit(
                f"OpenDota API (with stored API key) did not return replay coordinates ({key_err})."
            )
            return None

        emit(
            f"OpenDota public API did not return replay coordinates ({err}), and no stored "
            "OpenDota API key is available. Tip: set one with "
            "`dotacore credentials set opendota_api_key` or switch provider with "
            "`dotacore config set api.provider opendota`."
        )
        return None

    def trigger_parse_job(self, match_id: int) -> str:
        """Request Stratz to retry downloading/parsing a match replay."""
        data = self._graphql(_RETRY_DOWNLOAD_MUTATION, {"matchId": match_id})
        ok = data.get("retryMatchDownload")
        if not ok:
            raise ReplayNotAvailableError(
                f"Stratz could not enqueue a replay download/parse request for match {match_id}.",
                hint=self.build_error_tip(include_key_tip=False),
            )
        return str(match_id)

    def wait_for_parse(
        self,
        job_id: str,
        timeout: int = PARSE_POLL_TIMEOUT_SECONDS,
        tick_callback: Optional[Callable[[int], None]] = None,
    ) -> bool:
        """Poll Stratz until `parsedDateTime` or `replaySalt` is populated."""
        try:
            match_id = int(job_id)
        except ValueError as exc:
            raise ReplayNotAvailableError(f"Invalid Stratz parse job ID: {job_id}") from exc

        start_time = time.time()
        while (time.time() - start_time) < timeout:
            elapsed = int(time.time() - start_time)
            if tick_callback:
                tick_callback(elapsed)

            try:
                data = self._graphql(_PARSE_STATUS_QUERY, {"id": match_id})
                match_data = data.get("match") or {}
                if isinstance(match_data, dict) and (
                    match_data.get("parsedDateTime") is not None
                    or match_data.get("replaySalt") is not None
                ):
                    self._match_cache.pop(match_id, None)
                    return True
            except (AuthenticationError, RateLimitExceededError):
                raise
            except NetworkError:
                pass

            time.sleep(PARSE_POLL_INTERVAL_SECONDS)

        raise ParseTimeoutError(
            "The match parsing request timed out on Stratz.",
            hint=self.build_error_tip(include_key_tip=False),
        )
