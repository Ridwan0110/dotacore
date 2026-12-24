"""CLI handlers for the `dotacore failover` subcommand group."""

from __future__ import annotations

import json
from pathlib import Path
import signal
import socket
import sys
import threading
from typing import Optional

from backend.config import (
    FAILOVER_MAX_INTERVAL_SECONDS,
    FAILOVER_MAX_TIMEOUT_SECONDS,
    FAILOVER_MIN_INTERVAL_SECONDS,
    FAILOVER_MIN_TIMEOUT_SECONDS,
)
from backend.credentials import CredentialManager
from backend.exceptions import (
    CredentialError,
    FailoverAuthError,
    FailoverTransportError,
)
from backend.failover import (
    FailoverTriggerEvent,
    build_trigger_discord_fields,
)
from backend.game_finder import DotaGameFinder, LaunchDotaResult
from backend.service import DotaCoreService
from backend.settings import AppConfigManager, ConfigError
from backend.watch_tasks import FailoverHeartbeatTask, FailoverStandbyTask
from .ui import TerminalUI


class FailoverCLI:
    """Executes `failover standby|send|status|stand-down|reset` CLI commands."""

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
                "  python dotacore.py credentials set failover_token\n"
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
                "  python dotacore.py config set failover.target_url http://<tailscale-ip>:8765"
            )
            return None
        return cfg_val

    def _build_launch_action(
        self,
        launch_mode: str,
        launch_extra_args: Optional[list[str]],
    ):
        def _launch() -> LaunchDotaResult:
            if launch_mode == "steam_uri":
                return self.service.launch_dota_via_steam(extra_args=launch_extra_args)
            return self.service.launch_dota(extra_args=launch_extra_args)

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

    def standby_command(
        self,
        *,
        bind_host: Optional[str] = None,
        port: Optional[int] = None,
        timeout_seconds: Optional[float] = None,
        launch_mode: Optional[str] = None,
        discord_webhook: Optional[str] = None,
        dota_launch_options: Optional[str] = None,
        dry_run: bool = False,
        stop_event: Optional[threading.Event] = None,
    ) -> int:
        """Run the backup standby HTTP server and dead-man timer."""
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
            launch_fn=self._build_launch_action(resolved_launch_mode, launch_extra_args),
            notify_fn=self._build_discord_notifier(webhook_url),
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

        self.ui.print_section("Failover Standby")
        self.ui.print_info(f"Listening on: http://{bind_label}")
        self.ui.print_info(f"Timeout: {resolved_timeout:g}s | Launch mode: {resolved_launch_mode}")
        self.ui.print_info(
            f"Discord alerts: {'configured' if webhook_url else 'not configured'}"
        )
        if dry_run:
            self.ui.print_warning("DRY RUN enabled — Dota 2 will NOT actually be launched.")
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

        self.ui.print_info("Failover standby stopped.")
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
        """Monitor local Dota 2 state and send heartbeats to the backup standby server."""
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

        self.ui.print_section("Failover Standby Status")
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
