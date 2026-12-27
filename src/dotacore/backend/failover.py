"""Outage failover protocol, HMAC auth, state machine, and swappable HTTP server."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import secrets
import threading
import time
from typing import Any, Callable, Deque, Mapping, Optional, Set, Tuple
from urllib.parse import urlsplit

import requests

from .config import (
    DEFAULT_USER_AGENT,
    FAILOVER_DEFAULT_HOST,
    FAILOVER_DEFAULT_LAUNCH_MODE,
    FAILOVER_DEFAULT_PORT,
    FAILOVER_DEFAULT_READY_MODE,
    FAILOVER_MAX_BODY_BYTES,
    FAILOVER_MAX_CLOCK_SKEW_SECONDS,
    FAILOVER_NONCE_CACHE_SIZE,
    FAILOVER_PROGRESS_NOTIFY_DELAY_SECONDS,
    FAILOVER_REQUEST_TIMEOUT_SECONDS,
    FAILOVER_SERVER_SOCKET_TIMEOUT_SECONDS,
    FAILOVER_TIMEOUT_SECONDS,
)
from .exceptions import FailoverAuthError, FailoverTransportError
from .game_finder import LaunchDotaResult

AUTH_HEADER_TIMESTAMP = "X-DotaCore-Timestamp"
AUTH_HEADER_NONCE = "X-DotaCore-Nonce"
AUTH_HEADER_SIGNATURE = "X-DotaCore-Signature"
SIGNATURE_PREFIX = "sha256="


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format (seconds precision, Z suffix)."""
    return (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


class FailoverState(str, Enum):
    """Lifecycle states of the failover standby state machine."""

    IDLE = "idle"
    READY = "ready"
    TRIGGERED = "triggered"


@dataclass(frozen=True)
class FailoverHeartbeat:
    """Payload sent periodically by the primary gaming PC."""

    sender_id: str
    ready: bool
    ready_mode: str = FAILOVER_DEFAULT_READY_MODE
    dota_running: bool = False
    in_match: bool = False
    lobby_id: Optional[str] = None
    sent_at: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "sender_id": self.sender_id,
            "ready": self.ready,
            "ready_mode": self.ready_mode,
            "dota_running": self.dota_running,
            "in_match": self.in_match,
            "lobby_id": self.lobby_id,
            "sent_at": self.sent_at or utc_now_iso(),
        }


@dataclass(frozen=True)
class FailoverHTTPResponse:
    """Framework-agnostic HTTP response returned by FailoverRequestDispatcher."""

    status_code: int
    payload: dict[str, Any]


@dataclass(frozen=True)
class FailoverTriggerEvent:
    """Metadata describing a failover trigger transition."""

    sender_id: Optional[str]
    ready_mode: str
    launch_mode: str
    lobby_id: Optional[str]
    timeout_seconds: float
    dry_run: bool
    launched: bool
    skipped_already_running: bool
    launch_message: str
    triggered_at: str
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class FailoverNotifyResult:
    """Outcome of sending a notification (e.g. Discord webhook)."""

    ok: bool
    message: str


@dataclass(frozen=True)
class FailoverStatus:
    """Sanitized status snapshot exposed by GET /api/v1/status (never contains secrets)."""

    state: FailoverState
    ready_mode: str
    launch_mode: str
    bind: str
    timeout_seconds: float
    dry_run: bool
    last_sender_id: Optional[str]
    last_heartbeat_at: Optional[str]
    last_heartbeat_age_seconds: Optional[float]
    seconds_until_trigger: Optional[float]
    last_dota_running: Optional[bool]
    last_in_match: Optional[bool]
    last_lobby_id: Optional[str]
    last_stand_down_reason: Optional[str]
    trigger_count: int
    last_triggered_at: Optional[str]
    last_launch_message: Optional[str]
    discord_webhook_configured: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": True,
            "state": self.state.value,
            "ready_mode": self.ready_mode,
            "launch_mode": self.launch_mode,
            "bind": self.bind,
            "timeout_seconds": self.timeout_seconds,
            "dry_run": self.dry_run,
            "last_sender_id": self.last_sender_id,
            "last_heartbeat_at": self.last_heartbeat_at,
            "last_heartbeat_age_seconds": self.last_heartbeat_age_seconds,
            "seconds_until_trigger": self.seconds_until_trigger,
            "last_dota_running": self.last_dota_running,
            "last_in_match": self.last_in_match,
            "last_lobby_id": self.last_lobby_id,
            "last_stand_down_reason": self.last_stand_down_reason,
            "trigger_count": self.trigger_count,
            "last_triggered_at": self.last_triggered_at,
            "last_launch_message": self.last_launch_message,
            "discord_webhook_configured": self.discord_webhook_configured,
            "server_time": utc_now_iso(),
        }


