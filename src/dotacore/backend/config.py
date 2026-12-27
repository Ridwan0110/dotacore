from importlib.metadata import version as _dist_version
import os
from pathlib import Path
from typing import Mapping, Optional

APP_VERSION = _dist_version("dotacore")
OPENDOTA_BASE_URL = "https://api.opendota.com/api"
STRATZ_GRAPHQL_URL = "https://api.stratz.com/graphql"
DEFAULT_API_PROVIDER = "opendota"
SUPPORTED_API_PROVIDERS = ("opendota", "stratz")
DEFAULT_USER_AGENT = f"DotaCore/{APP_VERSION} (CLI)"
REQUEST_TIMEOUT_SECONDS = 25
PARSE_POLL_INTERVAL_SECONDS = 3
PARSE_POLL_TIMEOUT_SECONDS = 180

# Replays are typically cleared by Valve within 14 days
VALVE_EXPIRY_THRESHOLD_DAYS = 14

# Default config, cache, and replay archive directories
DEFAULT_CONFIG_DIR = Path.home() / ".dotacore"
CACHE_DIRNAME = "cache"
REPLAYS_DIRNAME = "replays"
OPENDOTA_CACHE_FILENAME = "constants_opendota.json"
STRATZ_CACHE_FILENAME = "constants_stratz.json"
DEFAULT_REPLAY_DIR = DEFAULT_CONFIG_DIR / REPLAYS_DIRNAME
DOWNLOADS_DB_FILENAME = "downloads.json"

# Background match archiving defaults
ARCHIVE_INTERVAL_HOURS_DEFAULT = 6.0
ARCHIVE_MATCH_LIMIT_DEFAULT = 10

# Dota 2 console log and watch-engine defaults
CONSOLE_LOG_RELATIVE_PATH = Path("game") / "dota" / "console.log"
WATCH_POLL_INTERVAL_SECONDS = 0.25
WATCH_IDLE_SLEEP_CAP_SECONDS = 0.25
AUTO_ACCEPT_DELAY_SECONDS = 1.5
AUTO_ACCEPT_RETRY_INTERVAL_SECONDS = 2.5
AUTO_ACCEPT_MAX_RETRIES = 2

# Credential and user config storage defaults
KEYRING_SERVICE_NAME = "dotacore"
CONFIG_FILENAME = "config.yaml"
CONFIG_ENV_FILE_VAR = "DOTACORE_CONFIG_FILE"
API_PROVIDER_ENV_VAR = "DOTACORE_API_PROVIDER"
CREDENTIALS_VAULT_FILENAME = "credentials.enc.json"
CREDENTIALS_ENV_DIR_VAR = "DOTACORE_CONFIG_DIR"
CREDENTIALS_ENV_FILE_VAR = "DOTACORE_CREDENTIALS_FILE"
MASTER_PASSWORD_ENV_VAR = "DOTACORE_MASTER_PASSWORD"


def resolve_default_config_dir(env: Optional[Mapping[str, str]] = None) -> Path:
    """Resolve DotaCore's persistent user directory (~/.dotacore or DOTACORE_CONFIG_DIR)."""
    source_env = env if env is not None else os.environ
    explicit_dir = (source_env.get(CREDENTIALS_ENV_DIR_VAR) or "").strip()
    if explicit_dir:
        return Path(explicit_dir).expanduser()
    return DEFAULT_CONFIG_DIR


def resolve_default_cache_dir(env: Optional[Mapping[str, str]] = None) -> Path:
    """Resolve DotaCore's API constants cache directory (~/.dotacore/cache)."""
    return resolve_default_config_dir(env) / CACHE_DIRNAME


def resolve_default_replay_dir(env: Optional[Mapping[str, str]] = None) -> Path:
    """Resolve DotaCore's default replay archive directory (~/.dotacore/replays)."""
    return resolve_default_config_dir(env) / REPLAYS_DIRNAME

