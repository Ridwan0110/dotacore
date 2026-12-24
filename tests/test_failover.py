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
from backend.game_finder import DotaGameFinder, LaunchDotaResult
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