class NonceReplayCache:
    """Thread-safe bounded cache of recently accepted HMAC nonces."""

    def __init__(self, max_size: int = FAILOVER_NONCE_CACHE_SIZE):
        self._max_size = max(16, int(max_size))
        self._order: Deque[str] = deque()
        self._seen: Set[str] = set()
        self._lock = threading.Lock()

    def check_and_add(self, nonce: str) -> bool:
        """Return True if nonce is fresh and record it; False if already seen."""
        with self._lock:
            if nonce in self._seen:
                return False
            if len(self._order) >= self._max_size:
                oldest = self._order.popleft()
                self._seen.discard(oldest)
            self._order.append(nonce)
            self._seen.add(nonce)
            return True


def compute_signature(token: str, timestamp: str, nonce: str, body: bytes) -> str:
    """Compute sha256=<hex> HMAC-SHA256 over '<timestamp>.<nonce>.<body>'."""
    if not token:
        raise FailoverAuthError("Failover token must not be empty.")
    mac = hmac.new(token.encode("utf-8"), digestmod=hashlib.sha256)
    mac.update(f"{timestamp}.{nonce}.".encode("utf-8"))
    mac.update(body)
    return f"{SIGNATURE_PREFIX}{mac.hexdigest()}"


def sign_headers(
    token: str,
    body: bytes,
    *,
    timestamp: Optional[float] = None,
    nonce: Optional[str] = None,
) -> dict[str, str]:
    """Generate HMAC authentication headers for an outgoing failover request."""
    ts_str = f"{time.time() if timestamp is None else timestamp:.3f}"
    nonce_str = nonce if nonce is not None else secrets.token_hex(16)
    sig = compute_signature(token, ts_str, nonce_str, body)
    return {
        AUTH_HEADER_TIMESTAMP: ts_str,
        AUTH_HEADER_NONCE: nonce_str,
        AUTH_HEADER_SIGNATURE: sig,
    }


def _get_header_ci(headers: Mapping[str, str], target: str) -> Optional[str]:
    target_lower = target.lower()
    for key, val in headers.items():
        if key.lower() == target_lower:
            return val
    return None


def verify_request_auth(
    token: str,
    headers: Mapping[str, str],
    body: bytes,
    *,
    now: Optional[float] = None,
    max_skew_seconds: float = FAILOVER_MAX_CLOCK_SKEW_SECONDS,
    nonce_cache: Optional[NonceReplayCache] = None,
) -> Tuple[bool, str, str]:
    """
    Validate HMAC-SHA256 headers, timestamp skew, and nonce freshness.

    Returns (ok, error_code, error_message).
    """
    ts_raw = _get_header_ci(headers, AUTH_HEADER_TIMESTAMP)
    nonce = _get_header_ci(headers, AUTH_HEADER_NONCE)
    sig_raw = _get_header_ci(headers, AUTH_HEADER_SIGNATURE)

    if not ts_raw or not nonce or not sig_raw:
        return (
            False,
            "missing_auth_headers",
            "Missing required X-DotaCore-* authentication headers.",
        )

    nonce_clean = nonce.strip()
    if len(nonce_clean) < 8 or len(nonce_clean) > 128:
        return False, "invalid_signature", "Invalid authentication nonce."

    try:
        ts_val = float(ts_raw.strip())
    except ValueError:
        return False, "invalid_timestamp", "X-DotaCore-Timestamp must be numeric epoch seconds."

    current_time = time.time() if now is None else now
    if abs(current_time - ts_val) > max_skew_seconds:
        return (
            False,
            "timestamp_out_of_window",
            f"Request timestamp outside allowed ±{max_skew_seconds:g}s window.",
        )

    expected_sig = compute_signature(token, ts_raw.strip(), nonce_clean, body)
    if not hmac.compare_digest(expected_sig, sig_raw.strip()):
        return False, "invalid_signature", "HMAC signature verification failed."

    if nonce_cache is not None and not nonce_cache.check_and_add(nonce_clean):
        return False, "replayed_nonce", "Request nonce has already been used."

    return True, "", ""


