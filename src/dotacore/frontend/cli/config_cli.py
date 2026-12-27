"""CLI handlers for the `dotacore config` subcommand group."""

from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Optional

from dotacore.backend.service import DotaCoreService
from dotacore.backend.settings import KNOWN_CONFIG_KEYS, AppConfigManager, ConfigError
from .styles import Style, paint
from .ui import TerminalUI


class ConfigCLI:
    """Executes `config get|set|unset|list` commands against ~/.dotacore/config.yaml."""

    def __init__(
        self,
        ui: TerminalUI,
        service: Optional[DotaCoreService] = None,
        *,
        config_path: Optional[Path] = None,
    ):
        self.ui = ui
        if service is not None:
            self.service = service
        else:
            cfg = AppConfigManager(config_path=config_path)
            self.service = DotaCoreService(config=cfg)

    @property
    def config(self) -> AppConfigManager:
        return self.service.config

    def get_command(self, key: str, *, as_json: bool = False) -> int:
        try:
            spec = self.config.get_spec(key)
            value = self.service.get_config(spec.key)
            source = self.config.get_source(spec.key)
        except ValueError as exc:
            self.ui.print_error(str(exc))
            return 2
        except ConfigError as exc:
            self.ui.print_error(str(exc))
            return 1

        if as_json:
            payload = {
                "schema_version": 1,
                "key": spec.key,
                "value": value,
                "source": source,
                "default": spec.default,
                "env_var": spec.env_var,
            }
            sys.stdout.write(json.dumps(payload, indent=2) + "\n")
            return 0

        self.ui.print_info(f"{spec.key} = {value} (source: {source})")
        return 0

    def set_command(self, key: str, value: str) -> int:
        try:
            spec = self.config.get_spec(key)
            saved = self.service.set_config(spec.key, value)
        except ValueError as exc:
            self.ui.print_error(str(exc))
            return 2
        except ConfigError as exc:
            self.ui.print_error(str(exc))
            return 1

        self.ui.print_success(
            f"Set '{spec.key}' = '{saved}' in {self.config.config_path}."
        )
        if spec.env_var and (self.config.env.get(spec.env_var) or "").strip():
            self.ui.print_warning(
                f"Note: {spec.env_var} is currently set in the environment and overrides the saved value."
            )
        return 0

    def unset_command(self, key: str) -> int:
        try:
            spec = self.config.get_spec(key)
            removed = self.service.unset_config(spec.key)
        except ValueError as exc:
            self.ui.print_error(str(exc))
            return 2
        except ConfigError as exc:
            self.ui.print_error(str(exc))
            return 1

        if removed:
            self.ui.print_success(
                f"Reset '{spec.key}' to default ('{spec.default}')."
            )
        else:
            self.ui.print_info(
                f"'{spec.key}' was not set in {self.config.config_path} (default: '{spec.default}')."
            )

        if spec.env_var and (self.config.env.get(spec.env_var) or "").strip():
            self.ui.print_warning(
                f"Note: {spec.env_var} environment variable is still set in this shell."
            )
        return 0

    def list_command(self, *, as_json: bool = False) -> int:
        try:
            entries = self.service.list_config_entries()
            diag = self.config.diagnostics()
        except (ValueError, ConfigError) as exc:
            self.ui.print_error(str(exc))
            return 1

        if as_json:
            payload = {
                "schema_version": 1,
                "storage": diag,
                "settings": [e.to_dict() for e in entries],
            }
            sys.stdout.write(json.dumps(payload, indent=2) + "\n")
            return 0

        self.ui.print_section("Configuration")
        state = "exists" if diag["config_exists"] else "not created"
        self.ui.print_info(f"Config file: {diag['config_path']} ({state})")

        sep = paint("-" * 86, Style.GRAY)
        print(f"\n{sep}")
        print(f"{'KEY':<18} {'VALUE':<12} {'DEFAULT':<12} {'SOURCE':<10} {'ENV VAR'}")
        print(sep)
        for entry in entries:
            val_text = paint(str(entry.value), Style.GREEN)
            val_pad = 12 + len(val_text) - len(str(entry.value))
            note = ""
            if entry.has_env_override and entry.stored_value is not None:
                note = paint(" (overrides saved)", Style.CYAN)
            print(
                f"{entry.key:<18} {val_text:<{val_pad}} {str(entry.default):<12} "
                f"{entry.source:<10} {entry.env_var or '-'}{note}"
            )
        print(sep)
        return 0


def known_config_choices() -> list[str]:
    """Return sorted list of valid configuration keys for CLI choices."""
    return sorted(KNOWN_CONFIG_KEYS.keys())
