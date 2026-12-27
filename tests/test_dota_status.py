from __future__ import annotations

import json
import os
from pathlib import Path
from unittest.mock import patch

import dotacore.cli as dotacore
from dotacore.backend.game_finder import (
    DotaGameFinder,
    DotaStatus,
    DotaUpdateStatus,
    STEAM64_OFFSET,
    SteamProfileInfo,
    _parse_vdf,
)
from dotacore.backend.service import DotaCoreService


SAMPLE_LOGINUSERS_VDF = """\
// Steam cached users
"users"
{
\t"76561198011111111"
\t{
\t\t"AccountName"\t\t"older_acct"
\t\t"PersonaName"\t\t"Older \\"Player\\""
\t\t"RememberPassword"\t\t"1"
\t\t"MostRecent"\t\t"0"
\t\t"timestamp"\t\t"1700000100"
\t}
\t"76561198022222222"
\t{
\t\t"AccountName"\t\t"recent_acct"
\t\t"PersonaName"\t\t"RecentPlayer"
\t\t"RememberPassword"\t\t"1"
\t\t"AutoLogin"\t\t"1"
\t\t"timestamp"\t\t"1700000200"
\t}
}
"""

SAMPLE_APPMANIFEST_ACF = """\
"AppState"
{
\t"appid"\t\t"570"
\t"name"\t\t"Dota 2"
\t"StateFlags"\t\t"4"
\t"SizeOnDisk"\t\t"999999"
\t"buildid"\t\t"27633763"
}
"""


def test_parse_vdf_handles_comments_escapes_and_nested_blocks():
    parsed = _parse_vdf(SAMPLE_LOGINUSERS_VDF)
    users = parsed["users"]
    assert set(users.keys()) == {"76561198011111111", "76561198022222222"}
    assert users["76561198011111111"]["personaname"] == 'Older "Player"'
    assert users["76561198022222222"]["autologin"] == "1"


def test_parse_loginusers_vdf_extracts_steam_ids(tmp_path: Path):
    vdf_file = tmp_path / "config" / "loginusers.vdf"
    vdf_file.parent.mkdir(parents=True)
    vdf_file.write_text(SAMPLE_LOGINUSERS_VDF, encoding="utf-8")

    entries = DotaGameFinder.parse_loginusers_vdf(vdf_file)
    assert len(entries) == 2

    by_acct = {p.account_name: (p, mr, al) for p, mr, al in entries}
    recent, most_recent, auto_login = by_acct["recent_acct"]
    assert recent.steam_id64 == 76561198022222222
    assert recent.account_id == 76561198022222222 - STEAM64_OFFSET
    assert recent.persona_name == "RecentPlayer"
    assert recent.last_login_timestamp == 1700000200
    assert recent.steam_path == tmp_path
    assert most_recent is False
    assert auto_login is True


def test_get_steam_profile_prefers_active_user(tmp_path: Path):
    vdf_file = tmp_path / "config" / "loginusers.vdf"
    vdf_file.parent.mkdir(parents=True)
    vdf_file.write_text(SAMPLE_LOGINUSERS_VDF, encoding="utf-8")

    older_account_id = 76561198011111111 - STEAM64_OFFSET
    with patch.object(
        DotaGameFinder,
        "_read_steam_session_state",
        return_value=(older_account_id, "recent_acct", tmp_path),
    ):
        profile = DotaGameFinder.get_steam_profile(steam_roots=[tmp_path])

    assert profile is not None
    assert profile.is_active is True
    assert profile.source == "active_process"
    assert profile.account_id == older_account_id
    assert profile.account_name == "older_acct"
    assert profile.persona_name == 'Older "Player"'


def test_get_steam_profile_active_user_missing_from_vdf(tmp_path: Path):
    active_id = 12345678
    with patch.object(
        DotaGameFinder,
        "_read_steam_session_state",
        return_value=(active_id, "live_user", tmp_path),
    ):
        profile = DotaGameFinder.get_steam_profile(steam_roots=[tmp_path])

    assert profile is not None
    assert profile.is_active is True
    assert profile.account_id == active_id
    assert profile.steam_id64 == STEAM64_OFFSET + active_id
    assert profile.account_name == "live_user"
    assert profile.source == "active_process"