def send_discord_webhook(
    webhook_url: str,
    *,
    title: str,
    description: str,
    color: int = 0xE74C3C,
    fields: Optional[list[dict[str, Any]]] = None,
    timeout: float = FAILOVER_REQUEST_TIMEOUT_SECONDS,
    session: Optional[requests.Session] = None,
) -> FailoverNotifyResult:
    """Send a best-effort Discord webhook embed notification."""
    cleaned_url = (webhook_url or "").strip()
    if not cleaned_url:
        return FailoverNotifyResult(ok=False, message="Discord webhook URL is empty.")
    if not cleaned_url.lower().startswith(("https://", "http://")):
        return FailoverNotifyResult(ok=False, message="Discord webhook URL must start with http:// or https://.")

    embed: dict[str, Any] = {
        "title": title,
        "description": description,
        "color": color,
        "timestamp": utc_now_iso(),
        "footer": {"text": "DotaCore Failover"},
    }
    if fields:
        embed["fields"] = fields

    payload = {"embeds": [embed]}
    requester = session if session is not None else requests
    try:
        resp = requester.post(
            cleaned_url,
            json=payload,
            headers={"User-Agent": DEFAULT_USER_AGENT},
            timeout=timeout,
        )
    except requests.RequestException as exc:
        return FailoverNotifyResult(ok=False, message=f"Discord webhook request failed: {exc}")

    if 200 <= resp.status_code < 300:
        return FailoverNotifyResult(ok=True, message="Discord notification sent.")
    return FailoverNotifyResult(
        ok=False,
        message=f"Discord webhook returned HTTP {resp.status_code}.",
    )


def build_trigger_discord_fields(event: FailoverTriggerEvent) -> list[dict[str, Any]]:
    """Build structured Discord embed fields for a failover trigger event."""
    fields: list[dict[str, Any]] = [
        {"name": "Sender", "value": event.sender_id or "unknown", "inline": True},
        {"name": "Ready Mode", "value": event.ready_mode, "inline": True},
        {"name": "Launch Mode", "value": event.launch_mode, "inline": True},
        {"name": "Timeout", "value": f"{event.timeout_seconds:g}s", "inline": True},
    ]
    if event.lobby_id:
        fields.append({"name": "Lobby ID", "value": str(event.lobby_id), "inline": True})
    if event.dry_run:
        fields.append({"name": "Mode", "value": "DRY RUN (no launch)", "inline": True})
    if event.launch_message:
        fields.append({"name": "Outcome", "value": event.launch_message[:1024], "inline": False})
    if event.warnings:
        joined = "\n".join(f"- {w}" for w in event.warnings)
        fields.append({"name": "Warnings", "value": joined[:1024], "inline": False})
    return fields


