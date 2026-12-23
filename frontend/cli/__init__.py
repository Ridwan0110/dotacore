"""CLI frontend implementation for DotaCore."""

from __future__ import annotations

from .app import CLIApp, run_cli
from .archives import ArchivesCLI
from .styles import Style, paint
from .ui import TerminalUI
from .watcher import MatchWatchRunner

__all__ = [
    "ArchivesCLI",
    "CLIApp",
    "MatchWatchRunner",
    "Style",
    "TerminalUI",
    "paint",
    "run_cli",
]
