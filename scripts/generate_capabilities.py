#!/usr/bin/env python3
"""Generate docs/Backend Capabilities.md or a JSON manifest from live DotaCore capabilities."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Dict, List, Optional

ROOT_DIR = Path(__file__).resolve().parent.parent
SRC_DIR = ROOT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from dotacore.backend.capabilities import CapabilityInfo, resolve_capabilities  # noqa: E402
from dotacore.backend.service import DotaCoreService  # noqa: E402
from dotacore.frontend.registry import get_capability_matrix, list_uis  # noqa: E402

DEFAULT_DOC_PATH = ROOT_DIR / "docs" / "Backend Capabilities.md"


def _escape_md(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ").strip()


def render_markdown(
    capabilities: List[CapabilityInfo],
    ui_names: List[str],
    matrix: Dict[str, Dict[str, str]],
) -> str:
    """Render deterministic Markdown documentation for implemented backend capabilities."""
    lines: List[str] = [
        "# Backend Capabilities",
        "",
        "> **Auto-generated file — do not edit manually.**  ",
        "> Source of truth: `@capability` annotations on `dotacore.backend.service.DotaCoreService` "
        "and declarations in `dotacore.frontend.registry`.  ",
        "> Regenerate with: `python scripts/generate_capabilities.py`",
        "",
        "This document tracks all **implemented** backend capabilities, their Python API "
        "signatures, runtime prerequisites, and coverage across registered frontends.",
        "",
        "## Overview",
        "",
        "| Capability ID | Domain | Status | Methods | Runtime Probe |",
        "| --- | --- | --- | --- | --- |",
    ]

    for cap in capabilities:
        method_list = ", ".join(f"`{m.name}`" for m in cap.methods)
        probe_label = "Yes" if cap.has_probe else "No"
        lines.append(
            f"| `{cap.id}` | `{cap.domain}` | `{cap.status.value}` | {method_list} | {probe_label} |"
        )

    lines.extend(["", "## Frontend Coverage Matrix", ""])
    if ui_names:
        header = "| Capability ID | " + " | ".join(f"`{name}`" for name in ui_names) + " |"
        sep = "| --- | " + " | ".join("---" for _ in ui_names) + " |"
        lines.extend([header, sep])
        for cap_id, row in matrix.items():
            cells = " | ".join(f"`{row.get(name, 'missing')}`" for name in ui_names)
            lines.append(f"| `{cap_id}` | {cells} |")
    else:
        lines.append("> **NOTE:** No frontends are currently registered.")

    lines.extend(["", "## Capability Details", ""])

    by_domain: Dict[str, List[CapabilityInfo]] = {}
    for cap in capabilities:
        by_domain.setdefault(cap.domain, []).append(cap)

    for domain, domain_caps in by_domain.items():
        lines.append(f"### Domain: `{domain}`")
        lines.append("")
        for cap in domain_caps:
            lines.append(f"#### `{cap.id}` — {cap.name}")
            lines.append("")
            lines.append(f"{cap.description}")
            lines.append("")
            lines.append(f"- **Status:** `{cap.status.value}`")
            if cap.since:
                lines.append(f"- **Since:** `{cap.since}`")
            if cap.deprecated_reason:
                lines.append(f"- **Deprecated reason:** {cap.deprecated_reason}")
            if cap.replaced_by:
                lines.append(f"- **Replaced by:** `{cap.replaced_by}`")
            if cap.required_ui_hooks:
                hooks = ", ".join(f"`{h}`" for h in cap.required_ui_hooks)
                lines.append(f"- **Required `BaseUI` hooks:** {hooks}")
            if cap.runtime_note:
                lines.append(f"- **Runtime condition:** {cap.runtime_note}")
            lines.append(f"- **Runtime probe attached:** {'Yes' if cap.has_probe else 'No'}")
            lines.append("- **Methods:**")
            for method in cap.methods:
                summary = f" — {_escape_md(method.summary)}" if method.summary else ""
                lines.append(f"  - `{method.name}{method.signature}`{summary}")
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def generate_markdown() -> str:
    """Build the full Markdown documentation from live code registries."""
    caps = resolve_capabilities(DotaCoreService, check_runtime=False)
    ui_names = list_uis()
    matrix = get_capability_matrix(DotaCoreService)
    return render_markdown(caps, ui_names, matrix)


def _normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate DotaCore backend capability documentation or JSON manifest."
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_DOC_PATH,
        help="Destination path for generated output (default: docs/Backend Capabilities.md).",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify that the existing Markdown file matches live capabilities without modifying it.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output a machine-readable JSON capability manifest to stdout (or --output if specified).",
    )
    parser.add_argument(
        "--check-runtime",
        action="store_true",
        help="Run local runtime probes when exporting --json.",
    )
    args = parser.parse_args(argv)

    if args.json:
        service = DotaCoreService()
        manifest = service.export_capabilities_manifest(check_runtime=args.check_runtime)
        payload = json.dumps(manifest, indent=2) + "\n"
        if args.output != DEFAULT_DOC_PATH:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(payload, encoding="utf-8", newline="\n")
        else:
            sys.stdout.write(payload)
        return 0

    rendered = generate_markdown()

    if args.check:
        if not args.output.is_file():
            sys.stderr.write(
                f"ERROR: {args.output} does not exist. "
                "Run: python scripts/generate_capabilities.py\n"
            )
            return 1
        existing = _normalize_newlines(args.output.read_text(encoding="utf-8"))
        if existing != _normalize_newlines(rendered):
            sys.stderr.write(
                f"ERROR: {args.output} is out of date. "
                "Run: python scripts/generate_capabilities.py\n"
            )
            return 1
        return 0

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(rendered, encoding="utf-8", newline="\n")
    print(f"Generated {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