class FailoverStandbyStateMachine:
    """
    Thread-safe dead-man switch state machine for the backup machine.

    Transitions:
      - IDLE -> READY on heartbeat with ready=True
      - READY -> READY on heartbeat with ready=True (refreshes deadline)
      - READY -> IDLE on heartbeat with ready=False or stand_down()
      - READY -> TRIGGERED when monotonic deadline passes without heartbeat
      - TRIGGERED stays latched until explicit reset() (never kills live backup Dota 2)
    """

    def __init__(
        self,
        *,
        timeout_seconds: float = FAILOVER_TIMEOUT_SECONDS,
        launch_mode: str = FAILOVER_DEFAULT_LAUNCH_MODE,
        bind_label: str = f"{FAILOVER_DEFAULT_HOST}:{FAILOVER_DEFAULT_PORT}",
        dry_run: bool = False,
        is_running_fn: Optional[Callable[[], bool]] = None,
        launch_fn: Optional[Callable[[], LaunchDotaResult]] = None,
        notify_fn: Optional[Callable[[FailoverTriggerEvent], None]] = None,
        progress_notify_fn: Optional[Callable[[FailoverTriggerEvent], None]] = None,
        progress_notify_delay_seconds: float = FAILOVER_PROGRESS_NOTIFY_DELAY_SECONDS,
        discord_webhook_configured: bool = False,
        on_info: Optional[Callable[[str], None]] = None,
        on_warning: Optional[Callable[[str], None]] = None,
        on_triggered: Optional[Callable[[FailoverTriggerEvent], None]] = None,
        on_recovered: Optional[Callable[[str], None]] = None,
        clock: Callable[[], float] = time.monotonic,
    ):
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive.")
        self.timeout_seconds = float(timeout_seconds)
        self.launch_mode = launch_mode
        self.bind_label = bind_label
        self.dry_run = bool(dry_run)
        self.discord_webhook_configured = bool(discord_webhook_configured)

        self._is_running_fn = is_running_fn or (lambda: False)
        self._launch_fn = launch_fn or (
            lambda: LaunchDotaResult(ok=False, message="No launch handler configured.")
        )
        self._notify_fn = notify_fn
        self._progress_notify_fn = progress_notify_fn
        self.progress_notify_delay_seconds = float(progress_notify_delay_seconds)
        self._on_info = on_info
        self._on_warning = on_warning
        self._on_triggered = on_triggered
        self._on_recovered = on_recovered
        self._clock = clock

        self._lock = threading.Lock()
        self._state = FailoverState.IDLE
        self._deadline: Optional[float] = None
        self._last_heartbeat_mono: Optional[float] = None
        self._last_heartbeat_at: Optional[str] = None
        self._last_sender_id: Optional[str] = None
        self._last_ready_mode: str = FAILOVER_DEFAULT_READY_MODE
        self._last_dota_running: Optional[bool] = None
        self._last_in_match: Optional[bool] = None
        self._last_lobby_id: Optional[str] = None
        self._last_stand_down_reason: Optional[str] = None
        self._trigger_count: int = 0
        self._last_triggered_at: Optional[str] = None
        self._last_launch_message: Optional[str] = None
        self._recovery_notified: bool = False

    def _emit_info(self, msg: str) -> None:
        if self._on_info is not None:
            self._on_info(msg)

    def _emit_warning(self, msg: str) -> None:
        if self._on_warning is not None:
            self._on_warning(msg)

    def _remaining_locked(self, now: float) -> Optional[float]:
        if self._state is not FailoverState.READY or self._deadline is None:
            return None
        return max(0.0, round(self._deadline - now, 2))

    def handle_heartbeat(self, heartbeat: FailoverHeartbeat) -> dict[str, Any]:
        """Process an incoming authenticated heartbeat and return response fields."""
        now = self._clock()
        iso_now = utc_now_iso()
        info_msg: Optional[str] = None
        recovery_sender: Optional[str] = None

        with self._lock:
            self._last_heartbeat_mono = now
            self._last_heartbeat_at = iso_now
            self._last_sender_id = heartbeat.sender_id
            self._last_ready_mode = heartbeat.ready_mode
            self._last_dota_running = bool(heartbeat.dota_running)
            self._last_in_match = bool(heartbeat.in_match)
            self._last_lobby_id = heartbeat.lobby_id

            if self._state is FailoverState.IDLE:
                if heartbeat.ready:
                    self._state = FailoverState.READY
                    self._deadline = now + self.timeout_seconds
                    self._recovery_notified = False
                    lobby_part = f" (lobby {heartbeat.lobby_id})" if heartbeat.lobby_id else ""
                    info_msg = (
                        f"Failover READY from '{heartbeat.sender_id}' "
                        f"[mode={heartbeat.ready_mode}]{lobby_part}; "
                        f"timeout={self.timeout_seconds:g}s."
                    )
            elif self._state is FailoverState.READY:
                if heartbeat.ready:
                    self._deadline = now + self.timeout_seconds
                else:
                    self._state = FailoverState.IDLE
                    self._deadline = None
                    info_msg = (
                        f"Failover returned to IDLE (sender '{heartbeat.sender_id}' reported ready=false)."
                    )
            elif self._state is FailoverState.TRIGGERED:
                if not self._recovery_notified:
                    self._recovery_notified = True
                    recovery_sender = heartbeat.sender_id
                    info_msg = (
                        f"Primary sender '{heartbeat.sender_id}' resumed heartbeats; "
                        "backup remains TRIGGERED (latched) until explicit reset."
                    )

            state = self._state
            remaining = self._remaining_locked(now)

        if info_msg:
            self._emit_info(info_msg)
        if recovery_sender and self._on_recovered is not None:
            self._on_recovered(recovery_sender)

        return {
            "ok": True,
            "state": state.value,
            "timeout_seconds": self.timeout_seconds,
            "seconds_until_trigger": remaining,
            "server_time": iso_now,
        }

    def handle_stand_down(
        self,
        *,
        sender_id: str = "unknown",
        reason: str = "user_exit",
    ) -> dict[str, Any]:
        """Cancel a READY countdown on graceful exit, Dota close, or match end."""
        iso_now = utc_now_iso()
        changed = False
        info_msg: Optional[str] = None

        with self._lock:
            self._last_sender_id = sender_id
            self._last_stand_down_reason = reason
            if self._state is FailoverState.READY:
                self._state = FailoverState.IDLE
                self._deadline = None
                changed = True
                info_msg = f"Failover stood down to IDLE by '{sender_id}' (reason={reason})."
            state = self._state

        if info_msg:
            self._emit_info(info_msg)

        return {
            "ok": True,
            "state": state.value,
            "changed": changed,
            "reason": reason,
            "server_time": iso_now,
        }

    def reset(self, *, sender_id: str = "manual", reason: str = "manual_reset") -> dict[str, Any]:
        """Clear a TRIGGERED latch (or READY state) back to IDLE."""
        iso_now = utc_now_iso()
        with self._lock:
            previous = self._state
            self._state = FailoverState.IDLE
            self._deadline = None
            self._recovery_notified = False
            self._last_stand_down_reason = reason
            self._last_sender_id = sender_id
        if previous is not FailoverState.IDLE:
            self._emit_info(
                f"Failover reset from {previous.value.upper()} to IDLE by '{sender_id}' ({reason})."
            )
        return {
            "ok": True,
            "state": FailoverState.IDLE.value,
            "previous_state": previous.value,
            "server_time": iso_now,
        }

    def evaluate(self) -> Optional[FailoverTriggerEvent]:
        """
        Check whether the READY deadline has expired and trigger failover launch once.

        Returns a FailoverTriggerEvent when a trigger transition occurs, else None.
        """
        now = self._clock()
        with self._lock:
            if self._state is not FailoverState.READY or self._deadline is None:
                return None
            if now < self._deadline:
                return None

            # Latch immediately before invoking external launch/notification calls.
            self._state = FailoverState.TRIGGERED
            self._deadline = None
            self._recovery_notified = False
            self._trigger_count += 1
            triggered_at = utc_now_iso()
            self._last_triggered_at = triggered_at
            sender_id = self._last_sender_id
            ready_mode = self._last_ready_mode
            lobby_id = self._last_lobby_id

        already_running = False
        try:
            already_running = bool(self._is_running_fn())
        except Exception as exc:
            self._emit_warning(f"Failed checking if Dota 2 is already running: {exc}")

        launched = False
        warnings: tuple[str, ...] = ()
        if already_running:
            launch_message = "Dota 2 is already running on backup machine; skipped duplicate launch."
            self._emit_info(launch_message)
        elif self.dry_run:
            launch_message = (
                f"[DRY RUN] Would launch Dota 2 via '{self.launch_mode}' "
                f"(missed heartbeat for {self.timeout_seconds:g}s)."
            )
            self._emit_warning(launch_message)
        else:
            done_flag = threading.Event()
            progress_timer: Optional[threading.Timer] = None
            if self._progress_notify_fn is not None and self.progress_notify_delay_seconds > 0:
                progress_event = FailoverTriggerEvent(
                    sender_id=sender_id,
                    ready_mode=ready_mode,
                    launch_mode=self.launch_mode,
                    lobby_id=lobby_id,
                    timeout_seconds=self.timeout_seconds,
                    dry_run=self.dry_run,
                    launched=False,
                    skipped_already_running=False,
                    launch_message="Power outage detected; launching Dota 2 is still in progress...",
                    triggered_at=triggered_at,
                )

                def _emit_progress() -> None:
                    if done_flag.is_set():
                        return
                    try:
                        self._progress_notify_fn(progress_event)
                    except Exception as exc:
                        self._emit_warning(f"Progress notification callback failed: {exc}")

                progress_timer = threading.Timer(self.progress_notify_delay_seconds, _emit_progress)
                progress_timer.daemon = True
                progress_timer.start()

            try:
                res = self._launch_fn()
            finally:
                done_flag.set()
                if progress_timer is not None:
                    progress_timer.cancel()

            launched = res.ok
            launch_message = res.message
            warnings = tuple(getattr(res, "warnings", ()) or ())
            if res.ok:
                self._emit_info(launch_message)
            else:
                self._emit_warning(f"Failover launch failed: {launch_message}")

        with self._lock:
            self._last_launch_message = launch_message

        event = FailoverTriggerEvent(
            sender_id=sender_id,
            ready_mode=ready_mode,
            launch_mode=self.launch_mode,
            lobby_id=lobby_id,
            timeout_seconds=self.timeout_seconds,
            dry_run=self.dry_run,
            launched=launched,
            skipped_already_running=already_running,
            launch_message=launch_message,
            triggered_at=triggered_at,
            warnings=warnings,
        )

        if self._on_triggered is not None:
            self._on_triggered(event)
        if self._notify_fn is not None:
            try:
                self._notify_fn(event)
            except Exception as exc:
                self._emit_warning(f"Notification callback failed: {exc}")

        return event

    def status(self) -> FailoverStatus:
        """Return a sanitized point-in-time status snapshot."""
        now = self._clock()
        with self._lock:
            hb_age = (
                round(max(0.0, now - self._last_heartbeat_mono), 2)
                if self._last_heartbeat_mono is not None
                else None
            )
            return FailoverStatus(
                state=self._state,
                ready_mode=self._last_ready_mode,
                launch_mode=self.launch_mode,
                bind=self.bind_label,
                timeout_seconds=self.timeout_seconds,
                dry_run=self.dry_run,
                last_sender_id=self._last_sender_id,
                last_heartbeat_at=self._last_heartbeat_at,
                last_heartbeat_age_seconds=hb_age,
                seconds_until_trigger=self._remaining_locked(now),
                last_dota_running=self._last_dota_running,
                last_in_match=self._last_in_match,
                last_lobby_id=self._last_lobby_id,
                last_stand_down_reason=self._last_stand_down_reason,
                trigger_count=self._trigger_count,
                last_triggered_at=self._last_triggered_at,
                last_launch_message=self._last_launch_message,
                discord_webhook_configured=self.discord_webhook_configured,
            )


