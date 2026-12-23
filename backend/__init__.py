"""Backend package for DotaCore."""

from __future__ import annotations

from .api import OpenDotaClient
from .archive_filters import (
    ArchiveFilterConfig,
    FilterResult,
    build_filter_config,
    evaluate_archive_filters,
    evaluate_match_filters,
    evaluate_summary_filters,
)
from .archive_manager import (
    ArchiveCheckIssue,
    ArchiveCheckReport,
    ArchiveCopyItem,
    ArchiveCopyReport,
    ArchiveRepairItem,
    ArchiveRepairReport,
    check_archive_store,
    copy_archived_replays,
    repair_archive_store,
)
from .capabilities import (
    CapabilityInfo,
    CapabilityMethodInfo,
    CapabilitySpec,
    CapabilityStatus,
    capability,
    collect_capability_specs,
    export_manifest,
    is_zstd_available,
    probe_auto_accept_platform,
    probe_console_log,
    probe_dota_installation,
    probe_zstd_support,
    resolve_capabilities,
    verify_ui_hooks,
)
from .config import (
    APP_VERSION,
    DEFAULT_REPLAY_DIR,
    DEFAULT_USER_AGENT,
    OPENDOTA_BASE_URL,
    PARSE_POLL_INTERVAL_SECONDS,
    PARSE_POLL_TIMEOUT_SECONDS,
    REQUEST_TIMEOUT_SECONDS,
    VALVE_EXPIRY_THRESHOLD_DAYS,
)
from .downloader import Downloader
from .downloads_store import DownloadRecord, DownloadsStore
from .exceptions import (
    ConsoleLogNotFoundError,
    DotaCoreError,
    DownloadError,
    MatchNotFoundError,
    NetworkError,
    ParseTimeoutError,
    ProfileNotFoundError,
    RateLimitExceededError,
    ReplayExpiredError,
    ReplayNotAvailableError,
    WindowControlError,
)
from .game_finder import DotaGameFinder
from .interfaces import BaseUI
from .log_watcher import DotaLogParser, DotaLogWatcher, DotaMatchEvent, DotaMatchEventType
from .models import MatchDetails, PlayerMatchSummary, PlayerScore, ReplaySource
from .service import DotaCoreService
from .watch_engine import WatchEngine, WatchTask
from .watch_tasks import ArchiveCycleReport, MatchArchiveTask, MatchAutoAcceptTask
from .window_control import (
    FocusPressResult,
    check_auto_accept_support,
    focus_dota_and_press_enter,
    is_window_valid,
    restore_window_focus,
)
from .workflow import WorkflowEngine

__version__ = APP_VERSION

__all__ = [
    "APP_VERSION",
    "ArchiveCheckIssue",
    "ArchiveCheckReport",
    "ArchiveCopyItem",
    "ArchiveCopyReport",
    "ArchiveCycleReport",
    "ArchiveFilterConfig",
    "ArchiveRepairItem",
    "ArchiveRepairReport",
    "BaseUI",
    "CapabilityInfo",
    "CapabilityMethodInfo",
    "CapabilitySpec",
    "CapabilityStatus",
    "ConsoleLogNotFoundError",
    "DEFAULT_REPLAY_DIR",
    "DEFAULT_USER_AGENT",
    "DotaCoreError",
    "DotaCoreService",
    "DotaGameFinder",
    "DotaLogParser",
    "DotaLogWatcher",
    "DotaMatchEvent",
    "DotaMatchEventType",
    "DownloadError",
    "DownloadRecord",
    "Downloader",
    "DownloadsStore",
    "FilterResult",
    "FocusPressResult",
    "MatchArchiveTask",
    "MatchAutoAcceptTask",
    "MatchDetails",
    "MatchNotFoundError",
    "NetworkError",
    "OPENDOTA_BASE_URL",
    "OpenDotaClient",
    "PARSE_POLL_INTERVAL_SECONDS",
    "PARSE_POLL_TIMEOUT_SECONDS",
    "ParseTimeoutError",
    "PlayerMatchSummary",
    "PlayerScore",
    "ProfileNotFoundError",
    "REQUEST_TIMEOUT_SECONDS",
    "RateLimitExceededError",
    "ReplayExpiredError",
    "ReplayNotAvailableError",
    "ReplaySource",
    "VALVE_EXPIRY_THRESHOLD_DAYS",
    "WatchEngine",
    "WatchTask",
    "WindowControlError",
    "WorkflowEngine",
    "__version__",
    "build_filter_config",
    "capability",
    "check_archive_store",
    "check_auto_accept_support",
    "collect_capability_specs",
    "copy_archived_replays",
    "evaluate_archive_filters",
    "evaluate_match_filters",
    "evaluate_summary_filters",
    "export_manifest",
    "focus_dota_and_press_enter",
    "is_window_valid",
    "is_zstd_available",
    "probe_auto_accept_platform",
    "probe_console_log",
    "probe_dota_installation",
    "probe_zstd_support",
    "repair_archive_store",
    "resolve_capabilities",
    "restore_window_focus",
    "verify_ui_hooks",
]
