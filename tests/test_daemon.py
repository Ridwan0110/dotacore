from __future__ import annotations

import json
from pathlib import Path
import threading
from unittest.mock import MagicMock, patch

import pytest

import dotacore.cli as dotacore
from dotacore.backend.daemon import (
    DaemonControlTask,
    DaemonManager,
    DaemonOperationResult,
    DaemonPaths,
    DaemonStatus,
    _build_windows_task_xml,
    acquire_task_locks,
    build_daemon_worker_command,
    build_ephemeral_worker_command,
    check_task_lock,
    create_daemon_logger,
    format_config_drift_warning,
    format_lock_conflict,
    install_autostart,
    parse_daemon_tasks,
    read_log_tail,
    read_pid_file,
    read_status_file,
    release_task_locks,
    resolve_windowless_python,
    task_lock_guard,
    uninstall_autostart,
    write_pid_file,
)
from dotacore.backend.service import DotaCoreService
from dotacore.backend.settings import AppConfigManager
from dotacore.frontend.cli.daemon import strip_daemon_flag


def test_parse_daemon_tasks_normalizes_and_validates():
    assert parse_daemon_tasks("") == ()
    assert parse_daemon_tasks("auto-accept, failover-send, auto-accept") == (
        "auto-accept",
        "failover-send",
    )
    assert parse_daemon_tasks(["failover-server", "auto-accept"]) == (
        "failover-server",
        "auto-accept",
    )
    with pytest.raises(ValueError, match="Unknown daemon task"):
        parse_daemon_tasks("auto-accept,bogus")


def test_daemon_config_keys_validation(tmp_path: Path):
    cfg = AppConfigManager(config_path=tmp_path / "config.yaml")
    assert cfg.get_value("daemon.tasks") == ""
    assert cfg.get_value("daemon.auto_accept_restore_focus") is False

    assert cfg.set_value("daemon.tasks", "failover-send, auto-accept, failover-send") == (
        "failover-send,auto-accept"
    )
    assert cfg.get_value("daemon.tasks") == "failover-send,auto-accept"

    assert cfg.set_value("daemon.auto_accept_restore_focus", "true") is True
    assert cfg.get_value("daemon.auto_accept_restore_focus") is True

    with pytest.raises(ValueError, match="Invalid boolean"):
        cfg.set_value("daemon.auto_accept_restore_focus", "maybe")

    with pytest.raises(ValueError, match="Unknown daemon task"):
        cfg.set_value("daemon.tasks", "invalid")


def test_resolve_windowless_python_and_worker_command(tmp_path: Path):
    py_exe = tmp_path / "python.exe"
    pyw_exe = tmp_path / "pythonw.exe"
    py_exe.write_bytes(b"")
    pyw_exe.write_bytes(b"")

    assert resolve_windowless_python(str(py_exe), platform_name="win32") == str(pyw_exe)
    assert resolve_windowless_python(str(py_exe), platform_name="linux") == str(py_exe)

    cmd = build_daemon_worker_command(
        python_executable=str(py_exe),
        platform_name="win32",
        tasks=("auto-accept", "failover-send"),
        config_path=tmp_path / "cfg.yaml",
        restore_focus=True,
    )
    assert cmd[0] == str(pyw_exe)
    assert cmd[1:5] == ["-m", "dotacore", "daemon", "_run"]
    assert "--tasks" in cmd and "auto-accept,failover-send" in cmd
    assert "--restore-focus" in cmd


