"""Persistent user configuration manager backed by vendored `redu_config_manager`."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Tuple

from ..redu_config_manager import ConfigManager

from .config import (
    API_PROVIDER_ENV_VAR,
    ARCHIVE_DIR_ENV_VAR,
    ARCHIVE_INTERVAL_HOURS_DEFAULT,
    ARCHIVE_INTERVAL_HOURS_ENV_VAR,
    ARCHIVE_SCAN_LIMIT_ENV_VAR,
    ARCHIVE_MATCH_LIMIT_DEFAULT,
    ARCHIVE_NO_PARSE_ENV_VAR,
    ARCHIVE_PROFILE_ID_ENV_VAR,
    CONFIG_ENV_FILE_VAR,
    CONFIG_FILENAME,
    CREDENTIALS_ENV_DIR_VAR,
    DAEMON_AUTO_ACCEPT_RESTORE_FOCUS_ENV_VAR,
    DAEMON_TASKS_ENV_VAR,
    DAEMON_VALID_TASKS,
    DEFAULT_API_PROVIDER,
    DEFAULT_CONFIG_DIR,
    DEFAULT_REPLAY_DIR,
    FAILOVER_BIND_ENV_VAR,
    FAILOVER_DEFAULT_HOST,
    FAILOVER_DEFAULT_LAUNCH_MODE,
    FAILOVER_DEFAULT_PORT,
    FAILOVER_DEFAULT_READY_MODE,
    FAILOVER_HEARTBEAT_INTERVAL_SECONDS,
    FAILOVER_INTERVAL_ENV_VAR,
    FAILOVER_LAUNCH_MODE_ENV_VAR,
    FAILOVER_LAUNCH_MODES,
    FAILOVER_MAX_INTERVAL_SECONDS,
    FAILOVER_MAX_TIMEOUT_SECONDS,
    FAILOVER_MIN_INTERVAL_SECONDS,
    FAILOVER_MIN_TIMEOUT_SECONDS,
    FAILOVER_PORT_ENV_VAR,
    FAILOVER_READY_MODE_ENV_VAR,
    FAILOVER_READY_MODES,
    FAILOVER_STEAM_ID_ENV_VAR,
    FAILOVER_TARGET_URL_ENV_VAR,
    FAILOVER_TIMEOUT_ENV_VAR,
    FAILOVER_TIMEOUT_SECONDS,
    SUPPORTED_API_PROVIDERS,
    resolve_default_replay_dir,
)
from .exceptions import DotaCoreError

CONFIG_SCHEMA_VERSION = 1


class ConfigError(DotaCoreError):
    """Raised when reading, validating, or saving user configuration fails."""


@dataclass(frozen=True)
class ConfigKeySpec:
    """Metadata and validation rules for a supported configuration key."""

    key: str
    default: Any
    description: str
    env_var: Optional[str] = None
    choices: Optional[Tuple[str, ...]] = None
    value_type: str = "str"  # "str" | "int" | "float"
    min_value: Optional[float] = None
    max_value: Optional[float] = None
    default_factory: Optional[Callable[[Mapping[str, str]], Any]] = None


KNOWN_CONFIG_KEYS: dict[str, ConfigKeySpec] = {
    "api.provider": ConfigKeySpec(
        key="api.provider",
        default=DEFAULT_API_PROVIDER,
        description="Active Dota 2 match data API provider.",
        env_var=API_PROVIDER_ENV_VAR,
        choices=SUPPORTED_API_PROVIDERS,
    ),
    "failover.bind_host": ConfigKeySpec(
        key="failover.bind_host",
        default=FAILOVER_DEFAULT_HOST,
        description="IP address the failover HTTP server binds to (e.g. Tailscale IP).",
        env_var=FAILOVER_BIND_ENV_VAR,
    ),
    "failover.port": ConfigKeySpec(
        key="failover.port",
        default=FAILOVER_DEFAULT_PORT,
        description="TCP port the failover HTTP server listens on.",
        env_var=FAILOVER_PORT_ENV_VAR,
        value_type="int",
        min_value=1,
        max_value=65535,
    ),
    "failover.target_url": ConfigKeySpec(
        key="failover.target_url",
        default="",
        description="Base URL of the backup failover server (e.g. http://100.x.y.z:8765).",
        env_var=FAILOVER_TARGET_URL_ENV_VAR,
    ),
    "failover.ready_mode": ConfigKeySpec(
        key="failover.ready_mode",
        default=FAILOVER_DEFAULT_READY_MODE,
        description="Condition that marks the failover backup ready (match, dota, or always).",
        env_var=FAILOVER_READY_MODE_ENV_VAR,
        choices=FAILOVER_READY_MODES,
    ),
    "failover.launch_mode": ConfigKeySpec(
        key="failover.launch_mode",
        default=FAILOVER_DEFAULT_LAUNCH_MODE,
        description="How the backup launches Dota 2 on failover (steam_uri or direct).",
        env_var=FAILOVER_LAUNCH_MODE_ENV_VAR,
        choices=FAILOVER_LAUNCH_MODES,
    ),
    "failover.timeout_seconds": ConfigKeySpec(
        key="failover.timeout_seconds",
        default=FAILOVER_TIMEOUT_SECONDS,
        description="Seconds without heartbeat while ready before backup launches Dota 2.",
        env_var=FAILOVER_TIMEOUT_ENV_VAR,
        value_type="float",
        min_value=FAILOVER_MIN_TIMEOUT_SECONDS,
        max_value=FAILOVER_MAX_TIMEOUT_SECONDS,
    ),
    "failover.interval_seconds": ConfigKeySpec(
        key="failover.interval_seconds",
        default=FAILOVER_HEARTBEAT_INTERVAL_SECONDS,
        description="Seconds between primary-to-backup failover heartbeats.",
        env_var=FAILOVER_INTERVAL_ENV_VAR,
        value_type="float",
        min_value=FAILOVER_MIN_INTERVAL_SECONDS,
        max_value=FAILOVER_MAX_INTERVAL_SECONDS,
    ),
    "failover.steam_id": ConfigKeySpec(
        key="failover.steam_id",
        default="",
        description="Optional Steam ID (32-bit account ID or 64-bit SteamID64) verified before failover launches Dota 2.",
        env_var=FAILOVER_STEAM_ID_ENV_VAR,
        value_type="steam_id",
    ),
    "daemon.tasks": ConfigKeySpec(
        key="daemon.tasks",
        default="",
        description=(
            f"Comma-separated background daemon tasks to run ({', '.join(DAEMON_VALID_TASKS)})."
        ),
        env_var=DAEMON_TASKS_ENV_VAR,
        value_type="daemon_tasks",
    ),
    "daemon.auto_accept_restore_focus": ConfigKeySpec(
        key="daemon.auto_accept_restore_focus",
        default=False,
        description="Restore previous window focus after daemon auto-accepts a match.",
        env_var=DAEMON_AUTO_ACCEPT_RESTORE_FOCUS_ENV_VAR,
        value_type="bool",
    ),
    "archive.profile_id": ConfigKeySpec(
        key="archive.profile_id",
        default="",
        description="Default player profile ID, Steam64 ID, or URL used by `dotacore archive` and the daemon `archive` task.",
        env_var=ARCHIVE_PROFILE_ID_ENV_VAR,
        value_type="profile_id",
    ),
    "archive.interval_hours": ConfigKeySpec(
        key="archive.interval_hours",
        default=ARCHIVE_INTERVAL_HOURS_DEFAULT,
        description="Default hours between background replay archive scans.",
        env_var=ARCHIVE_INTERVAL_HOURS_ENV_VAR,
        value_type="float",
        min_value=0.01,
        max_value=720.0,
    ),
    "archive.scan_limit": ConfigKeySpec(
        key="archive.scan_limit",
        default=ARCHIVE_MATCH_LIMIT_DEFAULT,
        description="Default number of recent matches to scan per archive cycle.",
        env_var=ARCHIVE_SCAN_LIMIT_ENV_VAR,
        value_type="int",
        min_value=1,
        max_value=100,
    ),
    "archive.dir": ConfigKeySpec(
        key="archive.dir",
        default=str(DEFAULT_REPLAY_DIR),
        description="Root directory for archived replays and downloads.json.",
        env_var=ARCHIVE_DIR_ENV_VAR,
        default_factory=lambda env: str(resolve_default_replay_dir(env)),
    ),
    "archive.no_parse": ConfigKeySpec(
        key="archive.no_parse",
        default=False,
        description="Skip OpenDota parse requests when replay info is missing during archiving.",
        env_var=ARCHIVE_NO_PARSE_ENV_VAR,
        value_type="bool",
    ),
}


@dataclass(frozen=True)
class ConfigEntry:
    """Resolved snapshot of a single configuration setting."""

    key: str
    value: Any
    default: Any
    source: str  # "env" | "config" | "default"
    description: str
    env_var: Optional[str] = None
    choices: Optional[Tuple[str, ...]] = None
    has_env_override: bool = False
    stored_value: Any = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "value": self.value,
            "default": self.default,
            "source": self.source,
            "description": self.description,
            "env_var": self.env_var,
            "choices": list(self.choices) if self.choices else None,
            "has_env_override": self.has_env_override,
            "stored_value": self.stored_value,
        }


def resolve_default_config_path(env: Optional[Mapping[str, str]] = None) -> Path:
    """Resolve the default user config path (~/.dotacore/config.yaml)."""
    source_env = env if env is not None else os.environ
    explicit_file = (source_env.get(CONFIG_ENV_FILE_VAR) or "").strip()
    if explicit_file:
        return Path(explicit_file).expanduser()
    explicit_dir = (source_env.get(CREDENTIALS_ENV_DIR_VAR) or "").strip()
    if explicit_dir:
        return Path(explicit_dir).expanduser() / CONFIG_FILENAME
    return DEFAULT_CONFIG_DIR / CONFIG_FILENAME


class AppConfigManager:
    """
    Manages persistent non-secret DotaCore settings via `redu_config_manager`.

    Resolution priority (read-only; env vars never overwrite saved config):
      1. Environment variable override (e.g. DOTACORE_API_PROVIDER)
      2. Persisted user config file (~/.dotacore/config.yaml)
      3. Built-in default
    """

    def __init__(
        self,
        config_path: Optional[Path] = None,
        *,
        env: Optional[Mapping[str, str]] = None,
    ):
        self.env: Mapping[str, str] = env if env is not None else os.environ
        self.config_path = (
            Path(config_path).expanduser()
            if config_path is not None
            else resolve_default_config_path(self.env)
        )

    def _open_store(self) -> ConfigManager:
        try:
            return ConfigManager(
                self.config_path,
                auto_create=True,
                encoding="utf-8",
                atomic_write=True,
            )
        except ValueError as exc:
            raise ConfigError(
                f"Failed loading config file '{self.config_path}': {exc}"
            ) from exc

    def get_spec(self, key: str) -> ConfigKeySpec:
        cleaned = key.strip().lower()
        spec = KNOWN_CONFIG_KEYS.get(cleaned)
        if spec is None:
            known = ", ".join(sorted(KNOWN_CONFIG_KEYS))
            raise ValueError(f"Unknown config key '{key}'. Known keys: {known}")
        return spec

    def validate_value(self, spec: ConfigKeySpec, raw_value: Any) -> Any:
        if spec.choices is not None:
            val = str(raw_value).strip().lower()
            if val not in spec.choices:
                allowed = ", ".join(spec.choices)
                raise ValueError(
                    f"Invalid value '{raw_value}' for '{spec.key}'. Expected one of: {allowed}"
                )
            return val
        if spec.value_type == "int":
            if isinstance(raw_value, bool):
                raise ValueError(f"Invalid integer value '{raw_value}' for '{spec.key}'.")
            try:
                ival = int(str(raw_value).strip())
            except (TypeError, ValueError) as exc:
                raise ValueError(
                    f"Invalid integer value '{raw_value}' for '{spec.key}'."
                ) from exc
            if spec.min_value is not None and ival < spec.min_value:
                raise ValueError(
                    f"Value '{ival}' for '{spec.key}' must be >= {int(spec.min_value)}."
                )
            if spec.max_value is not None and ival > spec.max_value:
                raise ValueError(
                    f"Value '{ival}' for '{spec.key}' must be <= {int(spec.max_value)}."
                )
            return ival
        if spec.value_type == "float":
            if isinstance(raw_value, bool):
                raise ValueError(f"Invalid numeric value '{raw_value}' for '{spec.key}'.")
            try:
                fval = float(str(raw_value).strip())
            except (TypeError, ValueError) as exc:
                raise ValueError(
                    f"Invalid numeric value '{raw_value}' for '{spec.key}'."
                ) from exc
            if spec.min_value is not None and fval < spec.min_value:
                raise ValueError(
                    f"Value '{fval}' for '{spec.key}' must be >= {spec.min_value:g}."
                )
            if spec.max_value is not None and fval > spec.max_value:
                raise ValueError(
                    f"Value '{fval}' for '{spec.key}' must be <= {spec.max_value:g}."
                )
            return fval
        if spec.value_type == "bool":
            if isinstance(raw_value, bool):
                return raw_value
            text = str(raw_value).strip().lower()
            if text in ("1", "true", "yes", "on"):
                return True
            if text in ("0", "false", "no", "off"):
                return False
            raise ValueError(
                f"Invalid boolean value '{raw_value}' for '{spec.key}'. "
                "Expected one of: true, false, 1, 0, yes, no, on, off."
            )
        if spec.value_type == "daemon_tasks":
            from .daemon import parse_daemon_tasks

            tasks = parse_daemon_tasks(str(raw_value))
            return ",".join(tasks)
        if spec.value_type == "profile_id":
            cleaned = str(raw_value).strip()
            if not cleaned:
                return ""
            from .game_finder import normalize_steam_id
            import re as _re

            # Accept player/profile URLs or raw 32-bit/64-bit IDs.
            url_match = _re.search(r"players/(\d+)", cleaned, _re.IGNORECASE)
            if url_match:
                return str(int(url_match.group(1)))
            steam64_url = _re.search(r"profiles/(\d{17})", cleaned, _re.IGNORECASE)
            if steam64_url:
                account_id, _steam64 = normalize_steam_id(steam64_url.group(1))
                return str(account_id)
            account_id, _steam64 = normalize_steam_id(cleaned)
            return str(account_id)
        if spec.value_type == "steam_id":
            cleaned = str(raw_value).strip()
            if not cleaned:
                return ""
            from .game_finder import normalize_steam_id

            normalize_steam_id(cleaned)
            return cleaned
        return str(raw_value).strip()

    def _resolve_default(self, spec: ConfigKeySpec) -> Any:
        if spec.default_factory is not None:
            return spec.default_factory(self.env)
        return spec.default

    def get_value(self, key: str, *, include_env: bool = True) -> Any:
        spec = self.get_spec(key)
        if include_env and spec.env_var:
            env_val = (self.env.get(spec.env_var) or "").strip()
            if env_val:
                return self.validate_value(spec, env_val)

        if self.config_path.is_file():
            store = self._open_store()
            if store.has_key(spec.key):
                stored = store.get_value(spec.key)
                if stored is not None:
                    return self.validate_value(spec, stored)

        return self._resolve_default(spec)

    def get_source(self, key: str, *, include_env: bool = True) -> str:
        spec = self.get_spec(key)
        if include_env and spec.env_var and (self.env.get(spec.env_var) or "").strip():
            return "env"
        if self.config_path.is_file():
            store = self._open_store()
            if store.has_key(spec.key) and store.get_value(spec.key) is not None:
                return "config"
        return "default"

    def set_value(self, key: str, value: Any) -> Any:
        spec = self.get_spec(key)
        validated = self.validate_value(spec, value)
        store = self._open_store()
        store.set_value("schema_version", CONFIG_SCHEMA_VERSION, save=False)
        store.set_value(spec.key, validated, save=False)
        try:
            store.save_config()
        except ValueError as exc:
            raise ConfigError(
                f"Failed saving config file '{self.config_path}': {exc}"
            ) from exc
        return validated

    def _prune_empty_parents(self, store: ConfigManager, key: str) -> None:
        parts = key.split(".")[:-1]
        while parts:
            parent_key = ".".join(parts)
            parent = store.get_value(parent_key)
            if isinstance(parent, dict) and not parent:
                store.delete_value(parent_key, save=False)
                parts.pop()
            else:
                break

    def unset_value(self, key: str) -> bool:
        spec = self.get_spec(key)
        if not self.config_path.is_file():
            return False
        store = self._open_store()
        removed = store.delete_value(spec.key, save=False)
        if not removed:
            return False
        self._prune_empty_parents(store, spec.key)
        try:
            store.save_config()
        except ValueError as exc:
            raise ConfigError(
                f"Failed updating config file '{self.config_path}': {exc}"
            ) from exc
        return True

    def list_entries(self) -> list[ConfigEntry]:
        store = self._open_store() if self.config_path.is_file() else None
        entries: list[ConfigEntry] = []
        for spec in KNOWN_CONFIG_KEYS.values():
            env_raw = (self.env.get(spec.env_var) or "").strip() if spec.env_var else ""
            has_env = bool(env_raw)
            stored_val = None
            has_stored = False
            if store is not None and store.has_key(spec.key):
                raw_stored = store.get_value(spec.key)
                if raw_stored is not None:
                    has_stored = True
                    stored_val = self.validate_value(spec, raw_stored)

            default_val = self._resolve_default(spec)
            if has_env:
                value = self.validate_value(spec, env_raw)
                source = "env"
            elif has_stored:
                value = stored_val
                source = "config"
            else:
                value = default_val
                source = "default"

            entries.append(
                ConfigEntry(
                    key=spec.key,
                    value=value,
                    default=default_val,
                    source=source,
                    description=spec.description,
                    env_var=spec.env_var,
                    choices=spec.choices,
                    has_env_override=has_env,
                    stored_value=stored_val,
                )
            )
        return entries

    def diagnostics(self) -> dict[str, Any]:
        exists = self.config_path.is_file()
        schema_version = None
        if exists:
            try:
                schema_version = self._open_store().get_value("schema_version")
            except ConfigError:
                schema_version = None
        return {
            "config_path": str(self.config_path),
            "config_exists": exists,
            "schema_version": schema_version,
        }
