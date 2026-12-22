"""CLI frontend implementation for DotaCore."""

from __future__ import annotations

from .app import CLIApp, run_cli
from .styles import Style, paint
from .ui import TerminalUI
from .watcher import MatchWatchRunner

__all__ = [
    "CLIApp",
    "MatchWatchRunner",
    "Style",
    "TerminalUI",
    "paint",
    "run_cli",
]
