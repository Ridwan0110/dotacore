"""CLI handlers for the `dotacore failover` subcommand group."""

from __future__ import annotations

from getpass import getpass
import json
from pathlib import Path
import secrets
import signal
import socket
import sys
import threading
from typing import Callable, Optional

from dotacore.backend.config import (
    FAILOVER_DOTA_LAUNCH_MAX_ATTEMPTS,
    FAILOVER_DOTA_LAUNCH_WAIT_SECONDS,
    FAILOVER_MAX_INTERVAL_SECONDS,
    FAILOVER_MAX_TIMEOUT_SECONDS,
    FAILOVER_MIN_INTERVAL_SECONDS,
    FAILOVER_MIN_TIMEOUT_SECONDS,
    FAILOVER_PROGRESS_NOTIFY_DELAY_SECONDS,
    FAILOVER_STEAM_LOGIN_MAX_ATTEMPTS,
    FAILOVER_STEAM_LOGIN_WAIT_SECONDS,
)
from dotacore.backend.credentials import CredentialManager, validate_secret_value
from dotacore.backend.daemon import format_lock_conflict, task_lock_guard
from dotacore.backend.exceptions import (
    CredentialError,
    FailoverAuthError,
    FailoverTransportError,
)
from dotacore.backend.failover import (
    FailoverTriggerEvent,
    build_trigger_discord_fields,
)
from dotacore.backend.game_finder import DotaGameFinder, LaunchDotaResult, normalize_steam_id
from dotacore.backend.service import DotaCoreService
from dotacore.backend.settings import AppConfigManager, ConfigError
from dotacore.backend.watch_tasks import FailoverHeartbeatTask, FailoverStandbyTask
from .credentials import CredentialsCLI
from .ui import TerminalUI


