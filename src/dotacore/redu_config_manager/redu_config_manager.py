"""
A simple, hardened configuration manager that reads and controls YAML/JSON
configuration files and provides methods to access key-values programmatically.

Vendored from https://github.com/Ridwan0110/redu_config_manager (v1.1.0) and
enhanced for DotaCore with JSON support, UTF-8 encoding, atomic writes,
optional POSIX file permissions, auto-creation, and key existence/deletion.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
from typing import Any, Dict, Optional, Union

try:
    import yaml
except ImportError:  # pragma: no cover - pyyaml is in requirements.txt
    yaml = None  # type: ignore[assignment]

__version__ = "1.2.0"

supported_file_formats = (".yaml", ".yml", ".json")


class ConfigManager:
    """Manage dot-notation key-value configuration stored in a YAML or JSON file."""

    def __init__(
        self,
        config_path: Union[str, Path],
        ignore_file_format: bool = False,
        *,
        auto_create: bool = False,
        file_mode: Optional[int] = None,
        encoding: str = "utf-8",
        atomic_write: bool = True,
    ):
        """
        Initialize the ConfigManager instance.

        Args:
            config_path: Path to the configuration file.
            ignore_file_format: If True, skip suffix checks and treat unknown suffixes as YAML.
            auto_create: If True, start with an empty dict when the file does not exist yet
                instead of raising FileNotFoundError.
            file_mode: Optional POSIX permission bits (e.g. 0o600) applied on save.
            encoding: Text encoding used for file I/O (defaults to UTF-8).
            atomic_write: If True, write to a temp file and atomically replace target.
        """
        self.config_path = Path(config_path)
        self.ignore_file_format = ignore_file_format
        self.auto_create = auto_create
        self.file_mode = file_mode
        self.encoding = encoding
        self.atomic_write = atomic_write

        if not ignore_file_format:
            self._check_file_format()

        self._config: Dict[str, Any] = {}
        self._load_config()

    def __repr__(self) -> str:
        return f"ConfigManager(config_path={self.config_path}, address={hex(id(self))})"

    @property
    def _is_json(self) -> bool:
        return self.config_path.suffix.lower() == ".json"

    def _check_file_format(self) -> None:
        """Raise ValueError if the configuration file suffix is unsupported."""
        if self.config_path.suffix.lower() not in supported_file_formats:
            raise ValueError(
                f"Unsupported file format: {self.config_path.suffix}. "
                f"Supported formats are: {supported_file_formats}"
            )

    def _require_yaml(self) -> Any:
        if yaml is None:
            raise ImportError(
                "PyYAML is required for YAML configuration files. Install 'pyyaml'."
            )
        return yaml

    def _load_config(self) -> None:
        """Load the configuration file into memory."""
        if not self.config_path.exists():
            if self.auto_create:
                self._config = {}
                return
            raise FileNotFoundError(f"Config file not found: {self.config_path}")

        try:
            raw_text = self.config_path.read_text(encoding=self.encoding)
        except OSError as exc:
            raise ValueError(f"Error reading config file '{self.config_path}': {exc}") from exc

        if not raw_text.strip():
            self._config = {}
            return

        if self._is_json:
            try:
                loaded = json.loads(raw_text)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Error loading JSON file: {exc}") from exc
        else:
            yaml_mod = self._require_yaml()
            try:
                loaded = yaml_mod.safe_load(raw_text)
            except yaml_mod.YAMLError as exc:
                raise ValueError(f"Error loading YAML file: {exc}") from exc

        if loaded is None:
            self._config = {}
        elif not isinstance(loaded, dict):
            raise ValueError(
                f"Configuration root in '{self.config_path}' must be a mapping/object."
            )
        else:
            self._config = loaded

    def reload(self) -> None:
        """Reload configuration from disk, replacing the in-memory mapping."""
        self._load_config()

    def _serialize(self) -> str:
        if self._is_json:
            return json.dumps(self._config, indent=2, sort_keys=True) + "\n"
        yaml_mod = self._require_yaml()
        dumped = yaml_mod.safe_dump(self._config, sort_keys=False, allow_unicode=True)
        return dumped if dumped.endswith("\n") else dumped + "\n"

    def _apply_file_mode(self, path: Path) -> None:
        if self.file_mode is not None and os.name != "nt":
            os.chmod(path, self.file_mode)

    def save_config(self) -> None:
        """Persist the in-memory configuration dictionary to disk."""
        payload = self._serialize()
        parent = self.config_path.parent

        try:
            parent.mkdir(parents=True, exist_ok=True)
            if self.atomic_write:
                fd, tmp_name = tempfile.mkstemp(
                    dir=str(parent),
                    prefix=f".{self.config_path.name}.",
                    suffix=".tmp",
                )
                tmp_path = Path(tmp_name)
                try:
                    if self.file_mode is not None and os.name != "nt":
                        os.fchmod(fd, self.file_mode)
                    with os.fdopen(fd, "w", encoding=self.encoding, newline="\n") as handle:
                        handle.write(payload)
                        handle.flush()
                        os.fsync(handle.fileno())
                    os.replace(tmp_path, self.config_path)
                except BaseException:
                    tmp_path.unlink(missing_ok=True)
                    raise
            else:
                with open(self.config_path, "w", encoding=self.encoding, newline="\n") as handle:
                    handle.write(payload)
                self._apply_file_mode(self.config_path)
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError(f"Error saving config file '{self.config_path}': {exc}") from exc

    def has_key(self, key: str) -> bool:
        """Return True if the dot-separated key exists in the configuration."""
        if not key:
            return False
        current: Any = self._config
        for part in key.split("."):
            if isinstance(current, dict) and part in current:
                current = current[part]
            else:
                return False
        return True

    def get_value(self, key: str, default: Any = None) -> Any:
        """Get a configuration value by dot-separated key, or `default` if missing."""
        if not key:
            return default
        current: Any = self._config
        for part in key.split("."):
            if isinstance(current, dict) and part in current:
                current = current[part]
            else:
                return default
        return current

    def set_value(self, key: str, value: Any, save: bool = True) -> None:
        """Set a dot-separated configuration value, creating nested dicts as needed."""
        if not key:
            raise ValueError("Configuration key cannot be empty.")
        keys = key.split(".")
        config: Dict[str, Any] = self._config
        for part in keys[:-1]:
            existing = config.get(part)
            if not isinstance(existing, dict):
                existing = {}
                config[part] = existing
            config = existing
        config[keys[-1]] = value
        if save:
            self.save_config()

    def delete_value(self, key: str, save: bool = True) -> bool:
        """
        Delete a dot-separated key from the configuration.

        Returns True if the key existed and was removed, False otherwise.
        """
        if not key:
            return False
        keys = key.split(".")
        current: Any = self._config
        for part in keys[:-1]:
            if isinstance(current, dict) and part in current:
                current = current[part]
            else:
                return False
        if not isinstance(current, dict) or keys[-1] not in current:
            return False
        del current[keys[-1]]
        if save:
            self.save_config()
        return True

    @property
    def get_config_dict(self) -> Dict[str, Any]:
        """Return the in-memory configuration dictionary."""
        return self._config

    def replace_config_dict(self, config_dict: Dict[str, Any], save: bool = False) -> None:
        """Replace in-memory configuration with `config_dict` (must be a dict)."""
        if not isinstance(config_dict, dict):
            return
        self._config = dict(config_dict)
        if save:
            self.save_config()