class FailoverRequestDispatcher:
    """
    Framework-agnostic HTTP request router for the failover API.

    Any web server adapter (stdlib ThreadingHTTPServer, Waitress/Flask,
    FastAPI/Uvicorn) only needs to pass (method, path, headers, raw_body) into
    `handle_request()` and serialize the returned FailoverHTTPResponse.
    """

    def __init__(
        self,
        *,
        token: str,
        state_machine: FailoverStandbyStateMachine,
        max_body_bytes: int = FAILOVER_MAX_BODY_BYTES,
        max_clock_skew_seconds: float = FAILOVER_MAX_CLOCK_SKEW_SECONDS,
        nonce_cache: Optional[NonceReplayCache] = None,
        wall_clock: Callable[[], float] = time.time,
    ):
        if not token:
            raise FailoverAuthError("Failover token must not be empty.")
        self._token = token
        self.state_machine = state_machine
        self.max_body_bytes = int(max_body_bytes)
        self.max_clock_skew_seconds = float(max_clock_skew_seconds)
        self._nonce_cache = nonce_cache or NonceReplayCache()
        self._wall_clock = wall_clock

    @staticmethod
    def _error(status_code: int, code: str, message: str) -> FailoverHTTPResponse:
        return FailoverHTTPResponse(
            status_code=status_code,
            payload={"ok": False, "error": code, "message": message},
        )

    def _parse_json_object(self, raw_body: bytes) -> Tuple[Optional[dict[str, Any]], Optional[FailoverHTTPResponse]]:
        if not raw_body:
            return {}, None
        try:
            decoded = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            return None, self._error(400, "invalid_json", f"Invalid JSON payload: {exc}")
        if not isinstance(decoded, dict):
            return None, self._error(400, "invalid_json", "JSON payload must be an object.")
        return decoded, None

    def handle_request(
        self,
        method: str,
        path: str,
        headers: Mapping[str, str],
        raw_body: bytes = b"",
    ) -> FailoverHTTPResponse:
        """Route, authenticate, and process one HTTP request."""
        norm_method = method.upper().strip()
        clean_path = urlsplit(path).path.rstrip("/") or "/"

        if clean_path == "/healthz":
            if norm_method != "GET":
                return self._error(405, "method_not_allowed", f"Method {norm_method} not allowed on /healthz.")
            return FailoverHTTPResponse(200, {"ok": True})

        routes = {
            "/api/v1/heartbeat": ("POST",),
            "/api/v1/stand-down": ("POST",),
            "/api/v1/reset": ("POST",),
            "/api/v1/status": ("GET",),
        }
        allowed = routes.get(clean_path)
        if allowed is None:
            return self._error(404, "not_found", f"Unknown endpoint: {clean_path}")
        if norm_method not in allowed:
            return self._error(
                405,
                "method_not_allowed",
                f"Method {norm_method} not allowed on {clean_path}.",
            )

        if len(raw_body) > self.max_body_bytes:
            return self._error(
                413,
                "payload_too_large",
                f"Request body exceeds {self.max_body_bytes} bytes.",
            )

        auth_ok, err_code, err_msg = verify_request_auth(
            self._token,
            headers,
            raw_body,
            now=self._wall_clock(),
            max_skew_seconds=self.max_clock_skew_seconds,
            nonce_cache=self._nonce_cache,
        )
        if not auth_ok:
            return self._error(401, err_code, err_msg)

        if clean_path == "/api/v1/status":
            return FailoverHTTPResponse(200, self.state_machine.status().to_dict())

        data, err = self._parse_json_object(raw_body)
        if err is not None or data is None:
            return err or self._error(400, "invalid_json", "Invalid JSON payload.")

        if clean_path == "/api/v1/heartbeat":
            if "ready" not in data or not isinstance(data.get("ready"), bool):
                return self._error(400, "invalid_json", "Field 'ready' (boolean) is required.")
            sender_id = str(data.get("sender_id") or "unknown").strip()[:64] or "unknown"
            ready_mode = str(data.get("ready_mode") or FAILOVER_DEFAULT_READY_MODE).strip().lower()
            lobby_raw = data.get("lobby_id")
            lobby_id = str(lobby_raw).strip()[:64] if lobby_raw is not None and str(lobby_raw).strip() else None
            heartbeat = FailoverHeartbeat(
                sender_id=sender_id,
                ready=bool(data["ready"]),
                ready_mode=ready_mode,
                dota_running=bool(data.get("dota_running", False)),
                in_match=bool(data.get("in_match", False)),
                lobby_id=lobby_id,
                sent_at=str(data.get("sent_at")) if data.get("sent_at") is not None else None,
            )
            return FailoverHTTPResponse(200, self.state_machine.handle_heartbeat(heartbeat))

        if clean_path == "/api/v1/stand-down":
            sender_id = str(data.get("sender_id") or "unknown").strip()[:64] or "unknown"
            reason = str(data.get("reason") or "user_exit").strip()[:64] or "user_exit"
            return FailoverHTTPResponse(
                200,
                self.state_machine.handle_stand_down(sender_id=sender_id, reason=reason),
            )

        # /api/v1/reset
        sender_id = str(data.get("sender_id") or "manual").strip()[:64] or "manual"
        reason = str(data.get("reason") or "manual_reset").strip()[:64] or "manual_reset"
        return FailoverHTTPResponse(
            200,
            self.state_machine.reset(sender_id=sender_id, reason=reason),
        )


