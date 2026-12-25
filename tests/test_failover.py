"""Unit and loopback integration tests for DotaCore outage failover."""

from __future__ import annotations

import json
from pathlib import Path
import socket
import threading
import time
from unittest.mock import MagicMock, patch

import pytest
import requests

from backend.credentials import CredentialManager
from backend.exceptions import FailoverAuthError, FailoverTransportError
from backend.failover import (
    AUTH_HEADER_NONCE,
    AUTH_HEADER_SIGNATURE,
    AUTH_HEADER_TIMESTAMP,
    FailoverClient,
    FailoverHeartbeat,
    FailoverRequestDispatcher,
    FailoverServerBackend,
    FailoverStandbyStateMachine,
    FailoverState,
    NonceReplayCache,
    StdlibFailoverHTTPServer,
    build_trigger_discord_fields,
    send_discord_webhook,
    sign_headers,
    verify_request_auth,
)
from backend.game_finder import (
    STEAM64_OFFSET,
    DotaGameFinder,
    LaunchDotaResult,
    SteamAccountSwitchResult,
    SteamLoginUserEntry,
    SteamProfileInfo,
    normalize_steam_id,
)
from backend.service import DotaCoreService
from backend.settings import AppConfigManager
from backend.watch_tasks import FailoverHeartbeatTask, FailoverStandbyTask
import dotacore
from frontend.cli.failover import FailoverCLI
from frontend.cli.ui import TerminalUI


class FakeClock:
    def __init__(self, start: float = 100.0):
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def test_hmac_sign_verify_and_replay_protection():
    token = "super-secret-token"
    body = b'{"ready":true}'
    cache = NonceReplayCache(max_size=16)
    headers = sign_headers(token, body, timestamp=1000.0, nonce="abcdef0123456789")

    ok, code, _ = verify_request_auth(token, headers, body, now=1010.0, max_skew_seconds=60.0, nonce_cache=cache)
    assert ok is True
    assert code == ""

    # Replay of same nonce must fail
    ok, code, _ = verify_request_auth(token, headers, body, now=1011.0, max_skew_seconds=60.0, nonce_cache=cache)
    assert ok is False
    assert code == "replayed_nonce"

    # Wrong token fails
    fresh = sign_headers(token, body, timestamp=1000.0, nonce="1111111122222222")
    ok, code, _ = verify_request_auth("wrong-token", fresh, body, now=1005.0, nonce_cache=cache)
    assert ok is False
    assert code == "invalid_signature"

    # Tampered body fails
    ok, code, _ = verify_request_auth(token, fresh, b'{"ready":false}', now=1005.0, nonce_cache=cache)
    assert ok is False
    assert code == "invalid_signature"

    # Expired timestamp fails
    old = sign_headers(token, body, timestamp=1000.0, nonce="3333333344444444")
    ok, code, _ = verify_request_auth(token, old, body, now=1200.0, max_skew_seconds=60.0, nonce_cache=cache)
    assert ok is False
    assert code == "timestamp_out_of_window"

    # Missing headers fail
    ok, code, _ = verify_request_auth(token, {AUTH_HEADER_TIMESTAMP: "1000"}, body, now=1000.0)
    assert ok is False
    assert code == "missing_auth_headers"