def test_get_steam_profile_falls_back_to_last_logged_in_user(tmp_path: Path):
    vdf_file = tmp_path / "config" / "loginusers.vdf"
    vdf_file.parent.mkdir(parents=True)
    vdf_file.write_text(SAMPLE_LOGINUSERS_VDF, encoding="utf-8")

    # Closed Steam with AutoLoginUser matching older_acct
    with patch.object(
        DotaGameFinder,
        "_read_steam_session_state",
        return_value=(None, "OLDER_ACCT", tmp_path),
    ):
        profile = DotaGameFinder.get_steam_profile(steam_roots=[tmp_path])
    assert profile is not None
    assert profile.is_active is False
    assert profile.account_name == "older_acct"
    assert profile.source == "loginusers_vdf"

    # Closed Steam without AutoLoginUser -> prefers AutoLogin=1
    with patch.object(
        DotaGameFinder,
        "_read_steam_session_state",
        return_value=(None, None, tmp_path),
    ):
        profile = DotaGameFinder.get_steam_profile(steam_roots=[tmp_path])
    assert profile is not None
    assert profile.is_active is False
    assert profile.account_name == "recent_acct"

    # Closed Steam with MostRecent=1 overrides AutoLogin=1
    most_recent_vdf = """\
"users"
{
\t"76561198011111111"
\t{
\t\t"AccountName"\t\t"mr_acct"
\t\t"MostRecent"\t\t"1"
\t\t"timestamp"\t\t"1700000100"
\t}
\t"76561198022222222"
\t{
\t\t"AccountName"\t\t"auto_acct"
\t\t"AutoLogin"\t\t"1"
\t\t"timestamp"\t\t"1700000200"
\t}
}
"""
    vdf_file.write_text(most_recent_vdf, encoding="utf-8")
    with patch.object(
        DotaGameFinder,
        "_read_steam_session_state",
        return_value=(None, None, tmp_path),
    ):
        profile = DotaGameFinder.get_steam_profile(steam_roots=[tmp_path])
    assert profile is not None
    assert profile.account_name == "mr_acct"


def test_get_steam_profile_auto_login_only_and_linux_registry(tmp_path: Path):
    with patch.object(
        DotaGameFinder,
        "_read_steam_session_state",
        return_value=(None, "only_reg_user", None),
    ):
        profile = DotaGameFinder.get_steam_profile(steam_roots=[])
    assert profile is not None
    assert profile.account_name == "only_reg_user"
    assert profile.is_active is False
    assert profile.source == "auto_login_user"

    # Linux ~/.steam/registry.vdf parsing
    reg_vdf = tmp_path / ".steam" / "registry.vdf"
    reg_vdf.parent.mkdir(parents=True)
    reg_vdf.write_text(
        """\
"Registry"
{
\t"HKCU"
\t{
\t\t"Software"
\t\t{
\t\t\t"Valve"
\t\t\t{
\t\t\t\t"Steam"
\t\t\t\t{
\t\t\t\t\t"AutoLoginUser"\t\t"tux_player"
\t\t\t\t\t"ActiveProcess"
\t\t\t\t\t{
\t\t\t\t\t\t"ActiveUser"\t\t"987654"
\t\t\t\t\t}
\t\t\t\t}
\t\t\t}
\t\t}
\t}
}
""",
        encoding="utf-8",
    )
    with patch("dotacore.backend.game_finder.Path.home", return_value=tmp_path):
        active_id, auto_user, steam_path = DotaGameFinder._read_steam_session_state(
            platform_name="linux"
        )
    assert active_id == 987654
    assert auto_user == "tux_player"
    assert steam_path is None


def test_get_directory_size_on_disk_and_manifest(tmp_path: Path):
    steamapps = tmp_path / "steamapps"
    dota_dir = steamapps / "common" / "dota 2 beta"
    (dota_dir / "game" / "dota").mkdir(parents=True)
    (dota_dir / "game" / "dota" / "a.bin").write_bytes(b"x" * 1024)
    (dota_dir / "game" / "dota" / "b.bin").write_bytes(b"y" * 2048)

    # Symlink should not be double-counted (skip gracefully if OS denies symlink creation)
    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"z" * 4096)
    try:
        os.symlink(outside, dota_dir / "game" / "dota" / "link.bin")
    except (OSError, NotImplementedError):
        pass

    size = DotaGameFinder.get_directory_size_on_disk(dota_dir)
    assert size >= 3072
    assert size < 3072 + 16384  # cluster rounding only; excludes 4096-byte symlink if created
    assert DotaGameFinder.get_directory_size_on_disk(tmp_path / "missing") == 0

    (steamapps / "appmanifest_570.acf").write_text(SAMPLE_APPMANIFEST_ACF, encoding="utf-8")
    manifest = DotaGameFinder.read_app_manifest(dota_dir)
    assert manifest["buildid"] == "27633763"
    assert manifest["appid"] == "570"


