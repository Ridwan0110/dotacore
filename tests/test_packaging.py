"""Tests for wheel packaging layout, dynamic version, and config-dir paths."""

from __future__ import annotations

from importlib.metadata import version
from pathlib import Path

import dotacore
from dotacore.backend import config as backend_config
from dotacore.backend.api.opendota import OpenDotaClient
from dotacore.backend.api.stratz import StratzClient
from dotacore.backend.downloads_store import DownloadsStore


def test_version_matches_installed_metadata():
    expected = version("dotacore")
    assert dotacore.__version__ == expected
    assert backend_config.APP_VERSION == expected


def test_default_cache_and_replay_dirs_use_config_dir(tmp_path: Path, monkeypatch):
    cfg_dir = tmp_path / "custom_dotacore"
    monkeypatch.setenv(backend_config.CREDENTIALS_ENV_DIR_VAR, str(cfg_dir))

    assert backend_config.resolve_default_config_dir() == cfg_dir
    assert backend_config.resolve_default_cache_dir() == cfg_dir / "cache"
    assert backend_config.resolve_default_replay_dir() == cfg_dir / "replays"

    # API caches must point under config/cache, never inside the package directory.
    assert OpenDotaClient()._cache_file == cfg_dir / "cache" / backend_config.OPENDOTA_CACHE_FILENAME
    assert StratzClient()._cache_file == cfg_dir / "cache" / backend_config.STRATZ_CACHE_FILENAME

    # DownloadsStore defaults to config/replays regardless of current working directory.
    monkeypatch.chdir(tmp_path)
    assert DownloadsStore().root_dir == cfg_dir / "replays"


def test_default_dirs_without_env_override():
    env = {}
    assert backend_config.resolve_default_config_dir(env) == backend_config.DEFAULT_CONFIG_DIR
    assert backend_config.resolve_default_cache_dir(env) == backend_config.DEFAULT_CONFIG_DIR / "cache"
    assert backend_config.resolve_default_replay_dir(env) == backend_config.DEFAULT_CONFIG_DIR / "replays"