def test_state_machine_lifecycle_latch_and_reset():
    clock = FakeClock(0.0)
    launches: list[int] = []
    notified: list[bool] = []
    recovered: list[str] = []

    sm = FailoverStandbyStateMachine(
        timeout_seconds=15.0,
        launch_mode="steam_uri",
        is_running_fn=lambda: False,
        launch_fn=lambda: (launches.append(1), LaunchDotaResult(ok=True, message="Launched via Steam"))[1],
        notify_fn=lambda ev: notified.append(ev.launched),
        on_recovered=lambda sender: recovered.append(sender),
        clock=clock,
    )

    assert sm.status().state is FailoverState.IDLE

    hb = FailoverHeartbeat(sender_id="dhaka-pc", ready=True, ready_mode="match", dota_running=True, in_match=True, lobby_id="42")
    res = sm.handle_heartbeat(hb)
    assert res["state"] == "ready"
    assert res["seconds_until_trigger"] == 15.0

    # Refresh at +10s extends deadline to 25s
    clock.advance(10.0)
    assert sm.evaluate() is None
    sm.handle_heartbeat(hb)
    clock.advance(10.0)
    assert sm.evaluate() is None

    # Crossing deadline triggers exactly once and latches
    clock.advance(6.0)
    ev = sm.evaluate()
    assert ev is not None
    assert ev.launched is True
    assert ev.lobby_id == "42"
    assert launches == [1]
    assert notified == [True]
    assert sm.status().state is FailoverState.TRIGGERED
    assert sm.evaluate() is None

    # Primary recovery keeps backup latched and fires recovery callback once
    sm.handle_heartbeat(hb)
    sm.handle_heartbeat(hb)
    assert sm.status().state is FailoverState.TRIGGERED
    assert recovered == ["dhaka-pc"]

    # Stray stand-down does not clear TRIGGERED latch
    sd = sm.handle_stand_down(sender_id="dhaka-pc", reason="user_exit")
    assert sd["changed"] is False
    assert sm.status().state is FailoverState.TRIGGERED

    # Explicit reset clears latch back to IDLE
    rst = sm.reset(sender_id="manual", reason="done")
    assert rst["previous_state"] == "triggered"
    assert rst["state"] == "idle"
    assert sm.status().state is FailoverState.IDLE


def test_state_machine_stand_down_dry_run_and_already_running_guard():
    clock = FakeClock(0.0)
    launch_mock = MagicMock(return_value=LaunchDotaResult(ok=True, message="ok"))

    # Stand-down cancels countdown
    sm = FailoverStandbyStateMachine(timeout_seconds=10.0, launch_fn=launch_mock, clock=clock)
    sm.handle_heartbeat(FailoverHeartbeat(sender_id="pc", ready=True))
    assert sm.handle_stand_down(sender_id="pc", reason="match_ended")["changed"] is True
    clock.advance(20.0)
    assert sm.evaluate() is None
    launch_mock.assert_not_called()

    # Dry-run never launches
    sm_dry = FailoverStandbyStateMachine(timeout_seconds=10.0, dry_run=True, launch_fn=launch_mock, clock=clock)
    sm_dry.handle_heartbeat(FailoverHeartbeat(sender_id="pc", ready=True))
    clock.advance(11.0)
    ev = sm_dry.evaluate()
    assert ev is not None and ev.dry_run is True and ev.launched is False
    launch_mock.assert_not_called()

    # Already running skips duplicate launch
    sm_dup = FailoverStandbyStateMachine(
        timeout_seconds=10.0,
        is_running_fn=lambda: True,
        launch_fn=launch_mock,
        clock=clock,
    )
    sm_dup.handle_heartbeat(FailoverHeartbeat(sender_id="pc", ready=True))
    clock.advance(11.0)
    ev2 = sm_dup.evaluate()
    assert ev2 is not None and ev2.skipped_already_running is True and ev2.launched is False
    launch_mock.assert_not_called()


def test_dispatcher_contract_and_error_handling():
    token = "disp-token"
    sm = FailoverStandbyStateMachine(timeout_seconds=15.0, discord_webhook_configured=True)
    dispatcher = FailoverRequestDispatcher(token=token, state_machine=sm, max_body_bytes=256)

    # Unauthenticated healthz
    resp = dispatcher.handle_request("GET", "/healthz", {}, b"")
    assert resp.status_code == 200
    assert resp.payload == {"ok": True}

    assert dispatcher.handle_request("POST", "/healthz", {}, b"").status_code == 405
    assert dispatcher.handle_request("GET", "/missing", {}, b"").status_code == 404
    assert dispatcher.handle_request("POST", "/api/v1/heartbeat", {}, b"x" * 300).status_code == 413
    assert dispatcher.handle_request("GET", "/api/v1/status", {}, b"").status_code == 401

    # Bad JSON / missing ready
    bad_body = b'{"sender_id":"a"}'
    hdrs = sign_headers(token, bad_body)
    assert dispatcher.handle_request("POST", "/api/v1/heartbeat", hdrs, bad_body).status_code == 400

    # Status never exposes secrets
    status_hdrs = sign_headers(token, b"")
    st_resp = dispatcher.handle_request("GET", "/api/v1/status", status_hdrs, b"")
    assert st_resp.status_code == 200
    assert st_resp.payload["discord_webhook_configured"] is True
    assert token not in json.dumps(st_resp.payload)


