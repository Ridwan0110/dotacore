from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, Callable, Optional

from .api import DotaAPIProvider, create_api_provider
from .archive_filters import ArchiveFilterConfig, build_filter_config
from .archive_manager import (
    ArchiveCheckReport,
    ArchiveCopyReport,
    ArchiveDeleteReport,
    ArchiveRepairReport,
    check_archive_store,
    copy_archived_replays,
    delete_archived_replays,
    repair_archive_store,
)
from .capabilities import (
    CapabilityInfo,
    capability,
    export_manifest,
    probe_auto_accept_platform,
    probe_console_log,
    probe_credential_storage,
    probe_dota_installation,
    probe_dota_launch,
    probe_zstd_support,
    resolve_capabilities,
)
from .credentials import CredentialManager, CredentialStatus
from .daemon import DaemonManager, DaemonOperationResult, DaemonStatus
from .config import (
    ARCHIVE_MATCH_LIMIT_DEFAULT,
    DAEMON_STOP_TIMEOUT_SECONDS,
    FAILOVER_DEFAULT_HOST,
    FAILOVER_DEFAULT_LAUNCH_MODE,
    FAILOVER_DEFAULT_PORT,
    FAILOVER_DOTA_LAUNCH_WAIT_SECONDS,
    FAILOVER_PROGRESS_NOTIFY_DELAY_SECONDS,
    FAILOVER_REQUEST_TIMEOUT_SECONDS,
    FAILOVER_SERVER_SOCKET_TIMEOUT_SECONDS,
    FAILOVER_STEAM_LOGIN_MAX_ATTEMPTS,
    FAILOVER_STEAM_LOGIN_WAIT_SECONDS,
    FAILOVER_STEAM_SHUTDOWN_TIMEOUT_SECONDS,
    FAILOVER_TIMEOUT_SECONDS,
    WATCH_IDLE_SLEEP_CAP_SECONDS,
    resolve_default_replay_dir,
)
from .downloader import Downloader
from .downloads_store import DownloadRecord, DownloadsStore
from .exceptions import ConsoleLogNotFoundError
from .failover import (
    FailoverClient,
    FailoverNotifyResult,
    FailoverRequestDispatcher,
    FailoverServerBackend,
    FailoverStandbyStateMachine,
    FailoverTriggerEvent,
    StdlibFailoverHTTPServer,
    send_discord_webhook,
)
from .game_finder import (
    DotaGameFinder,
    DotaStatus,
    DotaUpdateStatus,
    FailoverStartupCheckReport,
    LaunchDotaResult,
    SteamAccountSwitchResult,
    SteamLoginUserEntry,
    SteamProfileInfo,
)
from .log_watcher import DotaLogWatcher
from .models import MatchDetails, PlayerMatchSummary, ReplaySource
from .settings import AppConfigManager, ConfigEntry
from .watch_engine import WatchEngine, WatchTask
from .watch_tasks import ArchiveCycleReport, run_archive_cycle
from .window_control import FocusPressResult, focus_dota_and_press_enter, restore_window_focus