def test_daemon_control_task_writes_status_and_handles_stop_file(tmp_path: Path):
    paths = DaemonPaths.resolve(tmp_path)
    stop_event = threading.Event()
    reasons: list[str] = []

    task = DaemonControlTask(
        paths=paths,
        stop_event=stop_event,
        tasks=("auto-accept",),
        pid=4242,
        status_interval=0.2,
        on_stop_requested=reasons.append,
    )
    task.start()
    assert read_pid_file(paths.pid_file) == 4242
    status = read_status_file(paths.status_file)
    assert status["running"] is True
    assert status["state"] == "running"
    assert status["tasks"] == ["auto-accept"]

    task.record_event("Lobby detected")
    task.tick()
    assert not stop_event.is_set()

    paths.stop_file.write_text("daemon_restart\n", encoding="utf-8")
    task.tick()
    assert stop_event.is_set()
    assert reasons == ["daemon_restart"]

    task.stop()
    assert not paths.pid_file.exists()
    assert not paths.stop_file.exists()
    final_status = read_status_file(paths.status_file)
    assert final_status["running"] is False
    assert final_status["state"] == "stopped"
    assert final_status["last_event"] == "Lobby detected"


def test_daemon_logger_and_tail(tmp_path: Path):
    log_file = tmp_path / "logs" / "daemon.log"
    logger = create_daemon_logger(log_file, logger_name="dotacore.daemon.test")
    for i in range(5):
        logger.info("line-%d", i)
    for handler in list(logger.handlers):
        handler.close()
        logger.removeHandler(handler)

    tail = read_log_tail(log_file, lines=2)
    assert len(tail) == 2
    assert "line-3" in tail[0]
    assert "line-4" in tail[1]


def test_daemon_manager_start_status_stop_and_stale_pid(tmp_path: Path):
    paths = DaemonPaths.resolve(tmp_path)
    alive_pids: set[int] = set()

    def fake_alive(pid: int) -> bool:
        return pid in alive_pids

    def fake_spawn(cmd, **kwargs):
        proc = MagicMock(pid=9999)
        proc.poll.return_value = None
        write_pid_file(paths.pid_file, 9999)
        alive_pids.add(9999)
        return proc

    mgr = DaemonManager(
        base_dir=tmp_path,
        platform_name="win32",
        pid_alive_fn=fake_alive,
        spawn_fn=fake_spawn,
        sleep_fn=lambda _s: None,
    )

    # Stale PID detection
    write_pid_file(paths.pid_file, 1111)
    stale = mgr.status(check_autostart=False)
    assert stale.running is False
    assert stale.state == "stale_pid"

    # Start launches detached worker and detects PID
    res = mgr.start(tasks=("auto-accept",), startup_wait_seconds=0.5)
    assert res.ok is True
    assert res.pid == 9999

    # Starting again fails cleanly
    dup = mgr.start(tasks=("auto-accept",))
    assert dup.ok is False
    assert "already running" in dup.message

    # Stop writes stop_file and cleans up when process exits
    def fake_sleep(_s: float) -> None:
        if paths.stop_file.is_file():
            alive_pids.discard(9999)

    mgr._sleep_fn = fake_sleep
    stop_res = mgr.stop(timeout_seconds=1.0, reason="test_stop")
    assert stop_res.ok is True
    assert not paths.pid_file.exists()
    assert not paths.stop_file.exists()


def test_windows_task_xml_escapes_special_chars_and_uses_interactive_token(tmp_path: Path):
    xml = _build_windows_task_xml(
        [r"C:\Redu's Life & Tools\pythonw.exe", "-m", "dotacore", "daemon", "_run", "--tasks", "auto-accept"],
        working_dir=tmp_path,
    )
    assert "InteractiveToken" in xml
    assert "LeastPrivilege" in xml
    assert "<Hidden>true</Hidden>" in xml
    assert "Redu's Life &amp; Tools" in xml