def test_get_dota_status_installed_and_missing(tmp_path: Path):
    steamapps = tmp_path / "steamapps"
    dota_dir = steamapps / "common" / "dota 2 beta"
    inf_file = dota_dir / "game" / "dota" / "steam.inf"
    inf_file.parent.mkdir(parents=True)
    inf_file.write_text(
        "ClientVersion=7052\nVersionDate=Dec 23 2026\nVersionTime=12:06:33\nSourceRevision=11365878\n",
        encoding="utf-8",
    )
    exe_file = dota_dir / "game" / "bin" / "win64" / "dota2.exe"
    exe_file.parent.mkdir(parents=True)
    exe_file.write_bytes(b"MZ" + b"\x00" * 100)
    (steamapps / "appmanifest_570.acf").write_text(SAMPLE_APPMANIFEST_ACF, encoding="utf-8")

    fake_profile = SteamProfileInfo(
        steam_id64=76561198022222222,
        account_id=76561198022222222 - STEAM64_OFFSET,
        account_name="recent_acct",
        persona_name="RecentPlayer",
        is_active=True,
        source="active_process",
        last_login_timestamp=1700000200,
    )
    with patch.object(DotaGameFinder, "is_dota_running", return_value=True), patch.object(
        DotaGameFinder, "get_steam_profile", return_value=fake_profile
    ):
        status = DotaGameFinder.get_dota_status(dota_dir, platform_name="win32")

    assert status.is_running is True
    assert status.installed is True
    assert status.dota_path == dota_dir.resolve()
    assert status.executable_path == exe_file.resolve()
    assert status.size_bytes is not None and status.size_bytes > 0
    assert status.client_version == "7052"
    assert status.version_date == "Dec 23 2026"
    assert status.version_time == "12:06:33"
    assert status.source_revision == "11365878"
    assert status.build_id == "27633763"
    assert status.steam_profile == fake_profile
    assert status.update_status is not None
    assert status.update_status.state_flags == 4
    assert status.update_status.ready is True

    with patch.object(DotaGameFinder, "is_dota_running", return_value=False), patch.object(
        DotaGameFinder, "find_installation", return_value=None
    ), patch.object(DotaGameFinder, "get_steam_profile", return_value=fake_profile):
        missing = DotaGameFinder.get_dota_status(platform_name="win32")

    assert missing.is_running is False
    assert missing.installed is False
    assert missing.size_bytes is None
    assert missing.steam_profile == fake_profile


def test_cli_dota_status_text_and_json(capsys, tmp_path: Path):
    status = DotaStatus(
        is_running=True,
        installed=True,
        dota_path=tmp_path,
        executable_path=tmp_path / "dota2.exe",
        size_bytes=2 * 1024 * 1024 * 1024,
        client_version="7052",
        version_date="Dec 23 2026",
        version_time="12:06:33",
        source_revision="11365878",
        build_id="27633763",
        update_status=DotaUpdateStatus(
            state_flags=4,
            ready=True,
            needs_update=False,
            description="Dota 2 is up to date and ready (StateFlags=4).",
        ),
        steam_profile=SteamProfileInfo(
            steam_id64=76561198022222222,
            account_id=76561198022222222 - STEAM64_OFFSET,
            account_name="recent_acct",
            persona_name="RecentPlayer",
            is_active=True,
            source="active_process",
            last_login_timestamp=1700000200,
        ),
    )
    with patch.object(DotaCoreService, "get_dota_status", return_value=status):
        assert dotacore.main(["dota", "status"]) == 0
    out = capsys.readouterr().out
    assert "Dota 2 Status" in out
    assert "Yes" in out
    assert "2.00 GB" in out
    assert "v7052" in out
    assert "27633763" in out
    assert "Update status:" in out
    assert "StateFlags=4" in out
    assert "RecentPlayer (recent_acct)" in out
    assert "currently logged in" in out

    # Alias `game status` works identically and shows pending update warnings
    upd_status = DotaStatus(
        is_running=False,
        installed=True,
        dota_path=tmp_path,
        update_status=DotaUpdateStatus(
            state_flags=2,
            ready=False,
            needs_update=True,
            description="Dota 2 update/repair detected (StateFlags=2: update required).",
        ),
    )
    with patch.object(DotaCoreService, "get_dota_status", return_value=upd_status):
        assert dotacore.main(["game", "status", "--json"]) == 0
    upd_payload = json.loads(capsys.readouterr().out)
    assert upd_payload["update_status"]["needs_update"] is True
    assert upd_payload["update_status"]["state_flags"] == 2

    # JSON output + shutdown (inactive) profile
    offline_status = DotaStatus(
        is_running=False,
        installed=False,
        dota_path=tmp_path / "missing",
        steam_profile=SteamProfileInfo(
            steam_id64=76561198011111111,
            account_id=76561198011111111 - STEAM64_OFFSET,
            account_name="older_acct",
            persona_name="OlderPlayer",
            is_active=False,
            source="loginusers_vdf",
            last_login_timestamp=1700000100,
        ),
    )
    with patch.object(DotaCoreService, "get_dota_status", return_value=offline_status):
        assert dotacore.main(["dota", "status", "--dota-path", str(tmp_path / "missing"), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["is_running"] is False
    assert payload["installed"] is False
    assert payload["size_bytes"] is None
    assert payload["steam_profile"]["account_name"] == "older_acct"
    assert payload["steam_profile"]["is_active"] is False

    # Text output for inactive profile shows last logged in timestamp
    with patch.object(DotaCoreService, "get_dota_status", return_value=offline_status):
        assert dotacore.main(["dota", "status"]) == 0
    text_out = capsys.readouterr().out
    assert "Installed:" in text_out
    assert "last logged in:" in text_out
    assert "OlderPlayer (older_acct)" in text_out
