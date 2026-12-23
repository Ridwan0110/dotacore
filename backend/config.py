from pathlib import Path

APP_VERSION = "0.3.0"
OPENDOTA_BASE_URL = "https://api.opendota.com/api"
DEFAULT_USER_AGENT = f"DotaCore/{APP_VERSION} (CLI)"
REQUEST_TIMEOUT_SECONDS = 25
PARSE_POLL_INTERVAL_SECONDS = 3
PARSE_POLL_TIMEOUT_SECONDS = 180

# Replays are typically cleared by Valve within 14 days
VALVE_EXPIRY_THRESHOLD_DAYS = 14

# Default output directory for replays
DEFAULT_REPLAY_DIR = Path.cwd() / "replays"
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