class FailoverServerBackend(ABC):
    """Swappable web server interface wrapping FailoverRequestDispatcher."""

    def __init__(
        self,
        dispatcher: FailoverRequestDispatcher,
        *,
        host: str = FAILOVER_DEFAULT_HOST,
        port: int = FAILOVER_DEFAULT_PORT,
    ):
        self.dispatcher = dispatcher
        self.host = host
        self.port = int(port)

    @property
    @abstractmethod
    def bound_address(self) -> tuple[str, int]:
        """Return the active (host, port) tuple after binding."""

    @abstractmethod
    def start(self) -> None:
        """Start serving HTTP requests in the background."""

    @abstractmethod
    def stop(self) -> None:
        """Stop serving requests and release the listening socket."""


class _HardenedThreadingHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer tuned for clean restarts and quiet outage disconnects."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        request_handler_class: type[BaseHTTPRequestHandler],
        *,
        dispatcher: FailoverRequestDispatcher,
        socket_timeout: float,
    ):
        self.dispatcher = dispatcher
        self.socket_timeout = float(socket_timeout)
        super().__init__(server_address, request_handler_class)

    def handle_error(self, request: Any, client_address: Any) -> None:
        # Suppress noisy stack traces when a remote PC dies mid-request.
        import sys

        _exc_type, exc, _tb = sys.exc_info()
        if isinstance(exc, (ConnectionError, TimeoutError, OSError)):
            return
        super().handle_error(request, client_address)


