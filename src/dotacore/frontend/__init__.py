"""Frontend package for DotaCore."""

from __future__ import annotations

from .cli import CLIApp, Style, TerminalUI, paint, run_cli
from .registry import (
    UIRegistration,
    get_capability_matrix,
    get_ui,
    get_ui_capabilities,
    get_ui_metadata,
    launch_ui,
    list_uis,
    register_ui,
    unregister_ui,
    validate_frontend_capabilities,
)

__all__ = [
    "CLIApp",
    "Style",
    "TerminalUI",
    "UIRegistration",
    "get_capability_matrix",
    "get_ui",
    "get_ui_capabilities",
    "get_ui_metadata",
    "launch_ui",
    "list_uis",
    "paint",
    "register_ui",
    "run_cli",
    "unregister_ui",
    "validate_frontend_capabilities",
]