def test_loopback_http_server_and_client_end_to_end():
    token = "loopback-shared-secret"
    launched = threading.Event()
    sm = FailoverStandbyStateMachine(
        timeout_seconds=0.3,
        launch_mode="steam_uri",
        is_running_fn=lambda: False,
        launch_fn=lambda: (launched.set(), LaunchDotaResult(ok=True, message="steam launched"))[1],
    )
    dispatcher = FailoverRequestDispatcher(token=token, state_machine=sm)
    server = StdlibFailoverHTTPServer(dispatcher, host="127.0.0.1", port=0, socket_timeout=2.0)
    assert isinstance(server, FailoverServerBackend)
    task = FailoverStandbyTask(server=server, state_machine=sm, poll_interval=0.05)

    stop_event = threading.Event()
    engine = DotaCoreService().create_watch_engine(tasks=[task], idle_sleep_cap=0.05)
    t = threading.Thread(target=engine.run, kwargs={"stop_event": stop_event}, daemon=True)
    t.start()

    try:
        # Wait until bound
        for _ in range(40):
            if server.bound_address[1] != 0:
                break
            time.sleep(0.02)
        host, port = server.bound_address
        url = f"http://{host}:{port}"

        assert requests.get(f"{url}/healthz", timeout=2).json() == {"ok": True}

        # Bad auth raises FailoverAuthError
        with FailoverClient(url, "wrong-token") as bad_client:
            with pytest.raises(FailoverAuthError):
                bad_client.get_status()

        # Valid client marks backup READY and lets timeout expire (simulating power cut)
        with FailoverClient(url, token) as client:
            hb_res = client.send_heartbeat(
                FailoverHeartbeat(sender_id="dhaka-pc", ready=True, ready_mode="match", dota_running=True, in_match=True)
            )
            assert hb_res["state"] == "ready"
            assert launched.wait(timeout=2.0)
            st = client.get_status()
            assert st["state"] == "triggered"
            assert st["trigger_count"] == 1
            rst = client.send_reset(sender_id="dhaka-pc")
            assert rst["state"] == "idle"
            assert client.get_status()["state"] == "idle"

        # Reject Transfer-Encoding: chunked cleanly at HTTP layer
        with socket.create_connection((host, port), timeout=2.0) as sock:
            sock.sendall(
                b"POST /api/v1/heartbeat HTTP/1.1\r\n"
                b"Host: 127.0.0.1\r\n"
                b"Transfer-Encoding: chunked\r\n"
                b"Connection: close\r\n\r\n"
            )
            chunks = []
            while True:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                chunks.append(chunk)
            raw_resp = b"".join(chunks)
        assert b"400" in raw_resp
        assert b"unsupported_transfer_encoding" in raw_resp
    finally:
        stop_event.set()
        t.join(timeout=2.0)


def test_send_discord_webhook_and_fields():
    mock_session = MagicMock()
    mock_session.post.return_value = MagicMock(status_code=204)
    res = send_discord_webhook(
        "https://discord.com/api/webhooks/123/abc",
        title="Failover Triggered",
        description="Power lost",
        session=mock_session,
    )
    assert res.ok is True
    assert mock_session.post.called

    mock_session.post.return_value = MagicMock(status_code=429)
    assert send_discord_webhook("https://discord.com/api/webhooks/123/abc", title="t", description="d", session=mock_session).ok is False

    mock_session.post.side_effect = requests.ConnectionError("boom")
    assert send_discord_webhook("https://discord.com/api/webhooks/123/abc", title="t", description="d", session=mock_session).ok is False

    assert send_discord_webhook("ftp://bad", title="t", description="d").ok is False


