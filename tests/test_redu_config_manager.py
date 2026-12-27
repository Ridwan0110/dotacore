from __future__ import annotations

import os
from pathlib import Path
import stat
import pytest

from dotacore.redu_config_manager import ConfigManager, supported_file_formats


def test_supported_formats_include_yaml_and_json():
    assert ".yaml" in supported_file_formats
    assert ".yml" in supported_file_formats
    assert ".json" in supported_file_formats


def test_missing_file_raises_unless_auto_create(tmp_path: Path):
    target = tmp_path / "missing.yaml"
    with pytest.raises(FileNotFoundError):
        ConfigManager(target)

    cfg = ConfigManager(target, auto_create=True)
    assert cfg.get_config_dict == {}
    assert not target.exists()


def test_unsupported_format_raises(tmp_path: Path):
    target = tmp_path / "config.ini"
    target.write_text("", encoding="utf-8")
    with pytest.raises(ValueError, match="Unsupported file format"):
        ConfigManager(target)


@pytest.mark.parametrize("filename", ["config.yaml", "config.yml", "config.json"])
def test_dot_notation_crud_and_reload(tmp_path: Path, filename: str):
    target = tmp_path / "nested" / filename
    cfg = ConfigManager(target, auto_create=True, atomic_write=True)

    cfg.set_value("api.stratz.token", "tok-üñîçødé-123", save=False)
    cfg.set_value("api.none_val", None, save=False)
    assert not target.exists()

    cfg.save_config()
    assert target.is_file()

    reloaded = ConfigManager(target)
    assert reloaded.has_key("api.stratz.token") is True
    assert reloaded.has_key("api.none_val") is True
    assert reloaded.has_key("api.missing") is False
    assert reloaded.get_value("api.stratz.token") == "tok-üñîçødé-123"
    assert reloaded.get_value("api.none_val", "fallback") is None
    assert reloaded.get_value("api.missing", "fallback") == "fallback"

    assert reloaded.delete_value("api.stratz.token") is True
    assert reloaded.delete_value("api.stratz.token") is False

    cfg.reload()
    assert cfg.has_key("api.stratz.token") is False
    assert cfg.has_key("api.none_val") is True


def test_replace_config_dict_allows_empty_dict(tmp_path: Path):
    target = tmp_path / "config.json"
    cfg = ConfigManager(target, auto_create=True)
    cfg.set_value("a.b", 1)
    assert cfg.has_key("a.b") is True

    cfg.replace_config_dict({}, save=True)
    reloaded = ConfigManager(target)
    assert reloaded.get_config_dict == {}


def test_invalid_root_type_raises(tmp_path: Path):
    target = tmp_path / "list.json"
    target.write_text("[1, 2, 3]\n", encoding="utf-8")
    with pytest.raises(ValueError, match="mapping/object"):
        ConfigManager(target)


def test_empty_key_rejected(tmp_path: Path):
    cfg = ConfigManager(tmp_path / "cfg.json", auto_create=True)
    with pytest.raises(ValueError, match="cannot be empty"):
        cfg.set_value("", "val")


def test_corrupt_json_and_yaml_raise_value_error(tmp_path: Path):
    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(ValueError, match="Error loading JSON"):
        ConfigManager(bad_json)

    bad_yaml = tmp_path / "bad.yaml"
    bad_yaml.write_text("key: [unclosed\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Error loading YAML"):
        ConfigManager(bad_yaml)


@pytest.mark.skipif(os.name == "nt", reason="POSIX mode bits are not enforced on Windows")
def test_posix_file_mode_0600_applied(tmp_path: Path):
    target = tmp_path / "secret.json"
    cfg = ConfigManager(target, auto_create=True, file_mode=0o600, atomic_write=True)
    cfg.set_value("k", "v")
    mode = stat.S_IMODE(target.stat().st_mode)
    assert mode == 0o600
