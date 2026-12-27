"""Tests for centralized CLI examples, parser validation, and `--examples` behavior."""

from __future__ import annotations

import argparse
import shlex
from unittest.mock import patch

import pytest

import dotacore.cli as cli
from dotacore.cli_examples import EXAMPLES_BY_COMMAND


def _command_exists(parser: argparse.ArgumentParser, command_key: str) -> bool:
    if not command_key:
        return True
    current = parser
    for part in command_key.split():
        sub_action = next(
            (a for a in current._actions if isinstance(a, argparse._SubParsersAction)),
            None,
        )
        if sub_action is None or part not in sub_action.choices:
            return False
        current = sub_action.choices[part]
    return True


def test_all_example_keys_match_real_commands():
    parser = cli.build_parser()
    for key in EXAMPLES_BY_COMMAND:
        assert _command_exists(parser, key), f"Unknown command key in EXAMPLES_BY_COMMAND: {key!r}"


@pytest.mark.parametrize(
    "command_key,example",
    [
        (key, ex)
        for key, examples in EXAMPLES_BY_COMMAND.items()
        for ex in examples
    ],
)
def test_every_example_parses_and_validates(command_key: str, example):
    parser = cli.build_parser()
    tokens = shlex.split(example.args)
    normalized = cli._normalize_dota_launch_options_argv(tokens)
    args = parser.parse_args(normalized)
    cli._validate_top_level_not_mixed_with_subcommand(parser, args, tokens)
    if getattr(args, "command", None) == "match":
        cli._validate_match_args(parser, args)
    elif getattr(args, "command", None) in ("player", "profile"):
        cli._validate_player_args(parser, args)
    elif getattr(args, "command", None) in ("dota", "game") and getattr(args, "dota_command", None) in ("auto-accept", "accept"):
        cli._validate_dota_auto_accept_args(parser, args)
    else:
        cli._validate_args(parser, args)
    assert example.description.strip(), f"Example missing description: {example.full_command}"


def test_default_help_omits_examples(capsys):
    for argv in (["--help"], ["match", "--help"], ["player", "--help"], ["archive", "--help"], ["dota", "launch", "--help"]):
        with pytest.raises(SystemExit) as exc:
            cli.main(argv)
        assert exc.value.code == 0
        out = capsys.readouterr().out
        assert "Examples:" not in out
        assert "--examples" in out


@pytest.mark.parametrize(
    "argv,expected_snippet",
    [
        (["--examples"], "dotacore match -m 9032315904"),
        (["--help", "--examples"], "dotacore match -m 9032315904"),
        (["--examples", "--help"], "dotacore match -m 9032315904"),
        (["match", "--examples"], "dotacore match -m 9032315904 --expanded-scoreboard"),
        (["match", "--help", "--examples"], "dotacore match -m 9032315904 --download-replay"),
        (["player", "--examples"], "dotacore player -p 86745124"),
        (["profile", "--examples"], "dotacore profile -p https://www.opendota.com/players/86745124"),
        (["archive", "--examples"], "dotacore archive -p 86745124 --watch"),
        (["archive", "--help", "--examples"], "dotacore archive list"),
        (["credentials", "--examples"], "dotacore credentials set stratz_api_key"),
        (["config", "--examples"], "dotacore config set api.provider stratz"),
        (["failover", "--examples"], "dotacore failover setup"),
        (["dota", "launch", "--examples"], "dotacore dota launch --launch-mode direct"),
        (["game", "launch", "--examples"], "dotacore dota launch --steam-id 86745124"),
        (["dota", "status", "--examples"], "dotacore dota status --json"),
        (["dota", "auto-accept", "--examples"], "dotacore dota auto-accept --watch --restore-focus"),
        (["game", "accept", "--examples"], "dotacore dota accept --watch --dry-run"),
    ],
)
def test_examples_flag_prints_help_with_examples_and_exits_zero(argv, expected_snippet, capsys):
    assert cli.main(argv) == 0
    out = capsys.readouterr().out
    assert "usage:" in out.lower()
    assert "Examples:" in out
    assert expected_snippet in out


def test_examples_flag_never_executes_command(capsys):
    with patch("dotacore.cli.launch_ui") as mock_launch, patch(
        "dotacore.cli.MatchWatchRunner"
    ) as mock_watch:
        assert cli.main(["match", "-m", "9032315904", "--examples"]) == 0
        out_root = capsys.readouterr().out
        assert "Examples:" in out_root

        assert cli.main(["archive", "-p", "86745124", "--watch", "--examples"]) == 0
        out_arch = capsys.readouterr().out
        assert "Examples:" in out_arch

    mock_launch.assert_not_called()
    mock_watch.assert_not_called()