# Outage failover defaults
FAILOVER_DEFAULT_HOST = "127.0.0.1"
FAILOVER_DEFAULT_PORT = 8765
FAILOVER_HEARTBEAT_INTERVAL_SECONDS = 2.0
FAILOVER_TIMEOUT_SECONDS = 15.0
FAILOVER_MIN_TIMEOUT_SECONDS = 5.0
FAILOVER_MAX_TIMEOUT_SECONDS = 120.0
FAILOVER_MIN_INTERVAL_SECONDS = 0.5
FAILOVER_MAX_INTERVAL_SECONDS = 60.0
FAILOVER_REQUEST_TIMEOUT_SECONDS = 4.0
FAILOVER_SERVER_SOCKET_TIMEOUT_SECONDS = 5.0
FAILOVER_MAX_CLOCK_SKEW_SECONDS = 60.0
FAILOVER_NONCE_CACHE_SIZE = 512
FAILOVER_MAX_BODY_BYTES = 16384
FAILOVER_DEFAULT_READY_MODE = "match"
FAILOVER_READY_MODES = ("match", "dota", "always")
FAILOVER_DEFAULT_LAUNCH_MODE = "steam_uri"
FAILOVER_LAUNCH_MODES = ("steam_uri", "direct")
FAILOVER_TOKEN_ENV_VAR = "DOTACORE_FAILOVER_TOKEN"
FAILOVER_DISCORD_WEBHOOK_ENV_VAR = "DOTACORE_DISCORD_WEBHOOK"
FAILOVER_BIND_ENV_VAR = "DOTACORE_FAILOVER_BIND"
FAILOVER_PORT_ENV_VAR = "DOTACORE_FAILOVER_PORT"
FAILOVER_TARGET_URL_ENV_VAR = "DOTACORE_FAILOVER_TARGET_URL"
FAILOVER_READY_MODE_ENV_VAR = "DOTACORE_FAILOVER_READY_MODE"
FAILOVER_LAUNCH_MODE_ENV_VAR = "DOTACORE_FAILOVER_LAUNCH_MODE"
FAILOVER_TIMEOUT_ENV_VAR = "DOTACORE_FAILOVER_TIMEOUT"
FAILOVER_INTERVAL_ENV_VAR = "DOTACORE_FAILOVER_INTERVAL"
FAILOVER_STEAM_ID_ENV_VAR = "DOTACORE_FAILOVER_STEAM_ID"
FAILOVER_STEAM_SHUTDOWN_TIMEOUT_SECONDS = 30.0
FAILOVER_STEAM_LOGIN_WAIT_SECONDS = 30.0
FAILOVER_STEAM_LOGIN_MAX_ATTEMPTS = 2
FAILOVER_DOTA_LAUNCH_WAIT_SECONDS = 30.0
FAILOVER_DOTA_LAUNCH_MAX_ATTEMPTS = 2
FAILOVER_PROGRESS_NOTIFY_DELAY_SECONDS = 60.0
FAILOVER_MIN_FREE_DISK_BYTES = 5 * 1024 * 1024 * 1024  # 5 GiB
FAILOVER_DOTA_APP_ID = 570

# Background user-session daemon defaults
DAEMON_PID_FILENAME = "daemon.pid"
DAEMON_STATUS_FILENAME = "daemon.status.json"
DAEMON_STOP_FILENAME = "daemon.stop"
DAEMON_LOGS_DIRNAME = "logs"
DAEMON_LOG_FILENAME = "daemon.log"
DAEMON_VALID_TASKS = ("auto-accept", "failover-send", "failover-server")
DAEMON_LOCKABLE_TASKS = ("auto-accept", "failover-send", "failover-server", "archive")
DAEMON_LOCKS_DIRNAME = "locks"
DAEMON_EPHEMERAL_DIRNAME = "ephemeral"
DAEMON_TASKS_ENV_VAR = "DOTACORE_DAEMON_TASKS"
DAEMON_AUTO_ACCEPT_RESTORE_FOCUS_ENV_VAR = "DOTACORE_DAEMON_AUTO_ACCEPT_RESTORE_FOCUS"
DAEMON_LOG_MAX_BYTES = 2 * 1024 * 1024  # 2 MiB
DAEMON_LOG_BACKUP_COUNT = 3
DAEMON_STATUS_INTERVAL_SECONDS = 2.0
DAEMON_STOP_TIMEOUT_SECONDS = 10.0
DAEMON_WINDOWS_TASK_NAME = "DotaCoreDaemon"
DAEMON_SYSTEMD_UNIT_NAME = "dotacore.service"
DAEMON_LAUNCHD_LABEL = "io.dotacore.daemon"

