"""Abstract base class for pluggable Dota 2 match data API providers."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Callable, Optional
import requests

from ..config import DEFAULT_USER_AGENT, PARSE_POLL_TIMEOUT_SECONDS
from ..models import MatchDetails, PlayerMatchSummary, ReplaySource


class DotaAPIProvider(ABC):
    """Contract implemented by all Dota 2 API providers (OpenDota, Stratz, etc.)."""

    provider_id: str
    display_name: str
    api_key_name: str
    env_var_name: str
    alternate_provider_id: str

    def __init__(self, api_key: Optional[str] = None):
        self.api_key = api_key
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": DEFAULT_USER_AGENT,
            "Accept": "application/json",
        })
        self._match_cache: dict[int, MatchDetails] = {}

    def build_error_tip(
        self,
        *,
        include_key_tip: bool = True,
        include_provider_tip: bool = True,
    ) -> str:
        """Build an actionable tip to update the API key or switch providers."""
        actions: list[str] = []
        if include_key_tip:
            actions.append(
                f"update your key: python dotacore.py credentials set {self.api_key_name}"
            )
        if include_provider_tip:
            actions.append(
                f"switch provider: python dotacore.py config set api.provider {self.alternate_provider_id}"
            )
        if not actions:
            return ""
        return f"Tip: {' or '.join(actions)}."

    @abstractmethod
    def load_patch_constants(self) -> dict[int, str]:
        """Fetch or load patch/game-version ID-to-name mappings."""

    @abstractmethod
    def resolve_patch_name(self, patch_id: Optional[int]) -> Optional[str]:
        """Resolve a provider patch/game-version ID to a display version string."""

    @abstractmethod
    def load_game_constants(self) -> tuple[dict[int, str], dict[int, str]]:
        """Load hero and item ID-to-name mappings from cache or provider API."""

    @abstractmethod
    def fetch_match(self, match_id: int) -> MatchDetails:
        """Fetch match overview metadata and 10-player scoreboard."""

    @abstractmethod
    def fetch_player_matches(
        self,
        account_id: int,
        limit: int = 10,
        offset: int = 0,
    ) -> list[PlayerMatchSummary]:
        """Fetch paginated recent matches for a player by 32-bit account ID."""

    @abstractmethod
    def resolve_replay_source(
        self,
        match: MatchDetails,
        on_info: Optional[Callable[[str], None]] = None,
    ) -> Optional[ReplaySource]:
        """Determine direct Valve CDN replay coordinates and URL."""

    @abstractmethod
    def trigger_parse_job(self, match_id: int) -> str:
        """Request an on-demand parse/download job from the provider."""

    @abstractmethod
    def wait_for_parse(
        self,
        job_id: str,
        timeout: int = PARSE_POLL_TIMEOUT_SECONDS,
        tick_callback: Optional[Callable[[int], None]] = None,
    ) -> bool:
        """Poll a parse/download job until completion or timeout."""

    def check_valve_replay_status(self, url: str) -> tuple[bool, Optional[int]]:
        """
        Verify whether Valve's replay CDN currently hosts the file.
        Shared across providers because Valve's CDN is provider-agnostic.
        """
        try:
            resp = self.session.head(url, timeout=12, allow_redirects=True)
            if resp.status_code == 200:
                length = resp.headers.get("Content-Length")
                size = int(length) if length and length.isdigit() else None
                return True, size
            return False, None
        except requests.RequestException:
            return True, None