class FailoverCLI:
    """Executes `failover setup|server|send|status|stand-down|reset` CLI commands."""

    def __init__(
        self,
        ui: TerminalUI,
        service: Optional[DotaCoreService] = None,
        *,
        config_path: Optional[Path] = None,
        vault_path: Optional[Path] = None,
        dota_path: Optional[Path] = None,
    ):
        self.ui = ui
        if service is not None:
            self.service = service
        else:
            cfg = AppConfigManager(config_path=config_path)
            creds = CredentialManager(vault_path=vault_path)
            self.service = DotaCoreService(
                config=cfg,
                credentials=creds,
                dota_path=dota_path,
            )

    def _resolve_token(self) -> Optional[str]:
        try:
            token = self.service.get_credential("failover_token")
        except CredentialError as exc:
            self.ui.print_error(f"Failed reading failover_token: {exc}")
            return None
        if not token:
            self.ui.print_error(
                "Missing 'failover_token'. Set it via:\n"
                "  dotacore credentials set failover_token\n"
                "or set the DOTACORE_FAILOVER_TOKEN environment variable."
            )
            return None
        return token

    def _resolve_discord_webhook(self, cli_override: Optional[str]) -> Optional[str]:
        if cli_override is not None:
            cleaned = cli_override.strip()
            return cleaned or None
        try:
            return self.service.get_credential("discord_webhook")
        except CredentialError as exc:
            self.ui.print_warning(f"Could not read stored discord_webhook: {exc}")
            return None

    def _resolve_target_url(self, cli_override: Optional[str]) -> Optional[str]:
        if cli_override is not None and cli_override.strip():
            return cli_override.strip()
        try:
            cfg_val = str(self.service.get_config("failover.target_url") or "").strip()
        except (ValueError, ConfigError) as exc:
            self.ui.print_error(str(exc))
            return None
        if not cfg_val:
            self.ui.print_error(
                "Missing target URL. Pass --target http://<backup-ip>:<port> "
                "or persist it with:\n"
                "  dotacore config set failover.target_url http://<tailscale-ip>:8765"
            )
            return None
        return cfg_val

    def _build_launch_action(
        self,
        launch_mode: str,
        launch_extra_args: Optional[list[str]],
        steam_id: Optional[str] = None,
    ):
        def _launch() -> LaunchDotaResult:
            warnings: list[str] = []

            # 1. Warn (do not refuse) when steam_uri receives extra launch options.
            if launch_mode == "steam_uri" and launch_extra_args:
                msg = (
                    "steam_uri mode with --dota-launch-options triggers Steam's "
                    "'Confirm Launch Parameters' popup, which can block unattended launch."
                )
                warnings.append(msg)
                self.ui.print_warning(msg)

            # 2. Check Dota 2 update StateFlags and include in warnings if pending/active.
            update_status = self.service.get_dota_update_status()
            if update_status.needs_update:
                warnings.append(update_status.description)
                self.ui.print_warning(update_status.description)

            # 3. Verify/switch Steam account, guard Offline Mode, and wait for login.
            target_steam_path: Optional[Path] = None
            if steam_id:
                check_res = self.service.ensure_steam_account(steam_id)
                if not check_res.ok:
                    self.ui.print_error(check_res.message)
                    return LaunchDotaResult(
                        ok=False,
                        message=check_res.message,
                        warnings=tuple(warnings),
                    )
                self.ui.print_info(check_res.message)
                target_steam_path = (
                    check_res.matched_profile.steam_path
                    if check_res.matched_profile is not None
                    else None
                )
                if check_res.wants_offline_mode:
                    offline_msg = (
                        f"Steam account {steam_id} has WantsOfflineMode=1; "
                        "starting Steam only and skipping Dota 2 launch."
                    )
                    warnings.append(offline_msg)
                    self.ui.print_warning(offline_msg)
                    if not self.service.is_steam_running():
                        ok_start, start_msg = self.service.start_steam(steam_path=target_steam_path)
                        if ok_start:
                            self.ui.print_info(start_msg)
                        else:
                            warnings.append(start_msg)
                            self.ui.print_warning(start_msg)
                    return LaunchDotaResult(
                        ok=False,
                        message=offline_msg,
                        warnings=tuple(warnings),
                    )

                if check_res.switched or not self.service.is_steam_running():
                    ok_login, login_msg = self.service.wait_for_steam_login(
                        steam_id,
                        steam_path=target_steam_path,
                        timeout_seconds=FAILOVER_STEAM_LOGIN_WAIT_SECONDS,
                        max_attempts=FAILOVER_STEAM_LOGIN_MAX_ATTEMPTS,
                    )
                    if not ok_login:
                        self.ui.print_error(login_msg)
                        return LaunchDotaResult(
                            ok=False,
                            message=login_msg,
                            warnings=tuple(warnings),
                        )
                    self.ui.print_info(login_msg)
            else:
                # Without configured steam_id, still guard active/last account against Offline Mode.
                profile = self.service.get_steam_profile()
                if profile is not None and profile.steam_id64 is not None:
                    entry = self.service.find_loginuser_entry(profile.steam_id64)
                    if entry is not None and entry.wants_offline_mode:
                        offline_msg = (
                            f"Steam account {profile.steam_id64} has WantsOfflineMode=1; "
                            "starting Steam only and skipping Dota 2 launch."
                        )
                        warnings.append(offline_msg)
                        self.ui.print_warning(offline_msg)
                        if not self.service.is_steam_running():
                            ok_start, start_msg = self.service.start_steam(
                                steam_path=entry.profile.steam_path
                            )
                            if ok_start:
                                self.ui.print_info(start_msg)
                            else:
                                warnings.append(start_msg)
                                self.ui.print_warning(start_msg)
                        return LaunchDotaResult(
                            ok=False,
                            message=offline_msg,
                            warnings=tuple(warnings),
                        )

            # 4. Launch Dota 2 and verify process appears (30s x 2 attempts, warning only).
            last_res: Optional[LaunchDotaResult] = None
            for attempt in range(1, FAILOVER_DOTA_LAUNCH_MAX_ATTEMPTS + 1):
                if launch_mode == "steam_uri":
                    last_res = self.service.launch_dota_via_steam(extra_args=launch_extra_args)
                else:
                    last_res = self.service.launch_dota(extra_args=launch_extra_args)

                if not last_res.ok:
                    if attempt < FAILOVER_DOTA_LAUNCH_MAX_ATTEMPTS:
                        self.ui.print_warning(
                            f"Launch attempt {attempt}/{FAILOVER_DOTA_LAUNCH_MAX_ATTEMPTS} failed: "
                            f"{last_res.message}; retrying..."
                        )
                        continue
                    return LaunchDotaResult(
                        ok=False,
                        message=last_res.message,
                        executable=last_res.executable,
                        pid=last_res.pid,
                        warnings=tuple(warnings),
                    )

                if self.service.wait_for_dota_running(
                    timeout_seconds=FAILOVER_DOTA_LAUNCH_WAIT_SECONDS
                ):
                    return LaunchDotaResult(
                        ok=True,
                        message=f"{last_res.message} (verified running on attempt {attempt}/{FAILOVER_DOTA_LAUNCH_MAX_ATTEMPTS})",
                        executable=last_res.executable,
                        pid=last_res.pid,
                        warnings=tuple(warnings),
                    )

                if attempt < FAILOVER_DOTA_LAUNCH_MAX_ATTEMPTS:
                    self.ui.print_warning(
                        f"dota2 process not detected within {FAILOVER_DOTA_LAUNCH_WAIT_SECONDS:g}s "
                        f"after attempt {attempt}/{FAILOVER_DOTA_LAUNCH_MAX_ATTEMPTS}; retrying launch..."
                    )

            unverified_msg = (
                f"Dota 2 launch was requested ({FAILOVER_DOTA_LAUNCH_MAX_ATTEMPTS} attempts), "
                f"but the dota2 process was not detected within {FAILOVER_DOTA_LAUNCH_WAIT_SECONDS:g}s per attempt."
            )
            warnings.append(unverified_msg)
            self.ui.print_warning(unverified_msg)
            assert last_res is not None
            return LaunchDotaResult(
                ok=True,
                message=last_res.message,
                executable=last_res.executable,
                pid=last_res.pid,
                warnings=tuple(warnings),
            )

        return _launch

    def _build_discord_notifier(self, webhook_url: Optional[str]):
        if not webhook_url:
            return None

        def _notify(event: FailoverTriggerEvent) -> None:
            if event.dry_run:
                title = "DotaCore Failover Triggered (DRY RUN)"
                color = 0x3498DB
            elif event.skipped_already_running:
                title = "DotaCore Failover Triggered (Already Running)"
                color = 0xF1C40F
            elif event.launched and event.warnings:
                title = "DotaCore Failover Triggered — Warning"
                color = 0xF1C40F
            elif event.launched:
                title = "DotaCore Failover Triggered — Dota 2 Launching"
                color = 0xE74C3C
            else:
                title = "DotaCore Failover Triggered — Launch Failed"
                color = 0x992D22

            description = (
                f"Missed heartbeat from **{event.sender_id or 'unknown'}** "
                f"for **{event.timeout_seconds:g}s**."
            )
            res = self.service.send_discord_notification(
                webhook_url,
                title=title,
                description=description,
                color=color,
                fields=build_trigger_discord_fields(event),
            )
            if res.ok:
                self.ui.print_info(res.message)
            else:
                self.ui.print_warning(res.message)

        return _notify

    def _build_discord_progress_notifier(self, webhook_url: Optional[str]):
        if not webhook_url:
            return None

        def _notify_progress(event: FailoverTriggerEvent) -> None:
            description = (
                f"Power outage detected from **{event.sender_id or 'unknown'}**. "
                f"Launching Dota 2 is still in progress (taking longer than "
                f"{FAILOVER_PROGRESS_NOTIFY_DELAY_SECONDS:g}s)."
            )
            res = self.service.send_discord_notification(
                webhook_url,
                title="DotaCore Failover In Progress",
                description=description,
                color=0x3498DB,
                fields=build_trigger_discord_fields(event),
            )
            if res.ok:
                self.ui.print_info(res.message)
            else:
                self.ui.print_warning(res.message)

        return _notify_progress

    def _notify_recovery(self, webhook_url: Optional[str], sender_id: str) -> None:
        if not webhook_url:
            return
        res = self.service.send_discord_notification(
            webhook_url,
            title="DotaCore Primary Recovered",
            description=(
                f"Primary sender **{sender_id}** resumed heartbeats. "
                "Backup remains latched (`triggered`) until you run `failover reset`."
            ),
            color=0x2ECC71,
        )
        if not res.ok:
            self.ui.print_warning(res.message)

    def _on_task_error(self, task, exc: Exception) -> None:
        self.ui.print_error(f"Watch task '{task.name}' error: {exc}")

    def server_command(
        self,
        *,
        bind_host: Optional[str] = None,
        port: Optional[int] = None,
        timeout_seconds: Optional[float] = None,
        launch_mode: Optional[str] = None,
        steam_id: Optional[str] = None,
        discord_webhook: Optional[str] = None,
        dota_launch_options: Optional[str] = None,
        skip_auto_switch: bool = False,
        dry_run: bool = False,
        stop_event: Optional[threading.Event] = None,
    ) -> int:
        """Run the backup failover HTTP server and dead-man timer."""
        token = self._resolve_token()
        if not token:
            return 1

        try:
            host = (
                bind_host.strip()
                if bind_host is not None and bind_host.strip()
                else str(self.service.get_config("failover.bind_host"))
            )
            resolved_port = (
                int(port)
                if port is not None
                else int(self.service.get_config("failover.port"))
            )
            resolved_timeout = (
                float(timeout_seconds)
                if timeout_seconds is not None
                else float(self.service.get_config("failover.timeout_seconds"))
            )
            resolved_launch_mode = (
                launch_mode.strip().lower()
                if launch_mode is not None
                else str(self.service.get_config("failover.launch_mode"))
            )
            raw_steam_id = (
                steam_id.strip()
                if steam_id is not None
                else str(self.service.get_config("failover.steam_id") or "").strip()
            )
            resolved_steam_id: Optional[str] = raw_steam_id or None
            steam_id_label = "disabled"
            if resolved_steam_id is not None:
                acct_id, sid64 = normalize_steam_id(resolved_steam_id)
                steam_id_label = f"{sid64} (account_id={acct_id})"
        except (ValueError, ConfigError) as exc:
            self.ui.print_error(str(exc))
            return 2

        if not (1 <= resolved_port <= 65535):
            self.ui.print_error(f"Invalid port {resolved_port}. Expected 1..65535.")
            return 2
        if not (FAILOVER_MIN_TIMEOUT_SECONDS <= resolved_timeout <= FAILOVER_MAX_TIMEOUT_SECONDS):
            self.ui.print_error(
                f"Timeout must be between {FAILOVER_MIN_TIMEOUT_SECONDS:g}s and "
                f"{FAILOVER_MAX_TIMEOUT_SECONDS:g}s."
            )
            return 2

        launch_extra_args: Optional[list[str]] = None
        if dota_launch_options is not None:
            try:
                launch_extra_args = DotaGameFinder.parse_launch_options(dota_launch_options)
            except ValueError as exc:
                self.ui.print_error(f"Invalid --dota-launch-options value: {exc}")
                return 2

        webhook_url = self._resolve_discord_webhook(discord_webhook)
        if host in ("0.0.0.0", "::"):
            self.ui.print_warning(
                f"Binding to '{host}' exposes the listener on all network interfaces. "
                "Prefer binding to your Tailscale IP (e.g. 100.x.y.z) when possible."
            )

        bind_label = f"{host}:{resolved_port}"
        state_machine = self.service.create_failover_state_machine(
            timeout_seconds=resolved_timeout,
            launch_mode=resolved_launch_mode,
            bind_label=bind_label,
            dry_run=dry_run,
            launch_fn=self._build_launch_action(
                resolved_launch_mode,
                launch_extra_args,
                steam_id=resolved_steam_id,
            ),
            notify_fn=self._build_discord_notifier(webhook_url),
            progress_notify_fn=self._build_discord_progress_notifier(webhook_url),
            progress_notify_delay_seconds=FAILOVER_PROGRESS_NOTIFY_DELAY_SECONDS,
            discord_webhook_configured=bool(webhook_url),
            on_info=self.ui.print_info,
            on_warning=self.ui.print_warning,
            on_recovered=lambda sender: self._notify_recovery(webhook_url, sender),
        )
        server = self.service.create_failover_server(
            token=token,
            state_machine=state_machine,
            host=host,
            port=resolved_port,
        )
        task = FailoverStandbyTask(server=server, state_machine=state_machine)

        event = stop_event or threading.Event()
        prev_sigterm = None
        if threading.current_thread() is threading.main_thread() and hasattr(signal, "SIGTERM"):
            prev_sigterm = signal.getsignal(signal.SIGTERM)
            signal.signal(signal.SIGTERM, lambda _sig, _frame: event.set())

        with task_lock_guard(("failover-server",), owner="foreground") as (acquired, conflict):
            if not acquired and conflict is not None:
                if prev_sigterm is not None:
                    signal.signal(signal.SIGTERM, prev_sigterm)
                self.ui.print_error(format_lock_conflict(conflict))
                return 1

            self.ui.print_section("Failover Server")
            self.ui.print_info(f"Listening on: http://{bind_label}")
            self.ui.print_info(f"Timeout: {resolved_timeout:g}s | Launch mode: {resolved_launch_mode}")
            self.ui.print_info(f"Steam ID check: {steam_id_label}")
            self.ui.print_info(
                f"Discord alerts: {'configured' if webhook_url else 'not configured'}"
            )
            if dry_run:
                self.ui.print_warning("DRY RUN enabled — Dota 2 will NOT actually be launched.")

            startup_check = self.service.run_failover_startup_checks(
                steam_id=resolved_steam_id,
                launch_mode=resolved_launch_mode,
                extra_args=launch_extra_args,
                auto_switch_steam_account=not skip_auto_switch,
            )
            self.ui.print_section("Startup Check")
            for check in startup_check.checks:
                if check.ok:
                    self.ui.print_info(f"[OK] {check.message}")
                else:
                    self.ui.print_warning(f"[WARN] {check.message}")

            self.ui.print_info("Waiting for heartbeats. Press Ctrl+C to stop.")

            engine = self.service.create_watch_engine(tasks=[task], on_error=self._on_task_error)
            try:
                engine.run(stop_event=event)
            except OSError as exc:
                self.ui.print_error(f"Failed to start failover server on {bind_label}: {exc}")
                return 1
            except KeyboardInterrupt:
                pass
            finally:
                if prev_sigterm is not None:
                    signal.signal(signal.SIGTERM, prev_sigterm)

            self.ui.print_info("Failover server stopped.")
            return 0

    def send_command(
        self,
        *,
        target_url: Optional[str] = None,
        interval_seconds: Optional[float] = None,
        ready_mode: Optional[str] = None,
        sender_id: Optional[str] = None,
        dota_log_path: Optional[Path] = None,
        stop_event: Optional[threading.Event] = None,
    ) -> int:
        """Monitor local Dota 2 state and send heartbeats to the backup failover server."""
        token = self._resolve_token()
        if not token:
            return 1
        resolved_target = self._resolve_target_url(target_url)
        if not resolved_target:
            return 1

        try:
            resolved_interval = (
                float(interval_seconds)
                if interval_seconds is not None
                else float(self.service.get_config("failover.interval_seconds"))
            )
            resolved_ready_mode = (
                ready_mode.strip().lower()
                if ready_mode is not None
                else str(self.service.get_config("failover.ready_mode"))
            )
            client = self.service.create_failover_client(resolved_target, token)
        except (ValueError, ConfigError, FailoverAuthError) as exc:
            self.ui.print_error(str(exc))
            return 2

        if not (FAILOVER_MIN_INTERVAL_SECONDS <= resolved_interval <= FAILOVER_MAX_INTERVAL_SECONDS):
            self.ui.print_error(
                f"Interval must be between {FAILOVER_MIN_INTERVAL_SECONDS:g}s and "
                f"{FAILOVER_MAX_INTERVAL_SECONDS:g}s."
            )
            client.close()
            return 2

        resolved_sender_id = (sender_id or socket.gethostname() or "primary").strip()[:64]

        def _resolve_log() -> Optional[Path]:
            if dota_log_path is not None:
                return Path(dota_log_path).expanduser()
            return self.service.get_console_log_path()

        task = FailoverHeartbeatTask(
            client=client,
            sender_id=resolved_sender_id,
            ready_mode=resolved_ready_mode,
            interval_seconds=resolved_interval,
            is_running_fn=self.service.is_dota_running,
            log_path_resolver=_resolve_log,
            on_info=self.ui.print_info,
            on_success=self.ui.print_success,
            on_warning=self.ui.print_warning,
        )

        event = stop_event or threading.Event()
        prev_sigterm = None
        if threading.current_thread() is threading.main_thread() and hasattr(signal, "SIGTERM"):
            prev_sigterm = signal.getsignal(signal.SIGTERM)

            def _on_sigterm(_sig, _frame) -> None:
                task.set_stop_reason("graceful_shutdown")
                event.set()

            signal.signal(signal.SIGTERM, _on_sigterm)

        with task_lock_guard(("failover-send",), owner="foreground") as (acquired, conflict):
            if not acquired and conflict is not None:
                if prev_sigterm is not None:
                    signal.signal(signal.SIGTERM, prev_sigterm)
                self.ui.print_error(format_lock_conflict(conflict))
                return 1

            self.ui.print_section("Failover Sender")
            self.ui.print_info(f"Target: {resolved_target}")
            self.ui.print_info(
                f"Sender ID: {resolved_sender_id} | Ready mode: {resolved_ready_mode} | "
                f"Interval: {resolved_interval:g}s"
            )
            self.ui.print_info(
                "Graceful exit (Ctrl+C / SIGTERM) sends stand-down; "
                "sudden power loss skips stand-down and triggers backup launch."
            )

            auth_failed = False

            def _on_err(t, exc: Exception) -> None:
                nonlocal auth_failed
                if isinstance(exc, FailoverAuthError):
                    auth_failed = True
                    task.set_stop_reason("auth_error")
                    event.set()
                self._on_task_error(t, exc)

            engine = self.service.create_watch_engine(tasks=[task], on_error=_on_err)
            try:
                engine.run(stop_event=event)
            except KeyboardInterrupt:
                pass
            finally:
                if prev_sigterm is not None:
                    signal.signal(signal.SIGTERM, prev_sigterm)

            if auth_failed:
                return 1
            self.ui.print_info("Failover sender stopped.")
            return 0

    def status_command(self, *, target_url: Optional[str] = None, as_json: bool = False) -> int:
        token = self._resolve_token()
        if not token:
            return 1
        resolved_target = self._resolve_target_url(target_url)
        if not resolved_target:
            return 1

        try:
            with self.service.create_failover_client(resolved_target, token) as client:
                data = client.get_status()
        except (ValueError, FailoverAuthError, FailoverTransportError) as exc:
            self.ui.print_error(str(exc))
            return 1

        if as_json:
            sys.stdout.write(json.dumps(data, indent=2) + "\n")
            return 0

        self.ui.print_section("Failover Server Status")
        self.ui.print_info(f"State: {str(data.get('state', 'unknown')).upper()}")
        self.ui.print_info(f"Bind: {data.get('bind')} | Launch mode: {data.get('launch_mode')}")
        self.ui.print_info(
            f"Ready mode: {data.get('ready_mode')} | Timeout: {data.get('timeout_seconds')}s"
        )
        if data.get("seconds_until_trigger") is not None:
            self.ui.print_info(f"Seconds until trigger: {data.get('seconds_until_trigger')}s")
        self.ui.print_info(
            f"Last sender: {data.get('last_sender_id') or '-'} | "
            f"Heartbeat age: {data.get('last_heartbeat_age_seconds') if data.get('last_heartbeat_age_seconds') is not None else '-'}s"
        )
        self.ui.print_info(
            f"Triggers: {data.get('trigger_count', 0)} | "
            f"Discord alerts: {'configured' if data.get('discord_webhook_configured') else 'not configured'} | "
            f"Dry run: {bool(data.get('dry_run'))}"
        )
        if data.get("last_launch_message"):
            self.ui.print_info(f"Last outcome: {data.get('last_launch_message')}")
        return 0

    def stand_down_command(
        self,
        *,
        target_url: Optional[str] = None,
        reason: str = "manual_cli",
        sender_id: Optional[str] = None,
    ) -> int:
        token = self._resolve_token()
        if not token:
            return 1
        resolved_target = self._resolve_target_url(target_url)
        if not resolved_target:
            return 1
        resolved_sender = (sender_id or socket.gethostname() or "manual").strip()[:64]
        try:
            with self.service.create_failover_client(resolved_target, token) as client:
                data = client.send_stand_down(sender_id=resolved_sender, reason=reason)
        except (ValueError, FailoverAuthError, FailoverTransportError) as exc:
            self.ui.print_error(str(exc))
            return 1
        self.ui.print_success(
            f"Stand-down sent (state={data.get('state')}, changed={data.get('changed')}, reason={reason})."
        )
        return 0

    def reset_command(
        self,
        *,
        target_url: Optional[str] = None,
        reason: str = "manual_reset",
        sender_id: Optional[str] = None,
    ) -> int:
        token = self._resolve_token()
        if not token:
            return 1
        resolved_target = self._resolve_target_url(target_url)
        if not resolved_target:
            return 1
        resolved_sender = (sender_id or socket.gethostname() or "manual").strip()[:64]
        try:
            with self.service.create_failover_client(resolved_target, token) as client:
                data = client.send_reset(sender_id=resolved_sender, reason=reason)
        except (ValueError, FailoverAuthError, FailoverTransportError) as exc:
            self.ui.print_error(str(exc))
            return 1
        self.ui.print_success(
            f"Failover reset: {data.get('previous_state')} -> {data.get('state')}."
        )
        return 0

    def _normalize_role(self, raw: str) -> Optional[str]:
        val = raw.strip().lower()
        if not val:
            return "server"
        aliases = {
            "server": "server",
            "standby": "server",
            "backup": "server",
            "send": "send",
            "sender": "send",
            "primary": "send",
            "both": "both",
        }
        return aliases.get(val)

    def _prompt_config_setting(
        self,
        key: str,
        label: str,
        *,
        input_fn: Callable[[str], str],
        validator: Optional[Callable[[str], Optional[str]]] = None,
        updated: list[str],
        skipped: list[str],
    ) -> bool:
        """Prompt for a persistent config key; Enter skips. Returns False on fatal ConfigError."""
        try:
            current = self.service.get_config(key)
            source = self.service.config.get_source(key)
        except (ValueError, ConfigError) as exc:
            self.ui.print_error(str(exc))
            return False

        display_cur = f"{current}" if str(current) != "" else "not set"
        while True:
            raw = input_fn(f"{label} [{display_cur} ({source})] (Enter to skip): ").strip()
            if not raw:
                skipped.append(key)
                return True
            if validator is not None:
                err_msg = validator(raw)
                if err_msg:
                    self.ui.print_warning(err_msg)
                    continue
            try:
                saved = self.service.set_config(key, raw)
            except ValueError as exc:
                self.ui.print_warning(str(exc))
                continue
            except ConfigError as exc:
                self.ui.print_error(str(exc))
                return False
            self.ui.print_success(f"Saved {key} = {saved}")
            updated.append(key)
            return True

    def _resolve_setup_vault_password(
        self,
        backend: str,
        secret_input_fn: Callable[[str], str],
        cached_pw: list[Optional[str]],
    ) -> Optional[str]:
        mode = backend.strip().lower()
        need_vault = mode == "vault"
        if mode == "auto":
            kr_ok, _reason = self.service.credentials.keyring_backend.is_available()
            need_vault = not kr_ok
        if not need_vault:
            return None
        if cached_pw[0] is not None:
            return cached_pw[0]
        helper = CredentialsCLI(
            ui=self.ui,
            service=self.service,
            getpass_fn=secret_input_fn,
        )
        pw = helper._resolve_password_for_vault_write()
        cached_pw[0] = pw
        return pw

    def setup_command(
        self,
        *,
        role: Optional[str] = None,
        backend: str = "auto",
        input_fn: Callable[[str], str] = input,
        secret_input_fn: Callable[[str], str] = getpass,
    ) -> int:
        """Interactive wizard configuring failover settings and secrets (Enter skips any item)."""
        self.ui.print_section("Failover Setup")
        self.ui.print_info(
            "Configure persistent failover settings and secrets. "
            "Press Enter on any prompt to skip or keep its current/default value."
        )

        updated: list[str] = []
        skipped: list[str] = []
        cached_vault_pw: list[Optional[str]] = [None]
        generated_token: Optional[str] = None

        try:
            if role is not None:
                resolved_role = self._normalize_role(role)
                if resolved_role is None:
                    self.ui.print_error(
                        f"Invalid role '{role}'. Expected one of: server, send, both."
                    )
                    return 2
            else:
                while True:
                    raw_role = input_fn(
                        "Machine role [server/send/both] (Enter = server): "
                    )
                    resolved_role = self._normalize_role(raw_role)
                    if resolved_role is not None:
                        break
                    self.ui.print_warning("Please enter 'server', 'send', or 'both'.")

            # 1. Shared HMAC token
            tok_source = self.service.credentials.resolve_source("failover_token")
            tok_state = f"configured ({tok_source})" if tok_source != "none" else "not set"
            while True:
                raw_tok = secret_input_fn(
                    f"Failover token [{tok_state}] (Enter to skip, 'gen' to generate): "
                ).strip()
                if not raw_tok:
                    skipped.append("failover_token")
                    break
                if raw_tok.lower() in ("gen", "generate"):
                    candidate = secrets.token_hex(32)
                    is_generated = True
                else:
                    try:
                        candidate = validate_secret_value(raw_tok)
                    except CredentialError as exc:
                        self.ui.print_warning(str(exc))
                        continue
                    is_generated = False
                try:
                    pw = self._resolve_setup_vault_password(
                        backend, secret_input_fn, cached_vault_pw
                    )
                    used = self.service.set_credential(
                        "failover_token",
                        candidate,
                        backend=backend,
                        password=pw,
                    )
                except CredentialError as exc:
                    self.ui.print_error(str(exc))
                    return 1
                if is_generated:
                    generated_token = candidate
                self.ui.print_success(f"Saved failover_token in {used}.")
                updated.append("failover_token")
                break

            # 2. Server (backup machine) settings
            if resolved_role in ("server", "both"):
                self.ui.print_section("Server Settings (Backup Machine)")
                for key, label in (
                    ("failover.bind_host", "Bind IP (e.g. Tailscale IP)"),
                    ("failover.port", "TCP port (1-65535)"),
                    ("failover.launch_mode", "Launch mode (steam_uri/direct)"),
                    ("failover.timeout_seconds", "Outage timeout in seconds (5-120)"),
                    ("failover.steam_id", "Expected Steam ID (32-bit or 64-bit, optional)"),
                ):
                    if not self._prompt_config_setting(
                        key, label, input_fn=input_fn, updated=updated, skipped=skipped
                    ):
                        return 1

                wh_source = self.service.credentials.resolve_source("discord_webhook")
                wh_state = f"configured ({wh_source})" if wh_source != "none" else "not set"
                while True:
                    raw_wh = secret_input_fn(
                        f"Discord webhook URL [{wh_state}] (optional, Enter to skip): "
                    ).strip()
                    if not raw_wh:
                        skipped.append("discord_webhook")
                        break
                    if not raw_wh.lower().startswith(("https://", "http://")):
                        self.ui.print_warning(
                            "Discord webhook URL must start with https:// or http://."
                        )
                        continue
                    try:
                        cleaned_wh = validate_secret_value(raw_wh)
                        pw = self._resolve_setup_vault_password(
                            backend, secret_input_fn, cached_vault_pw
                        )
                        used = self.service.set_credential(
                            "discord_webhook",
                            cleaned_wh,
                            backend=backend,
                            password=pw,
                        )
                    except CredentialError as exc:
                        self.ui.print_error(str(exc))
                        return 1
                    self.ui.print_success(f"Saved discord_webhook in {used}.")
                    updated.append("discord_webhook")
                    break

            # 3. Sender (primary machine) settings
            if resolved_role in ("send", "both"):
                self.ui.print_section("Sender Settings (Primary Machine)")

                def _validate_target_url(raw: str) -> Optional[str]:
                    if not raw.lower().startswith(("http://", "https://")):
                        return "Target URL must start with http:// or https:// (e.g. http://100.x.y.z:8765)."
                    return None

                if not self._prompt_config_setting(
                    "failover.target_url",
                    "Backup target URL (e.g. http://100.x.y.z:8765)",
                    input_fn=input_fn,
                    validator=_validate_target_url,
                    updated=updated,
                    skipped=skipped,
                ):
                    return 1
                if not self._prompt_config_setting(
                    "failover.ready_mode",
                    "Ready mode (match/dota/always)",
                    input_fn=input_fn,
                    updated=updated,
                    skipped=skipped,
                ):
                    return 1
                if not self._prompt_config_setting(
                    "failover.interval_seconds",
                    "Heartbeat interval in seconds (0.5-60)",
                    input_fn=input_fn,
                    updated=updated,
                    skipped=skipped,
                ):
                    return 1

                if self.service.get_config("failover.ready_mode") == "match":
                    self.ui.print_info(
                        "Note: ready_mode 'match' requires '-condebug' in Dota 2's Steam Launch Options."
                    )

        except (KeyboardInterrupt, EOFError):
            self.ui.print_warning("\nFailover setup cancelled.")
            return 130

        self.ui.print_section("Setup Summary")
        self.ui.print_info(f"Updated: {', '.join(updated) if updated else 'none'}")
        self.ui.print_info(f"Skipped: {', '.join(skipped) if skipped else 'none'}")
        if generated_token is not None:
            self.ui.print_warning(
                "Copy this generated failover_token to the other machine (shown once):"
            )
            self.ui.print_info(generated_token)
        if resolved_role in ("server", "both"):
            self.ui.print_info("Next (backup):  dotacore failover server --dry-run")
        if resolved_role in ("send", "both"):
            self.ui.print_info("Next (primary): dotacore failover send")
        return 0
