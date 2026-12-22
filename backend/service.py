from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Optional

from .api import OpenDotaClient
from .capabilities import (
    CapabilityInfo,
    capability,
    export_manifest,
    probe_dota_installation,
    probe_zstd_support,
    resolve_capabilities,
)
from .config import DEFAULT_REPLAY_DIR
from .downloader import Downloader
from .game_finder import DotaGameFinder
from .models import MatchDetails, PlayerMatchSummary, ReplaySource


class DotaCoreService:
    """
    Headless backend service providing full access to match lookup,
    OpenDota API parsing, streaming downloads, decompression, and Dota 2 integration.
    """

    def __init__(self, api_key: Optional[str] = None):
        self.api = OpenDotaClient(api_key=api_key)
        self.downloader = Downloader()
        self.default_output_dir = DEFAULT_REPLAY_DIR

    @capability(
        "matches.fetch",
        name="Fetch Match Details",
        domain="matches",
        description="Retrieve match overview metadata and 10-player scoreboards from OpenDota.",
    )
    def fetch_match(self, match_id: int) -> MatchDetails:
        """Fetch match metadata and scoreboard from OpenDota."""
        return self.api.fetch_match(match_id)

    @capability(
        "players.history",
        name="Player Match History",
        domain="players",
        description="Look up paginated recent matches for a player by account ID with score enrichment.",
        required_ui_hooks=("display_profile_matches", "prompt_profile_match_selection"),
    )
    def fetch_player_matches(
        self,
        account_id: int,
        limit: int = 10,
        offset: int = 0,
    ) -> list[PlayerMatchSummary]:
        """Fetch recent matches played by a player using their account ID."""
        return self.api.fetch_player_matches(account_id, limit=limit, offset=offset)

    @capability(
        "replays.resolve",
        name="Resolve & Check Replay Source",
        domain="replays",
        description="Resolve Valve CDN replay coordinates and verify whether the archive is still hosted.",
    )
    def resolve_replay_source(self, match: MatchDetails) -> Optional[ReplaySource]:
        """Determine direct Valve replay download coordinates and URL."""
        return self.api.resolve_replay_source(match)

    @capability("replays.resolve")
    def check_valve_replay_status(self, url: str) -> tuple[bool, Optional[int]]:
        """Verify whether Valve replay CDN currently hosts the file."""
        return self.api.check_valve_replay_status(url)

    @capability(
        "replays.parse",
        name="OpenDota Match Parsing",
        domain="replays",
        description="Enqueue an on-demand OpenDota parse job and poll until completion or timeout.",
    )
    def trigger_parse_job(self, match_id: int) -> str:
        """Enqueue an on-demand match parse job with OpenDota."""
        return self.api.trigger_parse_job(match_id)

    @capability("replays.parse")
    def wait_for_parse(
        self,
        job_id: str,
        timeout: int = 180,
        tick_callback: Optional[Callable[[int], None]] = None,
    ) -> bool:
        """Poll parse job until completion or timeout."""
        return self.api.wait_for_parse(job_id, timeout=timeout, tick_callback=tick_callback)

    @capability(
        "replays.download",
        name="Download Replay Archive",
        domain="replays",
        description="Stream replay archives over HTTP with progress, speed, and ETA callbacks.",
    )
    def download_replay(
        self,
        url: str,
        dest_path: Path,
        progress_cb: Optional[Callable[[int, Optional[int], float, Optional[float]], None]] = None,
    ) -> Path:
        """Download replay archive over HTTP with progress reporting."""
        return self.downloader.download(url=url, dest_path=dest_path, progress_cb=progress_cb)

    @capability(
        "replays.decompress",
        name="Detect & Decompress Replay",
        domain="replays",
        description="Detect archive compression via magic bytes and decompress into a playable Source 2 .dem file.",
        runtime_note=(
            "Zstandard (zstd) decompression requires Python 3.14+ or the 'zstandard' package; "
            "bz2, gzip, and uncompressed demos work without it."
        ),
        probe=probe_zstd_support,
    )
    def decompress_replay(
        self,
        archive_file: Path,
        output_file: Optional[Path] = None,
        delete_archive: bool = False,
        progress_cb: Optional[Callable[[int, int], None]] = None,
    ) -> Path:
        """Decompress replay archive into playable Source 2 .dem file."""
        return self.downloader.decompress(
            archive_file=archive_file,
            output_file=output_file,
            delete_archive=delete_archive,
            progress_cb=progress_cb,
        )

    @capability("replays.decompress")
    def detect_format(self, archive_file: Path) -> str:
        """Detect archive compression format by inspecting magic bytes."""
        return self.downloader.detect_format(archive_file)

    @capability(
        "replays.inspect",
        name="Inspect Demo Header",
        domain="replays",
        description="Parse Source 2 .dem binary headers to extract server build, engine build, and network protocol.",
    )
    def inspect_demo_header(self, dem_path: Path) -> dict[str, Any]:
        """Inspect Source 2 demo binary headers for engine and server build tags."""
        return self.downloader.inspect_demo_header(dem_path)

    @capability(
        "game.find",
        name="Locate Dota 2 Installation",
        domain="game",
        description="Discover local Dota 2 installations and target replays directory across Windows, Linux, and macOS.",
        runtime_note="Searches local Steam library folders on Windows, Linux, and macOS.",
    )
    def find_game_installation(self) -> Optional[Path]:
        """Discover local Dota 2 installation path."""
        return DotaGameFinder.find_installation()

    @capability("game.find")
    def get_game_replays_directory(self, dota_path: Path) -> Path:
        """Get target game replays directory."""
        return DotaGameFinder.get_replays_directory(dota_path)

    @capability(
        "game.compatibility",
        name="Check Replay Compatibility",
        domain="game",
        description="Read local client version metadata from steam.inf and evaluate replay playback compatibility.",
        runtime_note="Requires a local Dota 2 installation containing game/dota/steam.inf.",
        probe=probe_dota_installation,
    )
    def read_steam_inf(self, dota_path: Path) -> dict[str, str]:
        """Read client version information from steam.inf."""
        return DotaGameFinder.read_steam_inf(dota_path)

    @capability("game.compatibility")
    def check_game_compatibility(
        self,
        replay_version_tag: Optional[str],
        replay_patch: Optional[str],
        installed_info: dict[str, str],
    ) -> tuple[bool, Optional[str]]:
        """Evaluate compatibility between replay file and installed client."""
        return DotaGameFinder.check_compatibility(
            replay_version_tag=replay_version_tag,
            replay_patch=replay_patch,
            installed_info=installed_info,
        )

    @capability(
        "game.copy_replay",
        name="Copy Replay to Dota 2",
        domain="game",
        description="Copy a replay file into the local Dota 2 game/dota/replays directory.",
        runtime_note="Requires a local Dota 2 installation (or an explicit target path).",
        probe=probe_dota_installation,
    )
    def copy_replay_to_game(self, replay_file: Path, dota_path: Optional[Path] = None) -> Path:
        """Copy replay file to Dota 2's replays directory."""
        return DotaGameFinder.copy_replay(replay_file, dota_path)

    def get_capabilities(self, check_runtime: bool = False) -> list[CapabilityInfo]:
        """Return resolved backend capabilities, optionally running local runtime probes."""
        return resolve_capabilities(self, check_runtime=check_runtime)

    def supports(self, capability_id: str, check_runtime: bool = False) -> bool:
        """Return True if the backend provides (and, when checked, currently supports) a capability."""
        for cap in self.get_capabilities(check_runtime=check_runtime):
            if cap.id == capability_id:
                return True if not check_runtime else bool(cap.available)
        return False

    def export_capabilities_manifest(self, check_runtime: bool = False) -> dict[str, Any]:
        """Return a JSON-serializable capability manifest for external frontends and automation."""
        return export_manifest(self, check_runtime=check_runtime)
