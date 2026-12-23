"""Persistent user configuration manager backed by vendored `redu_config_manager`."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
from typing import Any, Mapping, Optional, Tuple

from redu_config_manager import ConfigManager

from .config import (
    API_PROVIDER_ENV_VAR,
    CONFIG_ENV_FILE_VAR,
    CONFIG_FILENAME,
    CREDENTIALS_ENV_DIR_VAR,
    DEFAULT_API_PROVIDER,
    DEFAULT_CONFIG_DIR,
    SUPPORTED_API_PROVIDERS,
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


KNOWN_CONFIG_KEYS: dict[str, ConfigKeySpec] = {
    "api.provider": ConfigKeySpec(
        key="api.provider",
        default=DEFAULT_API_PROVIDER,
        description="Active Dota 2 match data API provider.",
        env_var=API_PROVIDER_ENV_VAR,
        choices=SUPPORTED_API_PROVIDERS,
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
        return raw_value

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

        return spec.default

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

            if has_env:
                value = self.validate_value(spec, env_raw)
                source = "env"
            elif has_stored:
                value = stored_val
                source = "config"
            else:
                value = spec.default
                source = "default"

            entries.append(
                ConfigEntry(
                    key=spec.key,
                    value=value,
                    default=spec.default,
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
