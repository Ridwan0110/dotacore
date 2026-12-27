#!/usr/bin/env python3
"""Generate docs/CLI Arguments.md or a JSON manifest from dotacore.build_parser()."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional

ROOT_DIR = Path(__file__).resolve().parent.parent
SRC_DIR = ROOT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import dotacore.cli as dotacore  # noqa: E402
from dotacore.cli_examples import get_examples  # noqa: E402

DEFAULT_DOC_PATH = ROOT_DIR / "docs" / "CLI Arguments.md"

EXIT_CODES: List[Dict[str, str]] = [
    {"code": "0", "meaning": "Success (or help displayed with no arguments)."},
    {"code": "1", "meaning": "Runtime error (API failure, missing match/profile, expired replay, I/O error)."},
    {"code": "2", "meaning": "CLI usage error (unknown flag, invalid combination, or out-of-range value)."},
    {"code": "130", "meaning": "Interrupted by user (Ctrl+C)."},
]


def _escape_md(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ").strip()


def _format_value_spec(action: argparse.Action) -> str:
    """Describe the value expected by an argparse action."""
    if action.nargs == 0 or isinstance(
        action,
        (
            argparse._StoreTrueAction,
            argparse._StoreFalseAction,
            argparse._HelpAction,
            argparse._VersionAction,
            argparse._CountAction,
        ),
    ):
        return "flag"

    if action.choices:
        choices_str = ", ".join(f"`{c}`" for c in action.choices)
        return f"choice ({choices_str})"

    metavar = action.metavar
    if isinstance(metavar, str) and metavar:
        return f"`{metavar}`"
    if isinstance(metavar, tuple) and metavar:
        return " ".join(f"`{m}`" for m in metavar)

    if action.type is not None:
        type_name = getattr(action.type, "__name__", str(action.type))
        return f"`{type_name}`"

    return f"`{action.dest.upper()}`"


def _format_default(action: argparse.Action) -> str:
    """Format an action's default value deterministically for documentation."""
    if isinstance(
        action,
        (argparse._HelpAction, argparse._VersionAction),
    ):
        return "—"

    default = action.default
    if default is argparse.SUPPRESS or default is None:
        return "—"
    if isinstance(default, bool):
        return f"`{default}`"
    return f"`{default}`"


def _extract_examples(epilog: Optional[str]) -> List[str]:
    """Extract example command lines from parser.epilog."""
    if not epilog:
        return []
    lines: List[str] = []
    for raw in epilog.splitlines():
        stripped = raw.strip()
        if not stripped or stripped.lower() == "examples:":
            continue
        lines.append(stripped)
    return lines


def _serialize_action(action: argparse.Action) -> Dict[str, Any]:
    """Convert an argparse Action into a deterministic dictionary."""
    flags = list(action.option_strings) if action.option_strings else [action.dest]
    help_text = "" if action.help in (None, argparse.SUPPRESS) else " ".join(action.help.split())
    default_val = None if action.default in (None, argparse.SUPPRESS) else str(action.default)
    if isinstance(action, (argparse._HelpAction, argparse._VersionAction)):
        default_val = None

    return {
        "flags": flags,
        "dest": action.dest,
        "value": _format_value_spec(action),
        "choices": [str(c) for c in action.choices] if action.choices else None,
        "default": default_val,
        "default_display": _format_default(action),
        "help": help_text,
    }


def _serialize_parser_groups(parser: argparse.ArgumentParser) -> List[Dict[str, Any]]:
    groups: List[Dict[str, Any]] = []
    for group in parser._action_groups:
        actions = [
            _serialize_action(action)
            for action in group._group_actions
            if action.help is not argparse.SUPPRESS and not isinstance(action, argparse._SubParsersAction)
        ]
        if not actions:
            continue
        groups.append(
            {
                "title": group.title or "options",
                "description": (group.description or "").strip(),
                "arguments": actions,
            }
        )
    return groups


def _serialize_example_entries(command_key: str) -> List[Dict[str, str]]:
    """Serialize structured CLIExample entries for a command path."""
    return [
        {"command": ex.full_command, "description": ex.description}
        for ex in get_examples(command_key)
    ]


