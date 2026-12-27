from __future__ import annotations

import json
from pathlib import Path

from scripts.generate_cli_docs import (
    DEFAULT_DOC_PATH,
    collect_cli_spec,
    generate_markdown,
    main,
)


def _all_arguments(spec: dict) -> list[dict]:
    return [arg for group in spec["groups"] for arg in group["arguments"]]


def test_collect_cli_spec_captures_groups_and_aliases():
    spec = collect_cli_spec()
    assert spec["schema_version"] == 1
    assert len(spec["groups"]) >= 1
    assert len(spec["examples"]) >= 1
    assert len(spec["exit_codes"]) == 4

    by_dest = {arg["dest"]: arg for arg in _all_arguments(spec)}
    assert by_dest["ui"]["default"] == "cli"
    assert "match_id" not in by_dest
    assert "profile_id" not in by_dest
    assert "watch" not in by_dest
    assert "provider" not in by_dest
    assert "dota_path" not in by_dest

    match_cmd = next(cmd for cmd in spec["subcommands"] if cmd["name"] == "match")
    match_args = {
        arg["dest"]: arg
        for group in match_cmd["groups"]
        for arg in group["arguments"]
    }
    assert match_args["match_id"]["flags"] == ["--match-id", "--match", "-m"]
    assert match_args["output_dir"]["flags"] == ["--output-dir", "-o"]
    assert match_args["expanded_scoreboard"]["flags"] == ["--expanded-scoreboard", "-e"]
    assert match_args["expanded_scoreboard"]["value"] == "flag"
    assert match_args["force"]["value"] == "flag"

    player_cmd = next(cmd for cmd in spec["subcommands"] if cmd["name"] == "player")
    assert "profile" in player_cmd["aliases"]
    player_args = {
        arg["dest"]: arg
        for group in player_cmd["groups"]
        for arg in group["arguments"]
    }
    assert player_args["profile_id"]["flags"] == ["--profile", "-p"]

    dota_cmd = next(cmd for cmd in spec["subcommands"] if cmd["name"] == "dota")
    auto_accept_cmd = next(sub for sub in dota_cmd["subcommands"] if sub["name"] == "auto-accept")
    assert "accept" in auto_accept_cmd["aliases"]
    auto_args = {
        arg["dest"]: arg
        for group in auto_accept_cmd["groups"]
        for arg in group["arguments"]
    }
    assert "watch" not in auto_args
    assert "--restore-focus" in auto_args["restore_focus"]["flags"]
    assert "--dry-run" in auto_args["dry_run"]["flags"]

    archive_cmd = next(cmd for cmd in spec["subcommands"] if cmd["name"] == "archive")
    archive_args = {
        arg["dest"]: arg
        for group in archive_cmd["groups"]
        for arg in group["arguments"]
    }
    assert "watch" not in archive_args


def test_cli_docs_generation_ignores_dotacore_ui_env(monkeypatch):
    monkeypatch.delenv("DOTACORE_UI", raising=False)
    baseline = generate_markdown()

    monkeypatch.setenv("DOTACORE_UI", "custom_env_ui")
    with_env = generate_markdown()

    assert with_env == baseline


def test_generate_cli_docs_json_output(tmp_path: Path, capsys):
    code = main(["--json"])
    assert code == 0
    stdout_payload = json.loads(capsys.readouterr().out)
    assert stdout_payload["schema_version"] == 1
    assert any(cmd["name"] == "match" for cmd in stdout_payload["subcommands"])
    match_cmd = next(cmd for cmd in stdout_payload["subcommands"] if cmd["name"] == "match")
    assert any(g["title"] == "match lookup & replays" for g in match_cmd["groups"])

    out_file = tmp_path / "cli.json"
    code = main(["--json", "--output", str(out_file)])
    assert code == 0
    assert json.loads(out_file.read_text(encoding="utf-8")) == stdout_payload


def test_generate_cli_docs_check_detects_missing_and_drift(tmp_path: Path, capsys):
    doc_file = tmp_path / "CLI Arguments.md"

    # Missing file -> non-zero
    assert main(["--check", "--output", str(doc_file)]) == 1
    assert "does not exist" in capsys.readouterr().err

    # Generate -> passes --check
    assert main(["--output", str(doc_file)]) == 0
    capsys.readouterr()
    assert main(["--check", "--output", str(doc_file)]) == 0

    # Drifted file -> non-zero
    doc_file.write_text("# Outdated\n", encoding="utf-8")
    assert main(["--check", "--output", str(doc_file)]) == 1
    assert "out of date" in capsys.readouterr().err


def test_cli_arguments_doc_is_up_to_date():
    assert DEFAULT_DOC_PATH.is_file(), (
        f"{DEFAULT_DOC_PATH} is missing. Run: python scripts/generate_cli_docs.py"
    )
    existing = DEFAULT_DOC_PATH.read_text(encoding="utf-8").replace("\r\n", "\n").replace("\r", "\n")
    expected = generate_markdown().replace("\r\n", "\n").replace("\r", "\n")
    assert existing == expected, (
        "docs/CLI Arguments.md is out of date. "
        "Run: python scripts/generate_cli_docs.py"
    )
