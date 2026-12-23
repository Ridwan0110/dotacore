"""Shared pytest fixtures ensuring tests never depend on user ~/.dotacore/config.yaml."""

from __future__ import annotations

from pathlib import Path
import pytest

from backend.config import CONFIG_ENV_FILE_VAR


@pytest.fixture(autouse=True)
def _isolate_user_config_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Point DOTACORE_CONFIG_FILE at an isolated temp path for every test."""
    monkeypatch.setenv(CONFIG_ENV_FILE_VAR, str(tmp_path / "_isolated_dotacore_config.yaml"))