def _serialize_subcommands(
    parser: argparse.ArgumentParser,
    parent_key: str = "",
) -> List[Dict[str, Any]]:
    """Recursively serialize argparse subparsers in deterministic order, grouping aliases."""
    subcommands: List[Dict[str, Any]] = []
    for action in parser._actions:
        if not isinstance(action, argparse._SubParsersAction):
            continue
        names_by_parser: Dict[int, List[str]] = {}
        parser_by_id: Dict[int, argparse.ArgumentParser] = {}
        for name, subparser in action.choices.items():
            pid = id(subparser)
            names_by_parser.setdefault(pid, []).append(name)
            parser_by_id[pid] = subparser

        help_by_name = {
            sub_action.dest: (sub_action.help or "")
            for sub_action in action._choices_actions
        }

        for pid, names in names_by_parser.items():
            primary = names[0]
            if primary not in help_by_name or help_by_name.get(primary) is argparse.SUPPRESS:
                continue
            aliases = names[1:]
            subparser = parser_by_id[pid]
            cmd_key = f"{parent_key} {primary}".strip()
            subcommands.append(
                {
                    "name": primary,
                    "aliases": aliases,
                    "help": " ".join(help_by_name.get(primary, "").split()),
                    "description": (subparser.description or "").strip(),
                    "groups": _serialize_parser_groups(subparser),
                    "examples": _extract_examples(subparser.epilog),
                    "example_entries": _serialize_example_entries(cmd_key),
                    "subcommands": _serialize_subcommands(subparser, parent_key=cmd_key),
                }
            )
    return subcommands


def collect_cli_spec() -> Dict[str, Any]:
    """Introspect dotacore.cli.build_parser(include_examples=True) into a deterministic spec dictionary."""
    prev_ui = os.environ.pop("DOTACORE_UI", None)
    try:
        parser = dotacore.build_parser(include_examples=True)
    finally:
        if prev_ui is not None:
            os.environ["DOTACORE_UI"] = prev_ui

    return {
        "schema_version": 1,
        "program": parser.prog,
        "description": (parser.description or "").strip(),
        "groups": _serialize_parser_groups(parser),
        "subcommands": _serialize_subcommands(parser),
        "examples": _extract_examples(parser.epilog),
        "example_entries": _serialize_example_entries(""),
        "exit_codes": list(EXIT_CODES),
    }


def _render_examples_md(
    lines: List[str],
    example_entries: List[Dict[str, str]],
    plain_examples: List[str],
    heading: str,
) -> None:
    if example_entries:
        lines.extend([heading, "", "| Command | Description |", "| --- | --- |"])
        for entry in example_entries:
            cmd = _escape_md(entry["command"])
            desc = _escape_md(entry["description"]) if entry.get("description") else "—"
            lines.append(f"| `{cmd}` | {desc} |")
        lines.append("")
    elif plain_examples:
        lines.extend([heading, "", "```bash"])
        lines.extend(plain_examples)
        lines.extend(["```", ""])


def _render_subcommands_md(
    lines: List[str],
    subcommands: List[Dict[str, Any]],
    prefix: str = "dotacore",
    heading_level: int = 3,
) -> None:
    hashes = "#" * min(heading_level, 6)
    for sub in subcommands:
        full_cmd = f"{prefix} {sub['name']}"
        aliases = sub.get("aliases") or []
        alias_suffix = (
            f" (alias: {', '.join(f'`{a}`' for a in aliases)})"
            if len(aliases) == 1
            else (
                f" (aliases: {', '.join(f'`{a}`' for a in aliases)})"
                if aliases
                else ""
            )
        )
        lines.append(f"{hashes} `{full_cmd}`{alias_suffix}")
        lines.append("")
        summary = sub.get("description") or sub.get("help")
        if summary:
            lines.append(summary)
            lines.append("")
        for group in sub.get("groups", []):
            if not group["arguments"]:
                continue
            lines.append(f"**{group['title']}**")
            lines.append("")
            lines.append("| Flags | Value | Default | Description |")
            lines.append("| --- | --- | --- | --- |")
            for arg in group["arguments"]:
                flags_md = ", ".join(f"`{f}`" for f in arg["flags"])
                desc_md = _escape_md(arg["help"]) if arg["help"] else "—"
                lines.append(f"| {flags_md} | {arg['value']} | {arg['default_display']} | {desc_md} |")
            lines.append("")
        _render_examples_md(
            lines,
            sub.get("example_entries") or [],
            sub.get("examples") or [],
            "**Examples**",
        )
        nested = sub.get("subcommands", [])
        if nested:
            _render_subcommands_md(lines, nested, prefix=full_cmd, heading_level=heading_level + 1)


