from __future__ import annotations

import inspect
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from dotacore.backend.capabilities import (
    CAPABILITY_ATTR,
    INTROSPECTION_METHODS,
    capability,
    collect_capability_specs,
)
from dotacore.backend.interfaces import BaseUI
from dotacore.backend.models import MatchDetails
from dotacore.backend.service import DotaCoreService
from dotacore.frontend.registry import (
    get_capability_matrix,
    get_ui_capabilities,
    register_ui,
    unregister_ui,
    validate_frontend_capabilities,
)


def _make_minimal_base_ui_cls():
    class MinimalUI(BaseUI):
        def show_banner(self) -> None: pass
        def print_section(self, title: str) -> None: pass
        def print_info(self, message: str) -> None: pass
        def print_success(self, message: str) -> None: pass
        def print_warning(self, message: str) -> None: pass
        def print_error(self, message: str) -> None: pass
        def prompt_match_input(self): return None
        def display_match_card(self, match: MatchDetails) -> None: pass
        def prompt_confirm(self, prompt_text: str, default: bool = True) -> bool: return False
        def prompt_input(self, prompt_text: str, default=None) -> str: return ""
        def display_scoreboard(self, match: MatchDetails) -> None: pass
        def render_download_progress(self, *args, **kwargs) -> None: pass
        def render_parse_tick(self, elapsed_sec: int) -> None: pass
        def format_bytes(self, num_bytes: float) -> str: return "0 KB"

    return MinimalUI


def test_all_service_methods_declare_capability():
    untagged = []
    for name, attr in DotaCoreService.__dict__.items():
        if name.startswith("_") or name in INTROSPECTION_METHODS:
            continue
        if not callable(attr):
            continue
        if getattr(attr, CAPABILITY_ATTR, None) is None:
            untagged.append(name)

    assert not untagged, (
        "Public DotaCoreService methods missing @capability(...) decorator: "
        + ", ".join(sorted(untagged))
    )


def test_capability_specs_integrity():
    specs = collect_capability_specs(DotaCoreService)
    assert len(specs) >= 10

    seen_ids = set()
    for cap_id, spec in specs.items():
        assert cap_id == spec.id
        assert cap_id not in seen_ids
        seen_ids.add(cap_id)
        assert "." in cap_id
        assert cap_id.startswith(f"{spec.domain}.")
        assert spec.name.strip()
        assert spec.description.strip()
        assert len(spec.methods) >= 1
        if spec.replaced_by is not None:
            assert spec.replaced_by in specs


def test_capability_validation_errors():
    with pytest.raises(ValueError):
        capability("invalid_without_dot")

    class MissingPrimary:
        @capability("demo.only_secondary")
        def helper(self):
            pass

    with pytest.raises(ValueError, match="missing primary metadata"):
        collect_capability_specs(MissingPrimary)

    class DuplicatePrimary:
        @capability("demo.dup", name="One", domain="demo", description="First")
        def one(self):
            pass

        @capability("demo.dup", name="Two", domain="demo", description="Second")
        def two(self):
            pass

    with pytest.raises(ValueError, match="multiple methods"):
        collect_capability_specs(DuplicatePrimary)


def test_service_get_capabilities_static_mode():
    service = DotaCoreService()
    caps = service.get_capabilities(check_runtime=False)
    by_id = {c.id: c for c in caps}

    assert "replays.parse" in by_id
    parse_methods = [m.name for m in by_id["replays.parse"].methods]
    assert parse_methods == ["trigger_parse_job", "wait_for_parse"]
    assert all(c.available is None for c in caps)
    assert service.supports("matches.fetch") is True
    assert service.supports("nonexistent.cap") is False