def test_heartbeat_task_match_mode_and_graceful_stop(tmp_path: Path):
    log_file = tmp_path / "console.log"
    log_file.write_text("", encoding="utf-8")

    client = MagicMock(spec=FailoverClient)
    running = {"value": True}

    task = FailoverHeartbeatTask(
        client=client,
        sender_id="dhaka-pc",
        ready_mode="match",
        interval_seconds=1.0,
        is_running_fn=lambda: running["value"],
        log_path_resolver=lambda: log_file,
    )
    task.start()

    # No lobby yet -> ready=False
    task.tick()
    assert client.send_heartbeat.call_args.args[0].ready is False

    # Lobby subscribed -> ready=True
    with log_file.open("a", encoding="utf-8") as fh:
        fh.write("12/24 22:00:00 CGCSOCacheSubscribedJob(owner=<Lobby:555123>)\n")
    task.tick()
    hb = client.send_heartbeat.call_args.args[0]
    assert hb.ready is True
    assert hb.in_match is True
    assert hb.lobby_id == "555123"

    # Transient transport error does not raise
    client.send_heartbeat.side_effect = FailoverTransportError("timeout")
    task.tick()
    client.send_heartbeat.side_effect = None

    # Lobby left -> immediate stand-down
    with log_file.open("a", encoding="utf-8") as fh:
        fh.write("12/24 22:45:00 CGCSOCacheUnsubscribedJob(owner=<Lobby:555123>)\n")
    task.tick()
    client.send_stand_down.assert_called_with(sender_id="dhaka-pc", reason="match_ended")

    # Graceful stop sends stand-down and closes client
    task.stop()
    client.send_stand_down.assert_called_with(sender_id="dhaka-pc", reason="user_exit")
    client.close.assert_called_once()


def test_steam_uri_and_is_dota_running_helpers():
    assert DotaGameFinder.build_steam_launch_uri() == "steam://rungameid/570"
    assert DotaGameFinder.build_steam_launch_uri(extra_args=["-novid", "-condebug"]) == (
        "steam://run/570//-novid%20-condebug/"
    )

    with patch("os.startfile", create=True) as mock_startfile:
        res = DotaGameFinder.launch_dota_via_steam(platform_name="win32")
    assert res.ok is True
    mock_startfile.assert_called_once_with("steam://rungameid/570")

    res_headless = DotaGameFinder.launch_dota_via_steam(platform_name="linux", environ={})
    assert res_headless.ok is False

    with patch("subprocess.run", return_value=MagicMock(returncode=0)):
        assert DotaGameFinder.is_dota_running(platform_name="linux") is True
    with patch("subprocess.run", return_value=MagicMock(returncode=1)):
        assert DotaGameFinder.is_dota_running(platform_name="linux") is False


def test_failover_config_keys_credentials_and_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    cfg_path = tmp_path / "config.yaml"
    cfg = AppConfigManager(config_path=cfg_path, env={})

    assert cfg.get_value("failover.ready_mode") == "match"
    assert cfg.get_value("failover.launch_mode") == "steam_uri"
    assert cfg.get_value("failover.bind_host") == "127.0.0.1"
    assert cfg.get_value("failover.port") == 8765
    assert cfg.get_value("failover.timeout_seconds") == 15.0

    assert cfg.set_value("failover.bind_host", "100.64.0.10") == "100.64.0.10"
    assert cfg.set_value("failover.port", "9001") == 9001
    with pytest.raises(ValueError):
        cfg.set_value("failover.port", "99999")
    with pytest.raises(ValueError):
        cfg.set_value("failover.ready_mode", "invalid")

    # Missing token fails closed
    creds = CredentialManager(vault_path=tmp_path / "vault.enc.json", env={})
    with patch.object(creds, "get_secret", return_value=None):
        svc = DotaCoreService(config=cfg, credentials=creds)
        cli = FailoverCLI(ui=TerminalUI(), service=svc)
        assert cli.server_command(dry_run=True) == 1

    # Subcommand help works cleanly
    assert dotacore.main(["failover"]) == 0
    out = capsys.readouterr().out
    assert "server" in out
    assert "standby" in out
    assert "send" in out
    assert "stand-down" in out

    # build_trigger_discord_fields includes lobby id & dry run tag
    sm = FailoverStandbyStateMachine(timeout_seconds=10.0, dry_run=True)
    sm.handle_heartbeat(FailoverHeartbeat(sender_id="dhaka", ready=True, lobby_id="777"))
    # Trigger using custom clock via monkeypatch
    sm._deadline = sm._clock() - 1.0
    ev = sm.evaluate()
    assert ev is not None
    fields = build_trigger_discord_fields(ev)
    names = {f["name"] for f in fields}
    assert {"Sender", "Ready Mode", "Launch Mode", "Lobby ID", "Mode"}.issubset(names)