class _FailoverHTTPRequestHandler(BaseHTTPRequestHandler):
    """Hardened HTTP/1.1 handler delegating all routing/auth to FailoverRequestDispatcher."""

    protocol_version = "HTTP/1.1"
    server: _HardenedThreadingHTTPServer

    def setup(self) -> None:
        self.request.settimeout(self.server.socket_timeout)
        super().setup()

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _send_response(self, response: FailoverHTTPResponse, *, force_close: bool = False) -> None:
        encoded = json.dumps(response.payload).encode("utf-8")
        if force_close or (self.headers.get("Connection") or "").lower() == "close":
            self.close_connection = True
        self.send_response(response.status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(encoded)

    def _read_body_safely(self) -> Tuple[Optional[bytes], Optional[FailoverHTTPResponse]]:
        transfer_enc = (self.headers.get("Transfer-Encoding") or "").strip().lower()
        if transfer_enc:
            return None, FailoverHTTPResponse(
                400,
                {
                    "ok": False,
                    "error": "unsupported_transfer_encoding",
                    "message": "Transfer-Encoding is not supported; send Content-Length.",
                },
            )

        cl_raw = self.headers.get("Content-Length")
        if cl_raw is None:
            return b"", None

        try:
            length = int(cl_raw.strip())
        except ValueError:
            return None, FailoverHTTPResponse(
                400,
                {
                    "ok": False,
                    "error": "invalid_content_length",
                    "message": "Content-Length header must be a non-negative integer.",
                },
            )
        if length < 0:
            return None, FailoverHTTPResponse(
                400,
                {
                    "ok": False,
                    "error": "invalid_content_length",
                    "message": "Content-Length header must be non-negative.",
                },
            )
        if length > self.server.dispatcher.max_body_bytes:
            return None, FailoverHTTPResponse(
                413,
                {
                    "ok": False,
                    "error": "payload_too_large",
                    "message": f"Request body exceeds {self.server.dispatcher.max_body_bytes} bytes.",
                },
            )
        if length == 0:
            return b"", None

        try:
            data = self.rfile.read(length)
        except OSError:
            self.close_connection = True
            return None, None
        return data, None

    def _dispatch(self, method: str) -> None:
        raw_body, read_err = self._read_body_safely()
        if read_err is not None:
            self._send_response(read_err, force_close=True)
            return
        if raw_body is None:
            return

        headers_map = {k: v for k, v in self.headers.items()}
        response = self.server.dispatcher.handle_request(
            method=method,
            path=self.path,
            headers=headers_map,
            raw_body=raw_body,
        )
        self._send_response(response, force_close=response.status_code >= 400)

    def do_GET(self) -> None:  # noqa: N802
        self._dispatch("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._dispatch("POST")

    def do_PUT(self) -> None:  # noqa: N802
        self._dispatch("PUT")

    def do_DELETE(self) -> None:  # noqa: N802
        self._dispatch("DELETE")


class StdlibFailoverHTTPServer(FailoverServerBackend):
    """Default zero-dependency server backend built on hardened ThreadingHTTPServer."""

    def __init__(
        self,
        dispatcher: FailoverRequestDispatcher,
        *,
        host: str = FAILOVER_DEFAULT_HOST,
        port: int = FAILOVER_DEFAULT_PORT,
        socket_timeout: float = FAILOVER_SERVER_SOCKET_TIMEOUT_SECONDS,
    ):
        super().__init__(dispatcher, host=host, port=port)
        self.socket_timeout = float(socket_timeout)
        self._httpd: Optional[_HardenedThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    @property
    def bound_address(self) -> tuple[str, int]:
        if self._httpd is not None:
            addr = self._httpd.server_address
            return (str(addr[0]), int(addr[1]))
        return (self.host, self.port)

    def start(self) -> None:
        if self._httpd is not None:
            return
        httpd = _HardenedThreadingHTTPServer(
            (self.host, self.port),
            _FailoverHTTPRequestHandler,
            dispatcher=self.dispatcher,
            socket_timeout=self.socket_timeout,
        )
        thread = threading.Thread(
            target=httpd.serve_forever,
            name="dotacore-failover-http",
            daemon=True,
        )
        self._httpd = httpd
        self._thread = thread
        thread.start()

    def stop(self) -> None:
        httpd = self._httpd
        thread = self._thread
        self._httpd = None
        self._thread = None
        if httpd is not None:
            httpd.shutdown()
            httpd.server_close()
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)


class FailoverClient:
    """HMAC-authenticated HTTP client for talking to a backup failover standby server."""

    def __init__(
        self,
        target_url: str,
        token: str,
        *,
        timeout: float = FAILOVER_REQUEST_TIMEOUT_SECONDS,
        session: Optional[requests.Session] = None,
    ):
        cleaned = (target_url or "").strip().rstrip("/")
        if not cleaned or not cleaned.lower().startswith(("http://", "https://")):
            raise ValueError(
                f"Invalid failover target URL '{target_url}'. Expected http://<host>:<port> or https://..."
            )
        if not token:
            raise FailoverAuthError("Failover token must not be empty.")
        self.target_url = cleaned
        self._token = token
        self.timeout = float(timeout)
        self._session = session if session is not None else requests.Session()
        self._owns_session = session is None

    def close(self) -> None:
        if self._owns_session:
            self._session.close()

    def __enter__(self) -> FailoverClient:
        return self

    def __exit__(self, _exc_type, _exc, _tb) -> None:
        self.close()

    def _request(
        self,
        method: str,
        path: str,
        payload: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        url = f"{self.target_url}{path}"
        body = json.dumps(payload).encode("utf-8") if payload is not None else b""
        headers = {
            "User-Agent": DEFAULT_USER_AGENT,
            **sign_headers(self._token, body),
        }
        if payload is not None:
            headers["Content-Type"] = "application/json"

        try:
            resp = self._session.request(
                method,
                url,
                data=body if payload is not None else None,
                headers=headers,
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise FailoverTransportError(f"Failed contacting failover server at {url}: {exc}") from exc

        try:
            data = resp.json() if resp.content else {}
        except ValueError:
            data = {"message": resp.text.strip()}

        if resp.status_code in (401, 403):
            msg = data.get("message") or f"Authentication failed (HTTP {resp.status_code})."
            raise FailoverAuthError(msg)
        if not (200 <= resp.status_code < 300):
            msg = data.get("message") or f"Failover server returned HTTP {resp.status_code}."
            raise FailoverTransportError(msg)
        return data if isinstance(data, dict) else {"ok": True, "data": data}

    def send_heartbeat(self, heartbeat: FailoverHeartbeat) -> dict[str, Any]:
        return self._request("POST", "/api/v1/heartbeat", heartbeat.to_dict())

    def send_stand_down(self, *, sender_id: str, reason: str = "user_exit") -> dict[str, Any]:
        return self._request(
            "POST",
            "/api/v1/stand-down",
            {
                "sender_id": sender_id,
                "reason": reason,
                "sent_at": utc_now_iso(),
            },
        )

    def send_reset(self, *, sender_id: str = "manual", reason: str = "manual_reset") -> dict[str, Any]:
        return self._request(
            "POST",
            "/api/v1/reset",
            {
                "sender_id": sender_id,
                "reason": reason,
            },
        )

    def get_status(self) -> dict[str, Any]:
        return self._request("GET", "/api/v1/status")