class DotaCoreService:
    """
    Headless backend service providing full access to match lookup,
    OpenDota API parsing, streaming downloads, decompression, and Dota 2 integration.
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        credentials: Optional[CredentialManager] = None,
        *,
        config: Optional[AppConfigManager] = None,
        provider: Optional[DotaAPIProvider] = None,
        provider_name: Optional[str] = None,
        dota_path: Optional[Path] = None,
    ):
        self.config = config or AppConfigManager()
        self.credentials = credentials or CredentialManager()
        self.dota_path: Optional[Path] = (
            Path(dota_path).expanduser().resolve() if dota_path is not None else None
        )
        if provider is not None:
            self.api: DotaAPIProvider = provider
            self.provider_name = provider.provider_id
        else:
            selected = (
                provider_name.strip().lower()
                if provider_name is not None
                else str(self.config.get_value("api.provider"))
            )
            self.provider_name = selected
            self.api = create_api_provider(
                selected,
                api_key=api_key,
                credentials=self.credentials,
            )
        self.downloader = Downloader()
        self.default_output_dir = resolve_default_replay_dir()

    @property
    def provider_id(self) -> str:
        """Identifier of the active API provider ('opendota', 'stratz', etc.)."""
        return self.api.provider_id

    @property
    def provider_display_name(self) -> str:
        """Human-readable name of the active API provider."""
        return self.api.display_name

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
    def resolve_replay_source(
        self,
        match: MatchDetails,
        *,
        on_info: Optional[Callable[[str], None]] = None,
    ) -> Optional[ReplaySource]:
        """Determine direct Valve replay download coordinates and URL."""
        return self.api.resolve_replay_source(match, on_info=on_info)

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
        """Discover local Dota 2 installation path (or return explicit runtime override)."""
        if self.dota_path is not None:
            return self.dota_path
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
        resolved_dota = dota_path if dota_path is not None else self.dota_path
        return DotaGameFinder.copy_replay(replay_file, resolved_dota)

    @capability(
        "game.launch",
        name="Launch Dota 2",
        domain="game",
        description="Safely validate installation, OS executable permissions, and Linux display before launching Dota 2 detached.",
        runtime_note="Checks executable existence/permissions for the current OS and DISPLAY/WAYLAND_DISPLAY on Linux.",
        probe=probe_dota_launch,
    )
    def check_dota_launch_support(
        self,
        dota_path: Optional[Path] = None,
    ) -> tuple[bool, Optional[str], Optional[Path]]:
        """Check whether Dota 2 can be safely launched on this machine."""
        resolved_dota = dota_path if dota_path is not None else self.dota_path
        return DotaGameFinder.check_launch_support(resolved_dota)

    @capability("game.launch")
    def launch_dota(
        self,
        dota_path: Optional[Path] = None,
        *,
        extra_args: Optional[list[str]] = None,
    ) -> LaunchDotaResult:
        """Validate safeguards and launch Dota 2 as a detached process."""
        resolved_dota = dota_path if dota_path is not None else self.dota_path
        return DotaGameFinder.launch_dota(resolved_dota, extra_args=extra_args)

    @capability("game.launch")
    def launch_dota_via_steam(
        self,
        *,
        extra_args: Optional[list[str]] = None,
    ) -> LaunchDotaResult:
        """Launch Dota 2 through Steam using a steam:// URI."""
        return DotaGameFinder.launch_dota_via_steam(extra_args=extra_args)

    @capability(
        "game.status",
        name="Dota 2 Client Status",
        domain="game",
        description="Report local Dota 2 running state, install path, on-disk size, client version/build metadata, and active or last-logged-in Steam profile.",
        runtime_note="Reads local process state, game files (steam.inf, appmanifest_570.acf), and Steam profile metadata (registry / loginusers.vdf).",
    )
    def get_dota_status(self, dota_path: Optional[Path] = None) -> DotaStatus:
        """Collect local Dota 2 status including running state, size on disk, version, and Steam profile."""
        resolved_dota = dota_path if dota_path is not None else self.dota_path
        return DotaGameFinder.get_dota_status(resolved_dota)

    @capability("game.status")
    def get_steam_profile(self) -> Optional[SteamProfileInfo]:
        """Return the currently logged-in or last-logged-in local Steam profile."""
        return DotaGameFinder.get_steam_profile()

    @capability("game.status")
    def is_steam_running(self) -> bool:
        """Return True if a local Steam client process is currently running."""
        return DotaGameFinder.is_steam_running()

    @capability("game.status")
    def ensure_steam_account(
        self,
        target_steam_id: int | str,
        *,
        shutdown_timeout: float = FAILOVER_STEAM_SHUTDOWN_TIMEOUT_SECONDS,
    ) -> SteamAccountSwitchResult:
        """Verify local Steam account matches target ID (32-bit or 64-bit), switching when RememberPassword=1."""
        return DotaGameFinder.ensure_steam_account(
            target_steam_id,
            shutdown_timeout=shutdown_timeout,
        )

    @capability("game.status")
    def find_loginuser_entry(
        self,
        steam_id: int | str,
    ) -> Optional[SteamLoginUserEntry]:
        """Look up a specific 32-bit or 64-bit Steam ID in local loginusers.vdf files."""
        return DotaGameFinder.find_loginuser_entry(steam_id)

    @capability("game.status")
    def get_dota_update_status(self, dota_path: Optional[Path] = None) -> DotaUpdateStatus:
        """Inspect appmanifest_570.acf StateFlags for pending or active Dota 2 updates."""
        resolved_dota = dota_path if dota_path is not None else self.dota_path
        return DotaGameFinder.get_dota_update_status(resolved_dota)

    @capability("game.status")
    def wait_for_steam_login(
        self,
        target_steam_id: int | str,
        *,
        steam_path: Optional[Path] = None,
        timeout_seconds: float = FAILOVER_STEAM_LOGIN_WAIT_SECONDS,
        max_attempts: int = FAILOVER_STEAM_LOGIN_MAX_ATTEMPTS,
    ) -> tuple[bool, str]:
        """Wait for Steam to launch and log into `target_steam_id` (ActiveUser match)."""
        return DotaGameFinder.wait_for_steam_login(
            target_steam_id,
            steam_path=steam_path,
            timeout_seconds=timeout_seconds,
            max_attempts=max_attempts,
        )

    @capability("game.status")
    def wait_for_dota_running(
        self,
        *,
        timeout_seconds: float = FAILOVER_DOTA_LAUNCH_WAIT_SECONDS,
    ) -> bool:
        """Poll until the local Dota 2 process is detected or `timeout_seconds` elapses."""
        return DotaGameFinder.wait_for_dota_running(timeout_seconds=timeout_seconds)

    @capability("failover.standby")
    def run_failover_startup_checks(
        self,
        *,
        steam_id: Optional[str] = None,
        launch_mode: str = FAILOVER_DEFAULT_LAUNCH_MODE,
        extra_args: Optional[list[str]] = None,
        dota_path: Optional[Path] = None,
        auto_switch_steam_account: bool = True,
    ) -> FailoverStartupCheckReport:
        """Run non-blocking startup checks for `failover server`."""
        resolved_dota = dota_path if dota_path is not None else self.dota_path
        return DotaGameFinder.run_failover_startup_checks(
            steam_id=steam_id,
            launch_mode=launch_mode,
            extra_args=extra_args,
            dota_path=resolved_dota,
            auto_switch_steam_account=auto_switch_steam_account,
        )

    @capability("game.status")
    def start_steam(self, *, steam_path: Optional[Path] = None) -> tuple[bool, str]:
        """Start the local Steam client detached."""
        return DotaGameFinder.start_steam(steam_path=steam_path)

    @capability(
        "failover.sender",
        name="Failover Heartbeat Sender",
        domain="failover",
        description="Monitor local Dota 2 state and send HMAC-SHA256 signed heartbeats and stand-down signals to a backup standby machine.",
        runtime_note="Requires a shared failover_token (DOTACORE_FAILOVER_TOKEN or credentials store). 'match' mode requires -condebug.",
    )
    def create_failover_client(
        self,
        target_url: str,
        token: str,
        *,
        timeout: float = FAILOVER_REQUEST_TIMEOUT_SECONDS,
    ) -> FailoverClient:
        """Create an HMAC-authenticated HTTP client for the backup failover standby server."""
        return FailoverClient(target_url=target_url, token=token, timeout=timeout)

    @capability("failover.sender")
    def is_dota_running(self) -> bool:
        """Return True if a Dota 2 client process is currently running locally."""
        return DotaGameFinder.is_dota_running()

    @capability(
        "failover.standby",
        name="Failover Standby Server",
        domain="failover",
        description="Run an authenticated HTTP dead-man switch server (swappable backend) that launches Dota 2 and sends optional Discord alerts on primary outage.",
        runtime_note="Uses hardened stdlib ThreadingHTTPServer by default behind FailoverServerBackend for easy future replacement.",
    )
    def create_failover_state_machine(
        self,
        *,
        timeout_seconds: float = FAILOVER_TIMEOUT_SECONDS,
        launch_mode: str = FAILOVER_DEFAULT_LAUNCH_MODE,
        bind_label: str = f"{FAILOVER_DEFAULT_HOST}:{FAILOVER_DEFAULT_PORT}",
        dry_run: bool = False,
        is_running_fn: Optional[Callable[[], bool]] = None,
        launch_fn: Optional[Callable[[], LaunchDotaResult]] = None,
        notify_fn: Optional[Callable[[FailoverTriggerEvent], None]] = None,
        progress_notify_fn: Optional[Callable[[FailoverTriggerEvent], None]] = None,
        progress_notify_delay_seconds: float = FAILOVER_PROGRESS_NOTIFY_DELAY_SECONDS,
        discord_webhook_configured: bool = False,
        on_info: Optional[Callable[[str], None]] = None,
        on_warning: Optional[Callable[[str], None]] = None,
        on_triggered: Optional[Callable[[FailoverTriggerEvent], None]] = None,
        on_recovered: Optional[Callable[[str], None]] = None,
    ) -> FailoverStandbyStateMachine:
        """Create the thread-safe dead-man switch state machine for the backup host."""
        return FailoverStandbyStateMachine(
            timeout_seconds=timeout_seconds,
            launch_mode=launch_mode,
            bind_label=bind_label,
            dry_run=dry_run,
            is_running_fn=is_running_fn or self.is_dota_running,
            launch_fn=launch_fn,
            notify_fn=notify_fn,
            progress_notify_fn=progress_notify_fn,
            progress_notify_delay_seconds=progress_notify_delay_seconds,
            discord_webhook_configured=discord_webhook_configured,
            on_info=on_info,
            on_warning=on_warning,
            on_triggered=on_triggered,
            on_recovered=on_recovered,
        )

    @capability("failover.standby")
    def create_failover_server(
        self,
        *,
        token: str,
        state_machine: FailoverStandbyStateMachine,
        host: str = FAILOVER_DEFAULT_HOST,
        port: int = FAILOVER_DEFAULT_PORT,
        socket_timeout: float = FAILOVER_SERVER_SOCKET_TIMEOUT_SECONDS,
    ) -> FailoverServerBackend:
        """Create the default swappable FailoverServerBackend bound to `host:port`."""
        dispatcher = FailoverRequestDispatcher(
            token=token,
            state_machine=state_machine,
        )
        return StdlibFailoverHTTPServer(
            dispatcher,
            host=host,
            port=port,
            socket_timeout=socket_timeout,
        )

    @capability("failover.standby")
    def send_discord_notification(
        self,
        webhook_url: str,
        *,
        title: str,
        description: str,
        color: int = 0xE74C3C,
        fields: Optional[list[dict[str, Any]]] = None,
        timeout: float = FAILOVER_REQUEST_TIMEOUT_SECONDS,
    ) -> FailoverNotifyResult:
        """Send a best-effort Discord webhook embed notification."""
        return send_discord_webhook(
            webhook_url,
            title=title,
            description=description,
            color=color,
            fields=fields,
            timeout=timeout,
        )

    @capability(
        "watcher.engine",
        name="Shared Watch Loop Engine",
        domain="watcher",
        description="Run one or more non-blocking WatchTask instances on a shared monotonic schedule.",
    )
    def create_watch_engine(
        self,
        tasks: Optional[list[WatchTask]] = None,
        *,
        idle_sleep_cap: float = WATCH_IDLE_SLEEP_CAP_SECONDS,
        on_error: Optional[Callable[[WatchTask, Exception], None]] = None,
    ) -> WatchEngine:
        """Create a reusable WatchEngine for cooperative background tasks."""
        return WatchEngine(tasks=tasks, idle_sleep_cap=idle_sleep_cap, on_error=on_error)

    @capability(
        "watcher.events",
        name="Dota 2 Console Log Watcher",
        domain="watcher",
        description="Locate and tail game/dota/console.log to emit matchmaking lifecycle events in real time.",
        runtime_note="Requires Dota 2 launched with '-condebug' so game/dota/console.log is written.",
        probe=probe_console_log,
    )
    def get_console_log_path(self, dota_path: Optional[Path] = None) -> Path:
        """Resolve the expected Dota 2 console.log path (auto-discovers install when omitted)."""
        if dota_path is None:
            dota_path = self.find_game_installation()
        if dota_path is None:
            raise ConsoleLogNotFoundError("Dota 2 installation could not be found.")
        return DotaGameFinder.get_console_log_path(dota_path)

    @capability("watcher.events")
    def create_log_watcher(
        self,
        log_path: Optional[Path] = None,
        *,
        start_at_end: bool = True,
    ) -> DotaLogWatcher:
        """Create a DotaLogWatcher bound to the specified or auto-discovered console.log."""
        resolved = Path(log_path) if log_path is not None else self.get_console_log_path()
        return DotaLogWatcher(resolved, start_at_end=start_at_end)

    @capability(
        "watcher.auto_accept",
        name="Auto-Accept Found Match",
        domain="watcher",
        description="Focus the Dota 2 window, verify foreground activation, press Enter, and optionally restore the previous window.",
        runtime_note="Uses native Win32 ctypes on Windows, xdotool on Linux X11, and osascript on macOS.",
        probe=probe_auto_accept_platform,
    )
    def accept_found_match(self, dry_run: bool = False) -> FocusPressResult:
        """Bring Dota 2 to the foreground and press Enter once focus is verified."""
        return focus_dota_and_press_enter(dry_run=dry_run)

    @capability("watcher.auto_accept")
    def restore_previous_window_focus(
        self,
        handle: Optional[int],
        dry_run: bool = False,
    ) -> tuple[bool, str]:
        """Restore focus to a previously active window if it still exists."""
        return restore_window_focus(handle, dry_run=dry_run)

    @capability(
        "archive.store",
        name="Local Replay Archive Store",
        domain="archive",
        description="Index, look up, and resolve locally archived replays using replays/downloads.json.",
    )
    def get_downloads_store(self, archive_dir: Optional[Path] = None) -> DownloadsStore:
        """Return a DownloadsStore rooted at `archive_dir` (defaults to ./replays)."""
        return DownloadsStore(root_dir=archive_dir or self.default_output_dir)

    @capability("archive.store")
    def find_archived_replay(
        self,
        match_id: int,
        archive_dir: Optional[Path] = None,
    ) -> Optional[tuple[DownloadRecord, Path]]:
        """Look up a previously archived replay that still exists and is non-empty on disk."""
        return self.get_downloads_store(archive_dir=archive_dir).find_existing_file(match_id)

    @capability("archive.store")
    def record_downloaded_replay(
        self,
        record: DownloadRecord,
        archive_dir: Optional[Path] = None,
    ) -> Path:
        """Persist a DownloadRecord entry into downloads.json."""
        return self.get_downloads_store(archive_dir=archive_dir).record(record)

    @capability("archive.store")
    def list_archived_replays(
        self,
        archive_dir: Optional[Path] = None,
        profile_id: Optional[int] = None,
    ) -> list[DownloadRecord]:
        """List all archived replay records stored in downloads.json."""
        return self.get_downloads_store(archive_dir=archive_dir).list_records(profile_id=profile_id)

    @capability(
        "archive.maintenance",
        name="Check & Repair Archive Store",
        domain="archive",
        description="Verify archived replays listed in downloads.json against disk and repair missing, empty, mismatched, or untracked entries.",
    )
    def check_archives(self, archive_dir: Optional[Path] = None) -> ArchiveCheckReport:
        """Validate archived replay records against files on disk."""
        return check_archive_store(archive_dir=archive_dir or self.default_output_dir)

    @capability("archive.maintenance")
    def repair_archives(
        self,
        archive_dir: Optional[Path] = None,
        *,
        auto_parse: bool = True,
        on_info: Optional[Callable[[str], None]] = None,
        on_success: Optional[Callable[[str], None]] = None,
        on_warning: Optional[Callable[[str], None]] = None,
    ) -> ArchiveRepairReport:
        """Check and repair archive store issues (re-index, update sizes, or re-download compressed replays)."""
        return repair_archive_store(
            service=self,
            archive_dir=archive_dir or self.default_output_dir,
            auto_parse=auto_parse,
            on_info=on_info,
            on_success=on_success,
            on_warning=on_warning,
        )

    @capability(
        "archive.copy",
        name="Copy Archived Replays",
        domain="archive",
        description="Copy or decompress one or all archived replays into the Dota 2 replays folder (or a custom directory) without modifying the archive.",
    )
    def copy_archived_replays(
        self,
        target_dir: Path,
        *,
        archive_dir: Optional[Path] = None,
        match_id: Optional[int] = None,
        copy_all: bool = False,
        auto_decompress: bool = True,
        force: bool = False,
        on_info: Optional[Callable[[str], None]] = None,
        on_success: Optional[Callable[[str], None]] = None,
        on_warning: Optional[Callable[[str], None]] = None,
    ) -> ArchiveCopyReport:
        """Copy (and optionally decompress) archived replay(s) to `target_dir`."""
        return copy_archived_replays(
            service=self,
            target_dir=target_dir,
            archive_dir=archive_dir or self.default_output_dir,
            match_id=match_id,
            copy_all=copy_all,
            auto_decompress=auto_decompress,
            force=force,
            on_info=on_info,
            on_success=on_success,
            on_warning=on_warning,
        )

    @capability(
        "archive.delete",
        name="Delete Archived Replays",
        domain="archive",
        description="Delete one match, one profile's matches, or all archived replays from disk and downloads.json, pruning empty folders.",
    )
    def delete_archived_replays(
        self,
        archive_dir: Optional[Path] = None,
        *,
        match_id: Optional[int] = None,
        profile_id: Optional[int] = None,
        delete_all: bool = False,
        on_info: Optional[Callable[[str], None]] = None,
        on_success: Optional[Callable[[str], None]] = None,
        on_warning: Optional[Callable[[str], None]] = None,
    ) -> ArchiveDeleteReport:
        """Delete archived replay(s) from disk and remove their entries from downloads.json."""
        return delete_archived_replays(
            archive_dir=archive_dir or self.default_output_dir,
            match_id=match_id,
            profile_id=profile_id,
            delete_all=delete_all,
            on_info=on_info,
            on_success=on_success,
            on_warning=on_warning,
        )

    @capability(
        "archive.filters",
        name="Archive Match Filters",
        domain="archive",
        description="Resolve hero, game mode, lobby type, date, and stat filter criteria for session-scoped replay archiving.",
    )
    def get_heroes_map(self) -> dict[int, str]:
        """Return hero ID-to-name mapping from cache or OpenDota constants."""
        heroes_map, _items_map = self.api.load_game_constants()
        return heroes_map

    @capability("archive.filters")
    def build_archive_filters(self, **kwargs: Any) -> ArchiveFilterConfig:
        """Validate and resolve raw filter inputs into an ArchiveFilterConfig."""
        heroes = kwargs.get("heroes") or ()
        heroes_map = kwargs.pop("heroes_map", None)
        if heroes and heroes_map is None:
            heroes_map = self.get_heroes_map()
        return build_filter_config(heroes_map=heroes_map, **kwargs)

    @capability(
        "archive.matches",
        name="Archive Profile Replays",
        domain="archive",
        description="Scan a player profile's recent matches and archive downloadable replays into <archive_dir>/<profile_id>/<match_id>/.",
    )
    def archive_profile_matches(
        self,
        profile_id: int,
        *,
        archive_dir: Optional[Path] = None,
        limit: int = ARCHIVE_MATCH_LIMIT_DEFAULT,
        auto_decompress: bool = False,
        keep_archive: bool = False,
        auto_parse: bool = True,
        filters: Optional[ArchiveFilterConfig] = None,
        stop_event: Optional[threading.Event] = None,
        on_info: Optional[Callable[[str], None]] = None,
        on_success: Optional[Callable[[str], None]] = None,
        on_warning: Optional[Callable[[str], None]] = None,
    ) -> ArchiveCycleReport:
        """Run one archive check cycle for a player profile without copying into Dota 2."""
        return run_archive_cycle(
            service=self,
            profile_id=profile_id,
            archive_dir=archive_dir or self.default_output_dir,
            limit=limit,
            auto_decompress=auto_decompress,
            keep_archive=keep_archive,
            auto_parse=auto_parse,
            filters=filters,
            stop_event=stop_event,
            on_info=on_info,
            on_success=on_success,
            on_warning=on_warning,
        )

    @capability(
        "credentials.manage",
        name="Secure Credential Management",
        domain="credentials",
        description="Store, resolve, inspect, and delete API keys securely via environment overrides, OS keyring, or an scrypt+Fernet encrypted vault.",
        runtime_note="Uses OS keyring by default; falls back to an encrypted local vault when a master password is provided (never plaintext).",
        probe=probe_credential_storage,
    )
    def get_credential(
        self,
        name: str,
        *,
        include_env: bool = True,
        password: Optional[str] = None,
        prompt_password: bool = False,
    ) -> Optional[str]:
        """Retrieve a secret credential from env, OS keyring, or encrypted vault."""
        return self.credentials.get_secret(
            name,
            include_env=include_env,
            password=password,
            prompt_password=prompt_password,
        )

    @capability("credentials.manage")
    def set_credential(
        self,
        name: str,
        value: str,
        *,
        backend: str = "auto",
        password: Optional[str] = None,
        prompt_password: bool = False,
    ) -> str:
        """Securely store a credential and return the backend used ('keyring' or 'vault')."""
        return self.credentials.set_secret(
            name,
            value,
            backend=backend,
            password=password,
            prompt_password=prompt_password,
        )

    @capability("credentials.manage")
    def delete_credential(
        self,
        name: str,
        *,
        from_backend: str = "all",
    ) -> dict[str, bool]:
        """Delete a stored credential from OS keyring, encrypted vault, or both."""
        return self.credentials.delete_secret(name, from_backend=from_backend)

    @capability("credentials.manage")
    def list_credential_statuses(
        self,
        *,
        password: Optional[str] = None,
    ) -> list[CredentialStatus]:
        """Return safe, redacted status entries for all known credentials."""
        return self.credentials.list_statuses(password=password)

    @capability(
        "config.manage",
        name="User Configuration Management",
        domain="config",
        description="Read, update, reset, and list persistent non-secret settings (such as api.provider) stored in ~/.dotacore/config.yaml.",
    )
    def get_config(self, key: str, *, include_env: bool = True) -> Any:
        """Return the effective value for a known configuration key."""
        return self.config.get_value(key, include_env=include_env)

    @capability("config.manage")
    def set_config(self, key: str, value: Any) -> Any:
        """Validate and persist a configuration key in ~/.dotacore/config.yaml."""
        return self.config.set_value(key, value)

    @capability("config.manage")
    def unset_config(self, key: str) -> bool:
        """Remove a persisted configuration key so it reverts to its default value."""
        return self.config.unset_value(key)

    @capability("config.manage")
    def list_config_entries(self) -> list[ConfigEntry]:
        """Return resolved snapshots for all known configuration keys."""
        return self.config.list_entries()

    @capability(
        "daemon.manage",
        name="Background User-Session Daemon",
        domain="daemon",
        description="Start, stop, restart, inspect, tail logs, and configure login autostart for DotaCore's windowless user-session background daemon (plus isolated ephemeral -d daemons with per-task locks).",
        runtime_note="Runs in the logged-in user session (Task Scheduler InteractiveToken on Windows, systemd --user on Linux, launchd LaunchAgent on macOS) so desktop features like auto-accept keep working.",
    )
    def get_daemon_status(
        self,
        *,
        base_dir: Optional[Path] = None,
        check_autostart: bool = True,
        current_config_snapshot: Optional[dict[str, Any]] = None,
    ) -> DaemonStatus:
        """Return the current status snapshot of the primary daemon and running ephemeral daemons."""
        return DaemonManager(base_dir=base_dir).status(
            check_autostart=check_autostart,
            current_config_snapshot=current_config_snapshot,
        )

    @capability("daemon.manage")
    def start_daemon(
        self,
        *,
        tasks: list[str] | tuple[str, ...],
        base_dir: Optional[Path] = None,
        config_path: Optional[Path] = None,
        vault_path: Optional[Path] = None,
        dota_path: Optional[Path] = None,
        dota_log_path: Optional[Path] = None,
        restore_focus: Optional[bool] = None,
        from_config: bool = False,
    ) -> DaemonOperationResult:
        """Spawn the detached windowless background daemon worker."""
        return DaemonManager(base_dir=base_dir).start(
            tasks=tasks,
            config_path=config_path,
            vault_path=vault_path,
            dota_path=dota_path if dota_path is not None else self.dota_path,
            dota_log_path=dota_log_path,
            restore_focus=restore_focus,
            from_config=from_config,
        )

    @capability("daemon.manage")
    def start_ephemeral_daemon(
        self,
        *,
        task_key: str,
        forwarded_argv: list[str] | tuple[str, ...],
        base_dir: Optional[Path] = None,
    ) -> DaemonOperationResult:
        """Spawn an isolated ephemeral daemon worker guarded by a per-task lock."""
        return DaemonManager(base_dir=base_dir).start_ephemeral(
            task_key=task_key,
            forwarded_argv=forwarded_argv,
        )

    @capability("daemon.manage")
    def stop_daemon(
        self,
        *,
        task: Optional[str] = None,
        stop_all: bool = False,
        base_dir: Optional[Path] = None,
        timeout_seconds: float = DAEMON_STOP_TIMEOUT_SECONDS,
        reason: str = "daemon_stop",
    ) -> DaemonOperationResult:
        """Request graceful shutdown of the primary daemon, an ephemeral task, or all."""
        return DaemonManager(base_dir=base_dir).stop(
            task=task,
            stop_all=stop_all,
            timeout_seconds=timeout_seconds,
            reason=reason,
        )

    @capability("daemon.manage")
    def read_daemon_logs(
        self,
        *,
        base_dir: Optional[Path] = None,
        lines: int = 50,
        task: Optional[str] = None,
    ) -> list[str]:
        """Read the trailing lines of the primary or ephemeral daemon log file."""
        return DaemonManager(base_dir=base_dir).read_logs(lines=lines, task=task)

    @capability("daemon.manage")
    def install_daemon_autostart(
        self,
        *,
        base_dir: Optional[Path] = None,
        config_path: Optional[Path] = None,
        vault_path: Optional[Path] = None,
    ) -> DaemonOperationResult:
        """Register OS login autostart that always reads daemon tasks from config.yaml."""
        return DaemonManager(base_dir=base_dir).install_autostart(
            config_path=config_path,
            vault_path=vault_path,
        )

    @capability("daemon.manage")
    def uninstall_daemon_autostart(
        self,
        *,
        base_dir: Optional[Path] = None,
    ) -> DaemonOperationResult:
        """Remove OS login autostart for the background daemon."""
        return DaemonManager(base_dir=base_dir).uninstall_autostart()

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