def test_failover_setup_wizard_skips_and_saves(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    class _FakeKeyring:
        def __init__(self):
            self.data: dict[str, str] = {}

        def is_available(self):
            return (True, None)

        def get(self, key: str):
            return self.data.get(key)

        def set(self, key: str, value: str) -> None:
            self.data[key] = value

        def delete(self, key: str) -> bool:
            return self.data.pop(key, None) is not None

    cfg = AppConfigManager(config_path=tmp_path / "config.yaml", env={})
    kr = _FakeKeyring()
    creds = CredentialManager(vault_path=tmp_path / "vault.enc.json", keyring_backend=kr, env={})
    svc = DotaCoreService(config=cfg, credentials=creds)
    cli = FailoverCLI(ui=TerminalUI(), service=svc)

    # Role=both: invalid port re-prompts, empty optional fields skip cleanly, 'gen' creates token
    answers = iter([
        "100.64.0.2",              # bind_host
        "99999",                   # invalid port -> re-prompt
        "8800",                    # valid port
        "",                        # launch_mode skip
        "20",                      # timeout_seconds
        "",                        # steam_id skip
        "not-a-url",               # invalid target_url -> re-prompt
        "http://100.64.0.2:8800",  # valid target_url
        "dota",                    # ready_mode
        "",                        # interval_seconds skip
    ])
    secrets_in = iter([
        "gen",                                       # failover_token generated
        "https://discord.com/api/webhooks/1/secret", # discord_webhook
    ])
    rc = cli.setup_command(
        role="both",
        input_fn=lambda _p: next(answers),
        secret_input_fn=lambda _p: next(secrets_in),
    )
    assert rc == 0
    assert cfg.get_value("failover.bind_host") == "100.64.0.2"
    assert cfg.get_value("failover.port") == 8800
    assert cfg.get_value("failover.launch_mode") == "steam_uri"
    assert cfg.get_value("failover.timeout_seconds") == 20.0
    assert cfg.get_value("failover.target_url") == "http://100.64.0.2:8800"
    assert cfg.get_value("failover.ready_mode") == "dota"
    assert cfg.get_value("failover.interval_seconds") == 2.0
    assert len(kr.data["failover_token"]) == 64
    assert kr.data["discord_webhook"] == "https://discord.com/api/webhooks/1/secret"

    out = capsys.readouterr().out
    assert kr.data["failover_token"] in out  # generated token shown once for copying
    assert "webhooks/1/secret" not in out    # webhook never echoed back

    # Second run skipping everything leaves existing values untouched
    rc2 = cli.setup_command(
        role="server",
        input_fn=lambda _p: "",
        secret_input_fn=lambda _p: "",
    )
    assert rc2 == 0
    assert cfg.get_value("failover.port") == 8800
    assert kr.data["discord_webhook"] == "https://discord.com/api/webhooks/1/secret"


def test_normalize_steam_id_and_config_validation(tmp_path: Path):
    acct32 = 86745124
    sid64 = STEAM64_OFFSET + acct32
    assert normalize_steam_id(acct32) == (acct32, sid64)
    assert normalize_steam_id(str(acct32)) == (acct32, sid64)
    assert normalize_steam_id(sid64) == (acct32, sid64)
    assert normalize_steam_id(f"  {sid64}  ") == (acct32, sid64)

    for bad in ("", "0", "-5", "abc", True, 99999999999999999999):
        with pytest.raises(ValueError):
            normalize_steam_id(bad)

    cfg = AppConfigManager(config_path=tmp_path / "config.yaml", env={})
    assert cfg.get_value("failover.steam_id") == ""
    assert cfg.set_value("failover.steam_id", str(acct32)) == str(acct32)
    assert cfg.set_value("failover.steam_id", str(sid64)) == str(sid64)
    assert cfg.set_value("failover.steam_id", "") == ""
    with pytest.raises(ValueError):
        cfg.set_value("failover.steam_id", "not-an-id")


def test_parse_loginusers_entries_and_registry_vdf_update(tmp_path: Path):
    target_id64 = STEAM64_OFFSET + 12345
    other_id64 = STEAM64_OFFSET + 99999
    vdf = tmp_path / "config" / "loginusers.vdf"
    vdf.parent.mkdir(parents=True)
    vdf.write_text(
        f'''"users"
{{
    "{target_id64}"
    {{
        "AccountName"       "target_user"
        "PersonaName"       "Target"
        "RememberPassword"  "1"
        "MostRecent"        "0"
        "Timestamp"         "1700000000"
    }}
    "{other_id64}"
    {{
        "AccountName"       "other_user"
        "PersonaName"       "Other"
        "RememberPassword"  "0"
        "MostRecent"        "1"
        "Timestamp"         "1700000100"
    }}
}}
''',
        encoding="utf-8",
    )

    entries = DotaGameFinder.parse_loginusers_entries(vdf)
    assert len(entries) == 2
    by_id = {e.profile.steam_id64: e for e in entries}
    assert by_id[target_id64].remember_password is True
    assert by_id[other_id64].remember_password is False

    # Existing 3-tuple helper stays backwards compatible
    legacy = DotaGameFinder.parse_loginusers_vdf(vdf)
    assert len(legacy) == 2 and len(legacy[0]) == 3

    found = DotaGameFinder.find_loginuser_entry(12345, steam_roots=[tmp_path])
    assert found is not None and found.profile.account_name == "target_user"

    reg_vdf = tmp_path / "registry.vdf"
    reg_vdf.write_text(
        '''"Registry"
{
    "HKCU"
    {
        "Software"
        {
            "Valve"
            {
                "Steam"
                {
                    "AutoLoginUser"        "other_user"
                }
            }
        }
    }
}
''',
        encoding="utf-8",
    )
    ok, _msg = DotaGameFinder.set_steam_auto_login_user(
        "target_user",
        platform_name="linux",
        registry_vdf_path=reg_vdf,
    )
    assert ok is True
    assert '"target_user"' in reg_vdf.read_text(encoding="utf-8")


def test_ensure_steam_account_all_branches():
    target32 = 12345
    target64 = STEAM64_OFFSET + target32
    other64 = STEAM64_OFFSET + 99999

    target_profile = SteamProfileInfo(
        steam_id64=target64,
        account_id=target32,
        account_name="target_user",
        is_active=True,
    )
    other_profile = SteamProfileInfo(
        steam_id64=other64,
        account_id=99999,
        account_name="other_user",
        is_active=True,
    )

    # 1. Running + matches -> ok without switching
    res = DotaGameFinder.ensure_steam_account(
        target32,
        is_steam_running_fn=lambda: True,
        get_profile_fn=lambda: target_profile,
    )
    assert res.ok is True and res.switched is False

    # 2. Not running + last logged in matches -> ok without switching
    res = DotaGameFinder.ensure_steam_account(
        target64,
        is_steam_running_fn=lambda: False,
        get_profile_fn=lambda: SteamProfileInfo(steam_id64=target64, account_id=target32, is_active=False),
    )
    assert res.ok is True and res.switched is False

    # 3. Mismatch + missing from loginusers.vdf -> cancel
    res = DotaGameFinder.ensure_steam_account(
        target32,
        is_steam_running_fn=lambda: True,
        get_profile_fn=lambda: other_profile,
        find_entry_fn=lambda _sid: None,
    )
    assert res.ok is False and "not found" in res.message.lower()

    # 4. Mismatch + RememberPassword == 0 -> cancel
    res = DotaGameFinder.ensure_steam_account(
        target32,
        is_steam_running_fn=lambda: True,
        get_profile_fn=lambda: other_profile,
        find_entry_fn=lambda _sid: SteamLoginUserEntry(profile=target_profile, remember_password=False),
    )
    assert res.ok is False and "rememberpassword" in res.message.lower()

    # 5. Mismatch + RememberPassword == 1 + Steam running -> shutdown, switch, ok
    calls: list[str] = []
    res = DotaGameFinder.ensure_steam_account(
        target32,
        is_steam_running_fn=lambda: True,
        get_profile_fn=lambda: other_profile,
        find_entry_fn=lambda _sid: SteamLoginUserEntry(profile=target_profile, remember_password=True),
        shutdown_fn=lambda _sp: (calls.append("shutdown"), (True, "exited"))[1],
        set_auto_login_fn=lambda name: (calls.append(f"switch:{name}"), (True, "switched"))[1],
    )
    assert res.ok is True and res.switched is True and res.steam_was_restarted is True
    assert calls == ["shutdown", "switch:target_user"]

    # 6. Mismatch + RememberPassword == 1 + Steam stopped -> switch without shutdown
    calls.clear()
    res = DotaGameFinder.ensure_steam_account(
        target64,
        is_steam_running_fn=lambda: False,
        get_profile_fn=lambda: SteamProfileInfo(steam_id64=other64, account_id=99999, is_active=False),
        find_entry_fn=lambda _sid: SteamLoginUserEntry(profile=target_profile, remember_password=True),
        shutdown_fn=lambda _sp: (calls.append("shutdown"), (True, "exited"))[1],
        set_auto_login_fn=lambda name: (calls.append(f"switch:{name}"), (True, "switched"))[1],
    )
    assert res.ok is True and res.switched is True and res.steam_was_restarted is False
    assert calls == ["switch:target_user"]

    # 7. Graceful shutdown failure -> cancel
    res = DotaGameFinder.ensure_steam_account(
        target32,
        is_steam_running_fn=lambda: True,
        get_profile_fn=lambda: other_profile,
        find_entry_fn=lambda _sid: SteamLoginUserEntry(profile=target_profile, remember_password=True),
        shutdown_fn=lambda _sp: (False, "Steam did not exit"),
    )
    assert res.ok is False and "did not exit" in res.message.lower()


def test_failover_cli_launch_action_respects_steam_id(tmp_path: Path):
    cfg = AppConfigManager(config_path=tmp_path / "config.yaml", env={})
    creds = CredentialManager(vault_path=tmp_path / "vault.enc.json", env={})
    svc = DotaCoreService(config=cfg, credentials=creds)
    cli = FailoverCLI(ui=TerminalUI(), service=svc)

    # Without steam_id -> never calls ensure_steam_account
    with patch.object(svc, "ensure_steam_account") as mock_ensure, patch.object(
        svc, "launch_dota_via_steam", return_value=LaunchDotaResult(ok=True, message="ok")
    ) as mock_launch:
        action = cli._build_launch_action("steam_uri", None, steam_id=None)
        assert action().ok is True
        mock_ensure.assert_not_called()
        mock_launch.assert_called_once()

    # With steam_id failing -> cancels launch & returns ok=False (triggers Discord error alert)
    with patch.object(
        svc,
        "ensure_steam_account",
        return_value=SteamAccountSwitchResult(ok=False, message="Mismatch cancelled"),
    ), patch.object(svc, "launch_dota_via_steam") as mock_launch:
        action = cli._build_launch_action("steam_uri", None, steam_id="12345")
        res = action()
        assert res.ok is False and "Mismatch cancelled" in res.message
        mock_launch.assert_not_called()

    # With steam_id switched in direct mode -> starts Steam before launching dota2.exe
    with patch.object(
        svc,
        "ensure_steam_account",
        return_value=SteamAccountSwitchResult(
            ok=True,
            message="Switched",
            switched=True,
            steam_was_restarted=True,
            matched_profile=SteamProfileInfo(steam_path=tmp_path),
        ),
    ), patch.object(svc, "start_steam", return_value=(True, "started")) as mock_start, patch.object(
        svc, "launch_dota", return_value=LaunchDotaResult(ok=True, message="launched")
    ) as mock_direct:
        action = cli._build_launch_action("direct", None, steam_id="12345")
        assert action().ok is True
        mock_start.assert_called_once_with(steam_path=tmp_path)
        mock_direct.assert_called_once()

    # Invalid --steam-id fails fast with exit code 2
    with patch.object(creds, "get_secret", return_value="tok"):
        assert cli.server_command(steam_id="not-valid", dry_run=True) == 2
