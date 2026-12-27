"""CLI handlers for the `dotacore credentials` subcommand group."""

from __future__ import annotations

from getpass import getpass
import json
from pathlib import Path
import sys
from typing import Callable, Optional

from dotacore.backend.config import MASTER_PASSWORD_ENV_VAR
from dotacore.backend.credentials import (
    KNOWN_CREDENTIALS,
    CredentialManager,
    mask_secret,
)
from dotacore.backend.exceptions import (
    CredentialDecryptionError,
    CredentialError,
    CredentialStoreUnavailableError,
)
from dotacore.backend.service import DotaCoreService
from .styles import Style, paint
from .ui import TerminalUI

MAX_PASSWORD_ATTEMPTS = 3


class CredentialsCLI:
    """Executes `credentials set|status|delete` commands without exposing secrets."""

    def __init__(
        self,
        ui: TerminalUI,
        service: Optional[DotaCoreService] = None,
        *,
        vault_path: Optional[Path] = None,
        getpass_fn: Callable[[str], str] = getpass,
        isatty_fn: Optional[Callable[[], bool]] = None,
    ):
        self.ui = ui
        if service is not None:
            self.service = service
        else:
            creds = CredentialManager(vault_path=vault_path)
            self.service = DotaCoreService(credentials=creds)
        self._getpass = getpass_fn
        self._isatty = isatty_fn or sys.stdin.isatty

    @property
    def credentials(self) -> CredentialManager:
        return self.service.credentials

    def _prompt_vault_password(self, *, creating: bool) -> Optional[str]:
        """Prompt interactively for a master password with retries (returns None if unavailable)."""
        if not self._isatty():
            return None

        if creating:
            for attempt in range(1, MAX_PASSWORD_ATTEMPTS + 1):
                first = self._getpass("Create master password for encrypted vault: ")
                if not first:
                    self.ui.print_warning("Master password cannot be empty.")
                    continue
                second = self._getpass("Confirm master password: ")
                if first == second:
                    return first
                remaining = MAX_PASSWORD_ATTEMPTS - attempt
                if remaining > 0:
                    self.ui.print_warning(
                        f"Passwords did not match. {remaining} attempt(s) remaining."
                    )
                else:
                    self.ui.print_error("Passwords did not match after maximum attempts.")
            return None

        for attempt in range(1, MAX_PASSWORD_ATTEMPTS + 1):
            pw = self._getpass("Enter master password to unlock encrypted vault: ")
            if not pw:
                self.ui.print_warning("Master password cannot be empty.")
                continue
            try:
                self.credentials.vault.verify_password(pw)
                return pw
            except CredentialDecryptionError as exc:
                remaining = MAX_PASSWORD_ATTEMPTS - attempt
                if remaining > 0:
                    self.ui.print_warning(f"{exc} {remaining} attempt(s) remaining.")
                else:
                    self.ui.print_error(f"{exc} Maximum attempts reached.")
        return None

    def _resolve_password_for_vault_write(self) -> Optional[str]:
        env_pw = self.credentials.env.get(MASTER_PASSWORD_ENV_VAR)
        if env_pw:
            return env_pw
        creating = True
        try:
            creating = not (
                self.credentials.vault.exists() and self.credentials.vault.list_keys()
            )
        except CredentialDecryptionError:
            creating = False
        return self._prompt_vault_password(creating=creating)

    def set_command(
        self,
        key: str,
        *,
        backend: str = "auto",
        from_stdin: bool = False,
    ) -> int:
        try:
            spec = self.credentials.get_spec(key)
        except ValueError as exc:
            self.ui.print_error(str(exc))
            return 2

        try:
            if from_stdin:
                secret = sys.stdin.read()
            elif self._isatty():
                secret = self._getpass(f"Enter {spec.label} ({spec.name}): ")
            else:
                self.ui.print_error(
                    "Standard input is not interactive. Pass --from-stdin to pipe the secret safely."
                )
                return 2

            pw: Optional[str] = None
            mode = backend.strip().lower()
            need_vault = mode == "vault"
            if mode == "auto":
                kr_ok, _kr_reason = self.credentials.keyring_backend.is_available()
                need_vault = not kr_ok

            if need_vault:
                pw = self._resolve_password_for_vault_write()
                if not pw and not self.credentials.env.get(MASTER_PASSWORD_ENV_VAR):
                    # Let CredentialManager emit the canonical fail-closed message
                    # unless interactive retry already exhausted cleanly.
                    if self._isatty() and not from_stdin:
                        return 1

            used_backend = self.service.set_credential(
                spec.name,
                secret,
                backend=mode,
                password=pw,
            )
        except KeyboardInterrupt:
            self.ui.print_warning("Operation canceled by user.")
            return 130
        except (CredentialDecryptionError, CredentialStoreUnavailableError, CredentialError) as exc:
            self.ui.print_error(str(exc))
            return 1
        except ValueError as exc:
            self.ui.print_error(str(exc))
            return 2

        preview = mask_secret(secret.strip())
        backend_label = "OS keyring" if used_backend == "keyring" else f"encrypted vault ({self.credentials.vault.vault_path})"
        self.ui.print_success(f"Saved '{spec.name}' to {backend_label} ({preview}).")
        if (self.credentials.env.get(spec.env_var) or "").strip():
            self.ui.print_warning(
                f"Note: {spec.env_var} is currently set in the environment and takes priority over stored values."
            )
        return 0

    def status_command(self, *, as_json: bool = False) -> int:
        try:
            statuses = self.service.list_credential_statuses()
            diag = self.credentials.storage_diagnostics()
        except CredentialError as exc:
            self.ui.print_error(str(exc))
            return 1

        if as_json:
            payload = {
                "schema_version": 1,
                "storage": diag,
                "credentials": [s.to_dict() for s in statuses],
            }
            sys.stdout.write(json.dumps(payload, indent=2) + "\n")
            return 0

        self.ui.print_section("Stored Credentials")
        kr_status = (
            paint("available", Style.GREEN)
            if diag["keyring_available"]
            else paint(f"unavailable ({diag['keyring_reason']})", Style.YELLOW)
        )
        self.ui.print_info(f"OS keyring: {kr_status}")
        vault_state = "exists" if diag["vault_exists"] else "not created"
        self.ui.print_info(f"Encrypted vault: {diag['vault_path']} ({vault_state})")
        self.ui.print_info(
            f"{MASTER_PASSWORD_ENV_VAR}: {'set' if diag['master_password_env_set'] else 'not set'}"
        )

        sep = paint("-" * 82, Style.GRAY)
        print(f"\n{sep}")
        print(f"{'KEY':<20} {'STATUS':<12} {'SOURCE':<10} {'PREVIEW':<14} {'ENV VAR'}")
        print(sep)
        for st in statuses:
            if not st.configured:
                status_text = paint("not set", Style.GRAY)
                status_pad = 12 + len(status_text) - len("not set")
                preview = "-"
            elif st.locked:
                status_text = paint("locked", Style.YELLOW)
                status_pad = 12 + len(status_text) - len("locked")
                preview = "(locked)"
            else:
                status_text = paint("configured", Style.GREEN)
                status_pad = 12 + len(status_text) - len("configured")
                preview = st.masked_preview or "****"

            note = ""
            if st.has_env_override and (st.in_keyring or st.in_vault):
                note = paint(" (overrides stored)", Style.CYAN)
            print(
                f"{st.name:<20} {status_text:<{status_pad}} {st.source:<10} "
                f"{preview:<14} {st.env_var}{note}"
            )
        print(sep)
        return 0

    def delete_command(
        self,
        key: str,
        *,
        from_backend: str = "all",
    ) -> int:
        try:
            spec = self.credentials.get_spec(key)
        except ValueError as exc:
            self.ui.print_error(str(exc))
            return 2

        try:
            removed = self.service.delete_credential(spec.name, from_backend=from_backend)
        except (CredentialStoreUnavailableError, CredentialError) as exc:
            self.ui.print_error(str(exc))
            return 1
        except ValueError as exc:
            self.ui.print_error(str(exc))
            return 2

        removed_from = [b for b, did_remove in removed.items() if did_remove]
        if removed_from:
            self.ui.print_success(
                f"Deleted '{spec.name}' from: {', '.join(removed_from)}."
            )
        else:
            self.ui.print_info(f"No stored entry found for '{spec.name}'.")

        if (self.credentials.env.get(spec.env_var) or "").strip():
            self.ui.print_warning(
                f"Note: {spec.env_var} environment variable is still set in this shell."
            )
        return 0


def known_credential_choices() -> list[str]:
    """Return sorted list of valid credential key names for CLI choices."""
    return sorted(KNOWN_CREDENTIALS.keys())