def test_install_and_uninstall_autostart_linux_and_macos(tmp_path: Path):
    fake_cmd = ["/usr/bin/python3", "-m", "dotacore", "daemon", "_run", "--tasks", "auto-accept"]
    with patch("dotacore.backend.daemon.Path.home", return_value=tmp_path), patch(
        "dotacore.backend.daemon.subprocess.run",
        return_value=MagicMock(returncode=0, stdout="", stderr=""),
    ):
        # Linux systemd --user
        res_in = install_autostart(fake_cmd, working_dir=tmp_path, platform_name="linux")
        unit_file = tmp_path / ".config" / "systemd" / "user" / "dotacore.service"
        assert res_in.ok is True
        assert unit_file.is_file()
        assert "ExecStart=/usr/bin/python3 -m dotacore daemon _run" in unit_file.read_text(encoding="utf-8")

        res_out = uninstall_autostart(platform_name="linux")
        assert res_out.ok is True
        assert not unit_file.exists()

        # macOS launchd LaunchAgent
        mac_in = install_autostart(fake_cmd, working_dir=tmp_path, platform_name="darwin")
        plist_file = tmp_path / "Library" / "LaunchAgents" / "io.dotacore.daemon.plist"
        assert mac_in.ok is True
        assert plist_file.is_file()

        mac_out = uninstall_autostart(platform_name="darwin")
        assert mac_out.ok is True
        assert not plist_file.exists()