def test_service_runtime_probes_reflect_environment():
    service = DotaCoreService(api_key="test-key")

    with patch("dotacore.backend.capabilities.is_zstd_available", return_value=False), patch.object(
        service, "find_game_installation", return_value=None
    ):
        assert service.supports("replays.decompress", check_runtime=True) is False
        assert service.supports("game.copy_replay", check_runtime=True) is False
        assert service.supports("game.compatibility", check_runtime=True) is False
        assert service.supports("matches.fetch", check_runtime=True) is True

        manifest = service.export_capabilities_manifest(check_runtime=True)
        serialized = json.dumps(manifest)
        parsed = json.loads(serialized)

        assert parsed["schema_version"] == 1
        assert parsed["environment"]["has_api_key"] is True
        assert parsed["environment"]["zstd_available"] is False
        assert parsed["environment"]["dota_installation_found"] is False

        caps_by_id = {c["id"]: c for c in parsed["capabilities"]}
        assert caps_by_id["replays.decompress"]["unavailable_reason"]
        assert caps_by_id["game.copy_replay"]["unavailable_reason"]

    with patch("dotacore.backend.capabilities.is_zstd_available", return_value=True), patch.object(
        service, "find_game_installation", return_value=Path("/fake/dota")
    ):
        assert service.supports("replays.decompress", check_runtime=True) is True
        assert service.supports("game.copy_replay", check_runtime=True) is True
        assert service.supports("game.compatibility", check_runtime=True) is True


def test_builtin_frontends_validate_cleanly():
    cli_caps = get_ui_capabilities("cli")
    assert cli_caps is not None
    assert "players.history" in cli_caps
    assert validate_frontend_capabilities() == {}

    matrix = get_capability_matrix()
    for cap_id in collect_capability_specs(DotaCoreService):
        assert matrix[cap_id]["cli"] == "supported"


def test_frontend_missing_hook_and_unknown_capability_detected():
    MinimalUI = _make_minimal_base_ui_cls()
    register_ui(
        "test_incomplete_ui",
        MinimalUI,
        capabilities={"matches.fetch", "players.history", "unknown.feature"},
    )
    try:
        errors = validate_frontend_capabilities(ui_names=["test_incomplete_ui"])
        assert "test_incomplete_ui" in errors
        joined = "\n".join(errors["test_incomplete_ui"])
        assert "unknown.feature" in joined
        assert "display_profile_matches" in joined
        assert "prompt_profile_match_selection" in joined

        matrix = get_capability_matrix()
        assert matrix["matches.fetch"]["test_incomplete_ui"] == "supported"
        assert matrix["players.history"]["test_incomplete_ui"] == "invalid"
        assert matrix["replays.download"]["test_incomplete_ui"] == "missing"
        assert matrix["unknown.feature"]["test_incomplete_ui"] == "invalid"
    finally:
        unregister_ui("test_incomplete_ui")


def test_frontend_undeclared_capabilities_in_matrix():
    MinimalUI = _make_minimal_base_ui_cls()
    register_ui("test_undeclared_ui", MinimalUI)
    try:
        assert get_ui_capabilities("test_undeclared_ui") is None
        assert validate_frontend_capabilities(ui_names=["test_undeclared_ui"]) == {}
        matrix = get_capability_matrix()
        assert matrix["matches.fetch"]["test_undeclared_ui"] == "undeclared"
    finally:
        unregister_ui("test_undeclared_ui")


def test_backend_capabilities_doc_is_up_to_date():
    from scripts.generate_capabilities import DEFAULT_DOC_PATH, generate_markdown

    assert DEFAULT_DOC_PATH.is_file(), (
        f"{DEFAULT_DOC_PATH} is missing. Run: python scripts/generate_capabilities.py"
    )
    existing = DEFAULT_DOC_PATH.read_text(encoding="utf-8").replace("\r\n", "\n").replace("\r", "\n")
    expected = generate_markdown().replace("\r\n", "\n").replace("\r", "\n")
    assert existing == expected, (
        "docs/Backend Capabilities.md is out of date. "
        "Run: python scripts/generate_capabilities.py"
    )
