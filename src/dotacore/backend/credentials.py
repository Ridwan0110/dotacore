"""Secure credential storage using OS keyring and scrypt+Fernet encrypted fallback.

Persistence for the encrypted fallback vault delegates to the vendored
`redu_config_manager.ConfigManager` (supporting JSON/YAML, UTF-8 encoding,
atomic writes, and POSIX 0o600 permissions).
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Tuple

from ..redu_config_manager import ConfigManager

from .config import (
    CREDENTIALS_ENV_DIR_VAR,
    CREDENTIALS_ENV_FILE_VAR,
    CREDENTIALS_VAULT_FILENAME,
    DEFAULT_CONFIG_DIR,
    KEYRING_SERVICE_NAME,
    MASTER_PASSWORD_ENV_VAR,
)
from .exceptions import (
    CredentialDecryptionError,
    CredentialError,
    CredentialStoreUnavailableError,
)

VAULT_SCHEMA_VERSION = 1
SCRYPT_N = 2**15
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_SALT_BYTES = 16
SCRYPT_DKLEN = 32
MAX_SCRYPT_MEM = 64 * 1024 * 1024  # 64 MiB (safe margin for n=32768, r=8, p=1)


def _utc_now_iso() -> str:
    return (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


@dataclass(frozen=True)
class CredentialSpec:
    """Metadata describing a supported secret credential."""

    name: str
    env_var: str
    label: str
    description: str = ""


KNOWN_CREDENTIALS: dict[str, CredentialSpec] = {
    "stratz_api_key": CredentialSpec(
        name="stratz_api_key",
        env_var="STRATZ_API_KEY",
        label="Stratz API Key",
        description="Bearer API token for Stratz GraphQL API requests.",
    ),
    "opendota_api_key": CredentialSpec(
        name="opendota_api_key",
        env_var="OPENDOTA_API_KEY",
        label="OpenDota API Key",
        description="Optional API key for higher OpenDota API rate limits.",
    ),
    "failover_token": CredentialSpec(
        name="failover_token",
        env_var="DOTACORE_FAILOVER_TOKEN",
        label="Failover Shared Secret",
        description="HMAC-SHA256 shared secret authenticating primary-to-backup failover requests.",
    ),
    "discord_webhook": CredentialSpec(
        name="discord_webhook",
        env_var="DOTACORE_DISCORD_WEBHOOK",
        label="Discord Webhook URL",
        description="Optional Discord webhook URL notified when failover launches Dota 2.",
    ),
}


@dataclass(frozen=True)
class CredentialStatus:
    """Safe, redacted status snapshot for a single credential key."""

    name: str
    env_var: str
    label: str
    configured: bool
    source: str  # "env" | "keyring" | "vault" | "none"
    masked_preview: Optional[str] = None
    locked: bool = False
    has_env_override: bool = False
    in_keyring: bool = False
    in_vault: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "env_var": self.env_var,
            "label": self.label,
            "configured": self.configured,
            "source": self.source,
            "masked_preview": self.masked_preview,
            "locked": self.locked,
            "has_env_override": self.has_env_override,
            "in_keyring": self.in_keyring,
            "in_vault": self.in_vault,
        }


def mask_secret(value: Optional[str]) -> str:
    """Return a redacted preview of a secret suitable for terminal/JSON display."""
    if not value:
        return ""
    if len(value) <= 8:
        return "****"
    return f"****{value[-4:]}"


def validate_secret_value(value: str) -> str:
    """Normalize and reject empty or control-character-containing secret values."""
    if not isinstance(value, str):
        raise CredentialError("Credential value must be a string.")
    cleaned = value.strip()
    if not cleaned:
        raise CredentialError("Credential value cannot be empty.")
    if any(ch in cleaned for ch in ("\r", "\n", "\x00")):
        raise CredentialError("Credential value cannot contain newlines or null bytes.")
    return cleaned


def derive_fernet_key(
    password: str,
    salt: bytes,
    *,
    n: int = SCRYPT_N,
    r: int = SCRYPT_R,
    p: int = SCRYPT_P,
) -> bytes:
    """
    Derive an independent 32-byte URL-safe Base64 Fernet key using stdlib scrypt.

    Unlike MD5(pw)+MD5(pw), scrypt is salted, memory-hard, and produces 32
    independent bytes so Fernet's HMAC-SHA256 signing key and AES-128-CBC
    encryption key are distinct.
    """
    if not password:
        raise CredentialError("Master password cannot be empty.")
    raw = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=n,
        r=r,
        p=p,
        maxmem=MAX_SCRYPT_MEM,
        dklen=SCRYPT_DKLEN,
    )
    return base64.urlsafe_b64encode(raw)


def _get_fernet_cls() -> tuple[Any, Any]:
    try:
        from cryptography.fernet import Fernet, InvalidToken
    except ImportError as exc:  # pragma: no cover - cryptography is in requirements.txt
        raise CredentialStoreUnavailableError(
            "The 'cryptography' package is required for the encrypted credential vault."
        ) from exc
    return Fernet, InvalidToken


def resolve_default_vault_path(env: Optional[Mapping[str, str]] = None) -> Path:
    """Resolve the default encrypted vault path from env vars or ~/.dotacore."""
    source_env = env if env is not None else os.environ
    explicit_file = (source_env.get(CREDENTIALS_ENV_FILE_VAR) or "").strip()
    if explicit_file:
        return Path(explicit_file).expanduser()
    explicit_dir = (source_env.get(CREDENTIALS_ENV_DIR_VAR) or "").strip()
    if explicit_dir:
        return Path(explicit_dir).expanduser() / CREDENTIALS_VAULT_FILENAME
    return DEFAULT_CONFIG_DIR / CREDENTIALS_VAULT_FILENAME


def is_keyring_available() -> tuple[bool, Optional[str]]:
    """
    Check whether `keyring` is installed and backed by a real OS credential store.

    Returns `(True, None)` when usable, or `(False, reason)` when unavailable
    (e.g., headless Linux without Secret Service/KWallet, fail/null backend).
    """
    try:
        import keyring
        from keyring.backends import fail, null
    except ImportError:
        return False, "The 'keyring' package is not installed."

    try:
        backend = keyring.get_keyring()
    except Exception as exc:
        return False, f"OS keyring initialization failed: {exc}"

    if isinstance(backend, (fail.Keyring, null.Keyring)):
        return (
            False,
            f"No active OS keyring backend detected ({type(backend).__module__}.{type(backend).__name__}).",
        )

    # Some headless environments report ChainerBackend wrapping no usable backend.
    backends = getattr(backend, "backends", None)
    if backends is not None and not backends:
        return False, "OS keyring chainer has no active backends."

    return True, None


class KeyringBackend:
    """Thin wrapper around the OS credential store via the `keyring` package."""

    def __init__(self, service_name: str = KEYRING_SERVICE_NAME):
        self.service_name = service_name

    def is_available(self) -> tuple[bool, Optional[str]]:
        return is_keyring_available()

    def get(self, key: str) -> Optional[str]:
        available, reason = self.is_available()
        if not available:
            return None
        try:
            import keyring
            from keyring.errors import KeyringError

            try:
                value = keyring.get_password(self.service_name, key)
            except KeyringError as exc:
                raise CredentialStoreUnavailableError(
                    f"Failed reading '{key}' from OS keyring: {exc}"
                ) from exc
            return value if value else None
        except CredentialStoreUnavailableError:
            raise
        except Exception as exc:
            raise CredentialStoreUnavailableError(
                f"Unexpected OS keyring error while reading '{key}': {exc}"
            ) from exc

    def set(self, key: str, value: str) -> None:
        available, reason = self.is_available()
        if not available:
            raise CredentialStoreUnavailableError(reason or "OS keyring is unavailable.")
        try:
            import keyring
            from keyring.errors import KeyringError

            try:
                keyring.set_password(self.service_name, key, value)
            except KeyringError as exc:
                raise CredentialStoreUnavailableError(
                    f"Failed saving '{key}' to OS keyring: {exc}"
                ) from exc
        except CredentialStoreUnavailableError:
            raise
        except Exception as exc:
            raise CredentialStoreUnavailableError(
                f"Unexpected OS keyring error while saving '{key}': {exc}"
            ) from exc

    def delete(self, key: str) -> bool:
        available, _reason = self.is_available()
        if not available:
            return False
        try:
            import keyring
            from keyring.errors import KeyringError, PasswordDeleteError

            try:
                keyring.delete_password(self.service_name, key)
                return True
            except PasswordDeleteError:
                return False
            except KeyringError as exc:
                raise CredentialStoreUnavailableError(
                    f"Failed deleting '{key}' from OS keyring: {exc}"
                ) from exc
        except CredentialStoreUnavailableError:
            raise
        except Exception as exc:
            raise CredentialStoreUnavailableError(
                f"Unexpected OS keyring error while deleting '{key}': {exc}"
            ) from exc


class EncryptedFileVault:
    """
    Encrypted local credential vault powered by `redu_config_manager.ConfigManager`.

    Values are individually encrypted with Fernet using a key derived from the
    user's master password via salted stdlib `scrypt`. Never writes plaintext.
    """

    def __init__(self, vault_path: Optional[Path] = None):
        self.vault_path = Path(vault_path).expanduser() if vault_path is not None else resolve_default_vault_path()

    def _open_config(self) -> ConfigManager:
        return ConfigManager(
            self.vault_path,
            auto_create=True,
            file_mode=0o600,
            encoding="utf-8",
            atomic_write=True,
        )

    def exists(self) -> bool:
        return self.vault_path.is_file()

    def _load_existing(self) -> Optional[ConfigManager]:
        if not self.vault_path.is_file():
            return None
        try:
            cfg = self._open_config()
        except ValueError as exc:
            raise CredentialDecryptionError(
                f"Corrupted credentials vault '{self.vault_path}': {exc}"
            ) from exc
        version = cfg.get_value("schema_version")
        if version is not None and version != VAULT_SCHEMA_VERSION:
            raise CredentialDecryptionError(
                f"Unsupported credentials vault schema version: {version}"
            )
        return cfg

    def list_keys(self) -> list[str]:
        """Return stored credential key names without decrypting or prompting."""
        cfg = self._load_existing()
        if cfg is None:
            return []
        entries = cfg.get_value("entries", {})
        if not isinstance(entries, dict):
            return []
        return sorted(str(k) for k in entries.keys())

    def has_entry(self, key: str) -> bool:
        cfg = self._load_existing()
        if cfg is None:
            return False
        return cfg.has_key(f"entries.{key}")

    def _cipher_from_config(self, cfg: ConfigManager, password: str) -> Any:
        Fernet, _InvalidToken = _get_fernet_cls()
        kdf = cfg.get_value("kdf")
        if not isinstance(kdf, dict) or kdf.get("algorithm") != "scrypt":
            raise CredentialDecryptionError(
                f"Credentials vault '{self.vault_path}' has missing or unsupported KDF metadata."
            )
        try:
            salt = base64.b64decode(str(kdf["salt_b64"]).encode("ascii"))
            n = int(kdf["n"])
            r = int(kdf["r"])
            p = int(kdf["p"])
        except Exception as exc:
            raise CredentialDecryptionError(
                f"Credentials vault '{self.vault_path}' has invalid KDF parameters."
            ) from exc
        fernet_key = derive_fernet_key(password, salt, n=n, r=r, p=p)
        return Fernet(fernet_key)

    def _decrypt_token(self, cipher: Any, token: str) -> str:
        _Fernet, InvalidToken = _get_fernet_cls()
        try:
            plaintext = cipher.decrypt(token.encode("utf-8"))
            return plaintext.decode("utf-8")
        except InvalidToken as exc:
            raise CredentialDecryptionError(
                "Wrong master password or corrupted credentials vault."
            ) from exc
        except Exception as exc:
            raise CredentialDecryptionError(
                f"Failed to decrypt credential: {exc}"
            ) from exc

    def verify_password(self, password: str) -> bool:
        """
        Verify `password` against an existing entry in the vault.

        Returns True when the vault does not exist or has no entries yet.
        Raises CredentialDecryptionError if the password is wrong or data is corrupt.
        """
        cfg = self._load_existing()
        if cfg is None:
            return True
        entries = cfg.get_value("entries", {})
        if not isinstance(entries, dict) or not entries:
            return True
        cipher = self._cipher_from_config(cfg, password)
        sample_token = next(iter(entries.values()))
        if not isinstance(sample_token, str):
            raise CredentialDecryptionError("Invalid encrypted entry format in vault.")
        self._decrypt_token(cipher, sample_token)
        return True

    def get(self, key: str, password: str) -> Optional[str]:
        """Decrypt and return `key` from the vault, or None if not present."""
        cfg = self._load_existing()
        if cfg is None:
            return None
        token = cfg.get_value(f"entries.{key}")
        if not isinstance(token, str) or not token:
            return None
        cipher = self._cipher_from_config(cfg, password)
        return self._decrypt_token(cipher, token)

    def set(self, key: str, value: str, password: str) -> None:
        """Encrypt and atomically store `key` in the vault using `password`."""
        cleaned_value = validate_secret_value(value)
        if not password:
            raise CredentialError("Master password is required to encrypt credentials vault.")

        Fernet, _InvalidToken = _get_fernet_cls()
        cfg = self._load_existing()
        if cfg is None:
            cfg = self._open_config()

        entries = cfg.get_value("entries")
        has_existing_entries = isinstance(entries, dict) and len(entries) > 0

        if has_existing_entries and cfg.has_key("kdf"):
            # Ensure all entries in a single vault share the same verified password.
            cipher = self._cipher_from_config(cfg, password)
            sample_token = next(iter(entries.values()))
            if not isinstance(sample_token, str):
                raise CredentialDecryptionError("Invalid encrypted entry format in vault.")
            self._decrypt_token(cipher, sample_token)
        else:
            salt = os.urandom(SCRYPT_SALT_BYTES)
            fernet_key = derive_fernet_key(password, salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P)
            cipher = Fernet(fernet_key)
            cfg.set_value("schema_version", VAULT_SCHEMA_VERSION, save=False)
            cfg.set_value(
                "kdf",
                {
                    "algorithm": "scrypt",
                    "n": SCRYPT_N,
                    "r": SCRYPT_R,
                    "p": SCRYPT_P,
                    "salt_b64": base64.b64encode(salt).decode("ascii"),
                },
                save=False,
            )

        encrypted_token = cipher.encrypt(cleaned_value.encode("utf-8")).decode("utf-8")
        cfg.set_value(f"entries.{key}", encrypted_token, save=False)
        cfg.set_value("updated_at", _utc_now_iso(), save=False)
        try:
            cfg.save_config()
        except ValueError as exc:
            raise CredentialError(f"Failed saving credentials vault '{self.vault_path}': {exc}") from exc

    def delete(self, key: str) -> bool:
        """Remove `key` from the vault without needing the master password."""
        cfg = self._load_existing()
        if cfg is None:
            return False
        removed = cfg.delete_value(f"entries.{key}", save=False)
        if not removed:
            return False

        remaining = cfg.get_value("entries", {})
        if not isinstance(remaining, dict) or not remaining:
            self.vault_path.unlink(missing_ok=True)
            return True

        cfg.set_value("updated_at", _utc_now_iso(), save=False)
        try:
            cfg.save_config()
        except ValueError as exc:
            raise CredentialError(f"Failed updating credentials vault '{self.vault_path}': {exc}") from exc
        return True


class CredentialManager:
    """
    Unified credential manager for DotaCore.

    Resolution priority (read-only; env vars never overwrite stored secrets):
      1. Environment variable (e.g. STRATZ_API_KEY, OPENDOTA_API_KEY)
      2. OS native keyring (`keyring` library, zero-prompt on desktop OSes)
      3. Encrypted local fallback vault (`redu_config_manager` + scrypt/Fernet)
    """

    def __init__(
        self,
        *,
        keyring_backend: Optional[KeyringBackend] = None,
        vault: Optional[EncryptedFileVault] = None,
        vault_path: Optional[Path] = None,
        env: Optional[Mapping[str, str]] = None,
        password_provider: Optional[Callable[[str], Optional[str]]] = None,
        service_name: str = KEYRING_SERVICE_NAME,
    ):
        self.env: Mapping[str, str] = env if env is not None else os.environ
        self.keyring_backend = keyring_backend or KeyringBackend(service_name=service_name)
        if vault is not None:
            self.vault = vault
        else:
            resolved_path = (
                Path(vault_path).expanduser()
                if vault_path is not None
                else resolve_default_vault_path(self.env)
            )
            self.vault = EncryptedFileVault(resolved_path)
        self.password_provider = password_provider

    def get_spec(self, name: str) -> CredentialSpec:
        """Look up metadata for a known credential key."""
        key = name.strip().lower()
        spec = KNOWN_CREDENTIALS.get(key)
        if spec is None:
            known = ", ".join(sorted(KNOWN_CREDENTIALS.keys()))
            raise ValueError(f"Unknown credential '{name}'. Known credentials: {known}")
        return spec

    def _resolve_master_password(
        self,
        *,
        explicit: Optional[str] = None,
        prompt: bool = False,
        purpose: str = "unlock",
    ) -> Optional[str]:
        if explicit:
            return explicit
        env_pw = self.env.get(MASTER_PASSWORD_ENV_VAR)
        if env_pw:
            return env_pw
        if prompt and self.password_provider is not None:
            provided = self.password_provider(purpose)
            return provided if provided else None
        return None

    def _safe_keyring_get(self, key: str) -> Optional[str]:
        try:
            return self.keyring_backend.get(key)
        except CredentialStoreUnavailableError:
            return None

    def resolve_source(self, name: str, *, include_env: bool = True) -> str:
        """Return where `name` is currently configured without decrypting or prompting."""
        spec = self.get_spec(name)
        if include_env and (self.env.get(spec.env_var) or "").strip():
            return "env"
        if self._safe_keyring_get(spec.name) is not None:
            return "keyring"
        try:
            if self.vault.has_entry(spec.name):
                return "vault"
        except CredentialDecryptionError:
            return "vault"
        return "none"

    def get_secret(
        self,
        name: str,
        *,
        include_env: bool = True,
        password: Optional[str] = None,
        prompt_password: bool = False,
    ) -> Optional[str]:
        """
        Resolve and return a credential value following priority:
        env -> OS keyring -> encrypted file vault.

        When the value lives only in the encrypted vault and no password is
        supplied (and `prompt_password=False`), returns None rather than blocking.
        Raises CredentialDecryptionError if a supplied password is wrong.
        """
        spec = self.get_spec(name)

        if include_env:
            env_val = (self.env.get(spec.env_var) or "").strip()
            if env_val:
                return env_val

        kr_val = self._safe_keyring_get(spec.name)
        if kr_val is not None:
            return kr_val

        if not self.vault.has_entry(spec.name):
            return None

        resolved_pw = self._resolve_master_password(
            explicit=password,
            prompt=prompt_password,
            purpose="unlock",
        )
        if not resolved_pw:
            return None
        return self.vault.get(spec.name, resolved_pw)

    def set_secret(
        self,
        name: str,
        value: str,
        *,
        backend: str = "auto",
        password: Optional[str] = None,
        prompt_password: bool = False,
    ) -> str:
        """
        Securely store `value` for `name` and return the backend used ('keyring' or 'vault').

        Fails closed: never writes plaintext to disk when the OS keyring is
        unavailable and no master password is supplied for the encrypted vault.
        """
        spec = self.get_spec(name)
        cleaned = validate_secret_value(value)
        mode = backend.strip().lower()
        if mode not in ("auto", "keyring", "vault"):
            raise ValueError(f"Unsupported backend '{backend}'. Expected: auto, keyring, vault.")

        if mode in ("auto", "keyring"):
            kr_ok, kr_reason = self.keyring_backend.is_available()
            if kr_ok:
                self.keyring_backend.set(spec.name, cleaned)
                # Remove any stale fallback copy to avoid split-brain.
                try:
                    self.vault.delete(spec.name)
                except CredentialError:
                    pass
                return "keyring"
            if mode == "keyring":
                raise CredentialStoreUnavailableError(
                    kr_reason or "OS keyring is unavailable on this machine."
                )

        # Fallback / explicit encrypted vault path.
        purpose = "unlock" if (self.vault.exists() and self.vault.list_keys()) else "create"
        resolved_pw = self._resolve_master_password(
            explicit=password,
            prompt=prompt_password,
            purpose=purpose,
        )
        if not resolved_pw:
            raise CredentialStoreUnavailableError(
                "No OS keyring is available and no master password was provided for the "
                f"encrypted vault. Set {MASTER_PASSWORD_ENV_VAR}, pass a master password, "
                f"or export {spec.env_var} instead. Refusing to store secrets in plaintext."
            )

        self.vault.set(spec.name, cleaned, resolved_pw)
        if mode == "vault":
            # Keep single source of truth when explicitly switching a key to vault.
            try:
                self.keyring_backend.delete(spec.name)
            except CredentialStoreUnavailableError:
                pass
        return "vault"

    def delete_secret(self, name: str, *, from_backend: str = "all") -> dict[str, bool]:
        """Remove `name` from keyring, encrypted vault, or both."""
        spec = self.get_spec(name)
        target = from_backend.strip().lower()
        if target not in ("all", "keyring", "vault"):
            raise ValueError(
                f"Unsupported backend '{from_backend}'. Expected: all, keyring, vault."
            )

        removed = {"keyring": False, "vault": False}
        if target in ("all", "keyring"):
            removed["keyring"] = self.keyring_backend.delete(spec.name)
        if target in ("all", "vault"):
            removed["vault"] = self.vault.delete(spec.name)
        return removed

    def list_statuses(
        self,
        *,
        password: Optional[str] = None,
    ) -> list[CredentialStatus]:
        """Return safe, redacted status entries for all known credentials."""
        resolved_pw = self._resolve_master_password(explicit=password, prompt=False)
        vault_corrupt = False
        vault_keys: set[str] = set()
        try:
            vault_keys = set(self.vault.list_keys())
        except CredentialDecryptionError:
            vault_corrupt = True

        statuses: list[CredentialStatus] = []
        for spec in KNOWN_CREDENTIALS.values():
            env_val = (self.env.get(spec.env_var) or "").strip()
            has_env = bool(env_val)
            kr_val = self._safe_keyring_get(spec.name)
            in_keyring = kr_val is not None
            in_vault = spec.name in vault_keys

            source = "none"
            masked: Optional[str] = None
            locked = False

            if has_env:
                source = "env"
                masked = mask_secret(env_val)
            elif in_keyring:
                source = "keyring"
                masked = mask_secret(kr_val)
            elif in_vault:
                source = "vault"
                if resolved_pw:
                    try:
                        decrypted = self.vault.get(spec.name, resolved_pw)
                        masked = mask_secret(decrypted)
                    except CredentialDecryptionError:
                        locked = True
                        masked = None
                else:
                    locked = True
                    masked = None
            elif vault_corrupt:
                masked = None

            statuses.append(
                CredentialStatus(
                    name=spec.name,
                    env_var=spec.env_var,
                    label=spec.label,
                    configured=source != "none",
                    source=source,
                    masked_preview=masked,
                    locked=locked,
                    has_env_override=has_env,
                    in_keyring=in_keyring,
                    in_vault=in_vault,
                )
            )
        return statuses

    def storage_diagnostics(self) -> dict[str, Any]:
        """Return non-secret storage diagnostics for UI status output and probes."""
        kr_ok, kr_reason = self.keyring_backend.is_available()
        return {
            "keyring_available": kr_ok,
            "keyring_reason": kr_reason,
            "vault_path": str(self.vault.vault_path),
            "vault_exists": self.vault.exists(),
            "master_password_env_set": bool(self.env.get(MASTER_PASSWORD_ENV_VAR)),
        }


def probe_credential_storage(service: Any) -> Tuple[bool, Optional[str]]:
    """Runtime probe checking whether keyring or encrypted vault storage is usable."""
    creds = getattr(service, "credentials", None)
    if creds is None:
        return False, "CredentialManager is not initialized on this service."

    diag = creds.storage_diagnostics()
    if diag["keyring_available"]:
        return True, None
    if diag["master_password_env_set"]:
        return True, None
    if diag["vault_exists"]:
        return True, None
    return (
        False,
        f"OS keyring unavailable ({diag['keyring_reason']}). "
        f"Set {MASTER_PASSWORD_ENV_VAR} to use the encrypted vault or provide API keys via env vars.",
    )