def test_cli_daemon_commands_and_help(capsys, tmp_path: Path):
    assert dotacore.main(["daemon"]) == 0
    help_out = capsys.readouterr().out
    assert "start" in help_out
    assert "stop" in help_out
    assert "install" in help_out
    assert "_run" not in help_out

    # Start without configured tasks fails with exit code 2
    assert dotacore.main(["daemon", "start", "--config-path", str(tmp_path / "empty.yaml")]) == 2
    assert "No daemon tasks configured" in capsys.readouterr().out

    # Status JSON output
    fake_status = DaemonStatus(
        running=True,
        state="running",
        pid=1234,
        tasks=("auto-accept", "failover-send"),
        uptime_seconds=65.0,
        autostart_installed=True,
        autostart_location="Task Scheduler: DotaCoreDaemon",
    )
    with patch.object(DotaCoreService, "get_daemon_status", return_value=fake_status):
        assert dotacore.main(["daemon", "status", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["running"] is True
    assert payload["pid"] == 1234
    assert payload["tasks"] == ["auto-accept", "failover-send"]

    # Start, stop, install, uninstall dispatch via service
    ok_res = DaemonOperationResult(ok=True, message="OK", pid=1234)
    with patch.object(DotaCoreService, "start_daemon", return_value=ok_res) as mock_start:
        assert dotacore.main(["agent", "start", "--tasks", "auto-accept,failover-send"]) == 0
    assert mock_start.call_args.kwargs["tasks"] == ("auto-accept", "failover-send")

    with patch.object(DotaCoreService, "stop_daemon", return_value=ok_res) as mock_stop:
        assert dotacore.main(["daemon", "stop"]) == 0
    mock_stop.assert_called_once()

    with patch.object(DotaCoreService, "install_daemon_autostart", return_value=ok_res) as mock_inst:
        assert dotacore.main(["daemon", "install"]) == 0
    mock_inst.assert_called_once()

    # `daemon install` must NOT accept --tasks override
    with pytest.raises(SystemExit) as exc:
        dotacore.main(["daemon", "install", "--tasks", "auto-accept"])
    assert exc.value.code == 2

    # Hidden internal worker entrypoints must not appear in help
    assert "_run_ephemeral" not in help_out

    with patch.object(DotaCoreService, "uninstall_daemon_autostart", return_value=ok_res) as mock_uninst:
        assert dotacore.main(["daemon", "uninstall"]) == 0
    mock_uninst.assert_called_once()

    with patch.object(DotaCoreService, "stop_daemon", return_value=ok_res) as mock_stop_eph:
        assert dotacore.main(["daemon", "stop", "--task", "archive"]) == 0
    assert mock_stop_eph.call_args.kwargs["task"] == "archive"

    with patch.object(DotaCoreService, "stop_daemon", return_value=ok_res) as mock_stop_all:
        assert dotacore.main(["daemon", "stop", "--all"]) == 0
    assert mock_stop_all.call_args.kwargs["stop_all"] is True


def test_task_locks_and_conflict_rollback(tmp_path: Path):
    paths = DaemonPaths.resolve(tmp_path)
    alive = {1001, 2002}

    ok, conflict = acquire_task_locks(
        paths, ("auto-accept",), owner="primary", pid=1001, pid_alive_fn=alive.__contains__
    )
    assert ok is True and conflict is None

    # Acquiring overlapping tuple fails and rolls back the non-overlapping lock
    ok2, conflict2 = acquire_task_locks(
        paths,
        ("failover-send", "auto-accept"),
        owner="ephemeral",
        pid=2002,
        pid_alive_fn=alive.__contains__,
    )
    assert ok2 is False
    assert conflict2 is not None and conflict2.task == "auto-accept" and conflict2.pid == 1001
    assert check_task_lock(paths, "failover-send", pid_alive_fn=alive.__contains__) is None

    # Dead PID lock is auto-cleaned
    alive.discard(1001)
    assert check_task_lock(paths, "auto-accept", pid_alive_fn=alive.__contains__) is None

    # Global archive lock works and releases cleanly
    alive.add(2002)
    ok_a, _ = acquire_task_locks(
        paths, ("archive",), owner="ephemeral", pid=2002, pid_alive_fn=alive.__contains__
    )
    assert ok_a is True
    release_task_locks(paths, ("archive",), pid=2002)
    assert check_task_lock(paths, "archive", pid_alive_fn=alive.__contains__) is None


def test_config_drift_warning_in_control_task_and_status(tmp_path: Path, capsys):
    paths = DaemonPaths.resolve(tmp_path)
    stop_event = threading.Event()
    current_cfg = {"tasks": ["auto-accept"], "auto_accept_restore_focus": False}
    warnings: list[str] = []

    task = DaemonControlTask(
        paths=paths,
        stop_event=stop_event,
        tasks=("auto-accept",),
        pid=5555,
        config_source="config",
        config_snapshot=dict(current_cfg),
        current_config_fn=lambda: current_cfg,
        on_config_drift=warnings.append,
        status_interval=0.2,
    )
    task.start()
    task.tick()
    assert warnings == []

    # Mutate config while daemon is running
    current_cfg["tasks"] = ["auto-accept", "failover-send"]
    task._next_status_write = 0.0
    task.tick()
    assert len(warnings) == 1
    assert "dotacore daemon restart" in warnings[0]

    # Same drift does not spam duplicate warnings
    task._next_status_write = 0.0
    task.tick()
    assert len(warnings) == 1

    # DaemonManager.status surfaces config_stale & config_warning
    mgr = DaemonManager(base_dir=tmp_path, pid_alive_fn=lambda p: p == 5555)
    st = mgr.status(check_autostart=False, current_config_snapshot=current_cfg)
    assert st.running is True
    assert st.config_stale is True
    assert st.config_warning and "dotacore daemon restart" in st.config_warning

    assert format_config_drift_warning(current_cfg, current_cfg) is None


def test_ephemeral_daemon_flag_dispatch_and_validation(tmp_path: Path, capsys):
    assert strip_daemon_flag(["archive", "-p", "123", "-d", "--result", "win"]) == [
        "archive",
        "-p",
        "123",
        "--result",
        "win",
    ]
    cmd = build_ephemeral_worker_command(
        task_key="archive",
        forwarded_argv=["archive", "-p", "123"],
        python_executable="/usr/bin/python3",
        platform_name="linux",
    )
    assert cmd == ["/usr/bin/python3", "-m", "dotacore", "daemon", "_run_ephemeral", "--task", "archive", "--", "archive", "-p", "123"]

    ok_res = DaemonOperationResult(ok=True, message="Launched ephemeral", pid=3333)
    with patch.object(DotaCoreService, "start_ephemeral_daemon", return_value=ok_res) as mock_eph:
        assert dotacore.main(["dota", "auto-accept", "-d", "--restore-focus"]) == 0
        assert mock_eph.call_args.kwargs["task_key"] == "auto-accept"
        assert "--restore-focus" in mock_eph.call_args.kwargs["forwarded_argv"]
        assert "-d" not in mock_eph.call_args.kwargs["forwarded_argv"]

    with patch.object(DotaCoreService, "start_ephemeral_daemon", return_value=ok_res) as mock_eph:
        assert dotacore.main(["archive", "-p", "86745124", "--daemon"]) == 0
        assert mock_eph.call_args.kwargs["task_key"] == "archive"
        assert "--daemon" not in mock_eph.call_args.kwargs["forwarded_argv"]

    with patch.object(DotaCoreService, "start_ephemeral_daemon", return_value=ok_res) as mock_eph:
        assert dotacore.main(["failover", "send", "-d"]) == 0
        assert mock_eph.call_args.kwargs["task_key"] == "failover-send"

    with patch.object(DotaCoreService, "start_ephemeral_daemon", return_value=ok_res) as mock_eph:
        assert dotacore.main(["failover", "server", "--daemon"]) == 0
        assert mock_eph.call_args.kwargs["task_key"] == "failover-server"

    # Validation guards for archive --daemon
    with pytest.raises(SystemExit) as exc:
        dotacore.main(["archive", "-d"])
    assert exc.value.code == 2
    assert "--daemon requires --profile" in capsys.readouterr().err

    with pytest.raises(SystemExit) as exc:
        dotacore.main(["archive", "-d", "list"])
    assert exc.value.code == 2
    assert "--daemon cannot be used with 'archive list'" in capsys.readouterr().err

    with pytest.raises(SystemExit) as exc:
        dotacore.main(["archive", "list", "-d"])
    assert exc.value.code == 2
    assert "unrecognized arguments" in capsys.readouterr().err


def test_foreground_runners_respect_task_locks(tmp_path: Path, monkeypatch):
    from dotacore.frontend.cli.failover import FailoverCLI
    from dotacore.frontend.cli.watcher import MatchWatchRunner

    monkeypatch.setenv("DOTACORE_CONFIG_DIR", str(tmp_path))
    paths = DaemonPaths.resolve(tmp_path)
    fake_log = tmp_path / "console.log"
    fake_log.write_text("", encoding="utf-8")

    # Simulate primary daemon holding auto-accept and failover-send locks under another live PID
    other_pid = 999991
    alive = {other_pid}
    acquire_task_locks(
        paths,
        ("auto-accept", "failover-send", "failover-server"),
        owner="primary",
        pid=other_pid,
        pid_alive_fn=alive.__contains__,
    )

    with patch("dotacore.backend.daemon.is_pid_running", side_effect=lambda p: p in alive or p == other_pid):
        # 1. Foreground MatchWatchRunner (auto-accept) must refuse
        ui = MagicMock()
        service = DotaCoreService()
        runner = MatchWatchRunner(
            ui=ui,
            service=service,
            auto_accept_match=True,
            dota_log_path=fake_log,
            dry_run_auto_accept=True,
        )
        with patch.object(service, "create_watch_engine") as mock_engine:
            assert runner.run() == 1
            mock_engine.assert_not_called()
        assert "already running" in ui.print_error.call_args[0][0]
        assert "primary daemon" in ui.print_error.call_args[0][0]

        # 2. Foreground FailoverCLI.send_command must refuse
        fo_ui = MagicMock()
        fo_service = DotaCoreService(config=AppConfigManager(config_path=tmp_path / "cfg.yaml"))
        fo_service.config.set_value("failover.target_url", "http://127.0.0.1:8765")
        fo_cli = FailoverCLI(ui=fo_ui, service=fo_service)
        with patch.object(fo_cli, "_resolve_token", return_value="tok-1234567890abcdef"), patch.object(
            fo_service, "create_watch_engine"
        ) as mock_fo_engine:
            assert fo_cli.send_command() == 1
            mock_fo_engine.assert_not_called()
        assert "already running" in fo_ui.print_error.call_args[0][0]

    # 3. Foreground task_lock_guard acquires/releases cleanly & preserves same-PID ephemeral lock
    with task_lock_guard(("archive",), owner="foreground", base_dir=tmp_path) as (ok, conflict):
        assert ok is True and conflict is None
        holder = check_task_lock(paths, "archive", pid_alive_fn=lambda _p: True)
        assert holder is not None and holder.owner == "foreground"
        assert "foreground" in format_lock_conflict(holder)
    assert check_task_lock(paths, "archive", pid_alive_fn=lambda _p: True) is None

    # Same-PID re-entrancy (like `_run_ephemeral` -> `main()`) keeps `ephemeral` owner and lock intact
    acquire_task_locks(paths, ("archive",), owner="ephemeral", pid_alive_fn=lambda _p: True)
    try:
        with task_lock_guard(("archive",), owner="foreground", base_dir=tmp_path, pid_alive_fn=lambda _p: True) as (ok, conflict):
            assert ok is True and conflict is None
        still_held = check_task_lock(paths, "archive", pid_alive_fn=lambda _p: True)
        assert still_held is not None and still_held.owner == "ephemeral"
    finally:
        release_task_locks(paths, ("archive",))


def test_archive_daemon_task_and_config_defaults(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("DOTACORE_CONFIG_DIR", str(tmp_path))
    cfg = AppConfigManager()

    # Default archive.dir resolves dynamically from DOTACORE_CONFIG_DIR
    expected_default_dir = str(tmp_path / "replays")
    assert cfg.get_value("archive.dir") == expected_default_dir
    archive_dir_entry = next(e for e in cfg.list_entries() if e.key == "archive.dir")
    assert archive_dir_entry.value == expected_default_dir
    assert archive_dir_entry.default == expected_default_dir

    # `archive` is accepted in daemon.tasks
    assert cfg.set_value("daemon.tasks", "auto-accept,failover-send,archive") == (
        "auto-accept,failover-send,archive"
    )
    assert cfg.set_value("archive.profile_id", "https://www.opendota.com/players/86745124") == "86745124"
    assert cfg.set_value("archive.interval_hours", "3.5") == 3.5
    assert cfg.set_value("archive.scan_limit", "25") == 25
    assert cfg.set_value("archive.dir", str(tmp_path / "my_archive")) == str(tmp_path / "my_archive")
    assert cfg.set_value("archive.no_parse", "true") is True

    # Running plain `dotacore archive` starts archiving immediately using config defaults
    with patch("dotacore.cli.MatchWatchRunner") as mock_runner_cls:
        mock_runner_cls.return_value.run.return_value = 0
        assert dotacore.main(["archive"]) == 0
    kwargs = mock_runner_cls.call_args.kwargs
    assert kwargs["archive_matches"] is True
    assert kwargs["profile_id"] == "86745124"
    assert kwargs["archive_interval_hours"] == 3.5
    assert kwargs["archive_limit"] == 25
    assert kwargs["archive_dir"] == tmp_path / "my_archive"
    assert kwargs["auto_parse"] is False

    # Config drift warning detects archive.interval_hours changes when `archive` is enabled
    run_snap = {
        "tasks": ["archive"],
        "auto_accept_restore_focus": False,
        "archive_profile_id": "86745124",
        "archive_interval_hours": 3.5,
        "archive_scan_limit": 25,
        "archive_dir": "",
        "archive_no_parse": False,
    }
    cur_snap = dict(run_snap, archive_interval_hours=12.0)
    warn = format_config_drift_warning(run_snap, cur_snap)
    assert warn is not None and "archive_interval_hours" in warn
