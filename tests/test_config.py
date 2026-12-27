from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from dotacore.backend.config import API_PROVIDER_ENV_VAR
from dotacore.backend.settings import AppConfigManager, ConfigError, resolve_default_config_path
import dotacore.cli as dotacore
from dotacore.frontend.cli.config_cli import ConfigCLI
from dotacore.frontend.cli.ui import TerminalUI


def test_resolve_default_config_path_uses_yaml():
    p_default = resolve_default_config_path({})
    assert p_default.name == "config.yaml"
    assert p_default.parent.name == ".dotacore"

    p_dir = resolve_default_config_path({"DOTACORE_CONFIG_DIR": "/tmp/dc"})
    assert p_dir == Path("/tmp/dc") / "config.yaml"

    p_file = resolve_default_config_path(
        {"DOTACORE_CONFIG_DIR": "/tmp/dc", "DOTACORE_CONFIG_FILE": "/tmp/custom.json"}
    )
    assert p_file == Path("/tmp/custom.json")


def test_app_config_manager_crud_env_override_and_validation(tmp_path: Path):
    cfg_path = tmp_path / "config.yaml"
    env: dict[str, str] = {}
    cfg = AppConfigManager(config_path=cfg_path, env=env)

    # Defaults when file doesn't exist
    assert cfg.get_value("api.provider") == "opendota"
    assert cfg.get_source("api.provider") == "default"
    assert not cfg_path.exists()

    # Persist stratz into YAML file
    assert cfg.set_value("api.provider", "STRATZ") == "stratz"
    assert cfg_path.is_file()
    raw = cfg_path.read_text(encoding="utf-8")
    assert "provider: stratz" in raw
    assert "schema_version: 1" in raw
    assert cfg.get_value("api.provider") == "stratz"
    assert cfg.get_source("api.provider") == "config"

    # Env override takes priority WITHOUT mutating YAML file
    env[API_PROVIDER_ENV_VAR] = "opendota"
    assert cfg.get_value("api.provider") == "opendota"
    assert cfg.get_source("api.provider") == "env"
    entries = {e.key: e for e in cfg.list_entries()}
    assert entries["api.provider"].stored_value == "stratz"
    assert entries["api.provider"].has_env_override is True

    # Invalid choice or unknown key fails clearly
    with pytest.raises(ValueError, match="Invalid value"):
        cfg.set_value("api.provider", "dotabuff")
    with pytest.raises(ValueError, match="Unknown config key"):
        cfg.get_value("unknown.key")

    # Unset removes key & prunes empty `api:` section
    assert cfg.unset_value("api.provider") is True
    assert cfg.unset_value("api.provider") is False
    assert "api:" not in cfg_path.read_text(encoding="utf-8")
    assert cfg.get_source("api.provider", include_env=False) == "default"


def test_app_config_manager_corrupt_yaml_raises_config_error(tmp_path: Path):
    cfg_path = tmp_path / "config.yaml"
    cfg_path.write_text("api: [broken\n", encoding="utf-8")
    cfg = AppConfigManager(config_path=cfg_path, env={})
    with pytest.raises(ConfigError):
        cfg.get_value("api.provider")


def test_config_cli_commands_and_json_output(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    cfg_path = tmp_path / "config.yaml"
    cfg = AppConfigManager(config_path=cfg_path, env={})
    from dotacore.backend.service import DotaCoreService

    svc = DotaCoreService(config=cfg)
    cli = ConfigCLI(ui=TerminalUI(), service=svc)

    assert cli.list_command(as_json=True) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["settings"][0]["key"] == "api.provider"
    assert payload["settings"][0]["value"] == "opendota"
    assert payload["settings"][0]["source"] == "default"

    assert cli.set_command("api.provider", "stratz") == 0
    capsys.readouterr()  # clear set output before asserting JSON

    assert cli.get_command("api.provider", as_json=True) == 0
    got = json.loads(capsys.readouterr().out)
    assert got["value"] == "stratz"
    assert got["source"] == "config"

    assert cli.unset_command("api.provider") == 0
    assert cfg.get_value("api.provider") == "opendota"


def test_dotacore_cli_config_subcommand_and_provider_flag(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
):
    cfg_path = tmp_path / "user.yaml"
    assert dotacore.main(["cfg", "set", "api.provider", "stratz", "--config-path", str(cfg_path)]) == 0
    assert dotacore.main(["config", "get", "api.provider", "--config-path", str(cfg_path), "--json"]) == 0
    out_lines = capsys.readouterr().out
    assert '"value": "stratz"' in out_lines

    assert dotacore.main(["config"]) == 0
    help_out = capsys.readouterr().out
    assert "Examples:" not in help_out
    assert "--examples" in help_out

    assert dotacore.main(["config", "--examples"]) == 0
    examples_out = capsys.readouterr().out
    assert "api.provider" in examples_out

    # --provider flag passes provider_name to launch_ui
    with patch("dotacore.cli.launch_ui", return_value=0) as mock_launch:
        assert dotacore.main(["match", "--provider", "stratz", "-m", "123456"]) == 0
        assert mock_launch.call_args.kwargs["provider_name"] == "stratz"

    # --provider works inside archive subcommand too
    with patch("dotacore.cli.MatchWatchRunner") as mock_runner_cls:
        mock_runner_cls.return_value.run.return_value = 0
        assert dotacore.main(["archive", "-p", "86745124", "--watch", "--provider", "stratz"]) == 0