def render_markdown(spec: Dict[str, Any]) -> str:
    """Render deterministic Markdown documentation for CLI arguments."""
    lines: List[str] = [
        "# CLI Arguments",
        "",
        "> **Auto-generated file — do not edit manually.**  ",
        "> Source of truth: `dotacore.cli.build_parser()` in `src/dotacore/cli.py` and `src/dotacore/cli_examples.py`.  ",
        "> Regenerate with: `python scripts/generate_cli_docs.py`",
        "",
        "This document tracks all command-line flags, aliases, defaults, usage examples, "
        "and exit codes for DotaCore's non-interactive CLI.",
        "",
        "Running `dotacore` with no arguments prints `--help` and exits `0`.",
        "Pass `--examples` (with or without `--help`) to print usage examples for a command without executing it.",
        "",
        "## Overview",
        "",
        "| Group | Argument Count | Flags |",
        "| --- | --- | --- |",
    ]

    for group in spec["groups"]:
        title = _escape_md(group["title"])
        count = len(group["arguments"])
        primary_flags = ", ".join(f"`{arg['flags'][0]}`" for arg in group["arguments"])
        lines.append(f"| `{title}` | {count} | {primary_flags} |")

    lines.extend(["", "## Argument Reference", ""])

    for group in spec["groups"]:
        lines.append(f"### {group['title']}")
        lines.append("")
        if group["description"]:
            lines.append(group["description"])
            lines.append("")
        lines.append("| Flags | Value | Default | Description |")
        lines.append("| --- | --- | --- | --- |")
        for arg in group["arguments"]:
            flags_md = ", ".join(f"`{f}`" for f in arg["flags"])
            value_md = arg["value"]
            default_md = arg["default_display"]
            desc_md = _escape_md(arg["help"]) if arg["help"] else "—"
            lines.append(f"| {flags_md} | {value_md} | {default_md} | {desc_md} |")
        lines.append("")

    if spec.get("subcommands"):
        lines.extend(["## Subcommands", ""])
        _render_subcommands_md(lines, spec["subcommands"], prefix="dotacore")

    _render_examples_md(
        lines,
        spec.get("example_entries") or [],
        spec.get("examples") or [],
        "## Examples",
    )

    lines.extend(
        [
            "## Exit Codes",
            "",
            "| Code | Meaning |",
            "| --- | --- |",
        ]
    )
    for entry in spec["exit_codes"]:
        lines.append(f"| `{entry['code']}` | {_escape_md(entry['meaning'])} |")

    return "\n".join(lines).rstrip() + "\n"


def generate_markdown() -> str:
    """Build the full Markdown documentation from dotacore.build_parser()."""
    return render_markdown(collect_cli_spec())


def _normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate DotaCore CLI argument documentation or JSON manifest."
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_DOC_PATH,
        help="Destination path for generated output (default: docs/CLI Arguments.md).",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify that the existing Markdown file matches live CLI args without modifying it.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output a machine-readable JSON CLI manifest to stdout (or --output if specified).",
    )
    args = parser.parse_args(argv)

    if args.json:
        payload = json.dumps(collect_cli_spec(), indent=2) + "\n"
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
                "Run: python scripts/generate_cli_docs.py\n"
            )
            return 1
        existing = _normalize_newlines(args.output.read_text(encoding="utf-8"))
        if existing != _normalize_newlines(rendered):
            sys.stderr.write(
                f"ERROR: {args.output} is out of date. "
                "Run: python scripts/generate_cli_docs.py\n"
            )
            return 1
        return 0

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(rendered, encoding="utf-8", newline="\n")
    print(f"Generated {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
