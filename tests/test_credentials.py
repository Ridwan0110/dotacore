from __future__ import annotations

import base64
import io
import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from dotacore.backend.config import MASTER_PASSWORD_ENV_VAR
from dotacore.backend.credentials import (
    CredentialManager,
    EncryptedFileVault,
    KeyringBackend,
    derive_fernet_key,
    is_keyring_available,
    mask_secret,
    resolve_default_vault_path,
    validate_secret_value,
)
from dotacore.backend.exceptions import (
    CredentialDecryptionError,
    CredentialError,
    CredentialStoreUnavailableError,
)
from dotacore.backend.service import DotaCoreService
import dotacore.cli as dotacore
from dotacore.frontend.cli.credentials import CredentialsCLI
from dotacore.frontend.cli.ui import TerminalUI


class InMemoryKeyring:
    """Deterministic fake KeyringBackend for unit tests."""

    def __init__(self, *, available: bool = True, reason: str = "no backend"):
        self.available = available
        self.reason = reason
        self.data: dict[str, str] = {}

    def is_available(self):
        return (self.available, None if self.available else self.reason)

    def get(self, key: str):
        if not self.available:
            return None
        return self.data.get(key)

    def set(self, key: str, value: str) -> None:
        if not self.available:
            raise CredentialStoreUnavailableError(self.reason)
        self.data[key] = value

    def delete(self, key: str) -> bool:
        if not self.available:
            return False
        return self.data.pop(key, None) is not None


def test_mask_secret_and_validation():
    assert mask_secret("") == ""
    assert mask_secret(None) == ""
    assert mask_secret("short") == "****"
    assert mask_secret("12345678") == "****"
    assert mask_secret("eyJhbGciOiJIUzI1NiJ9.abcd") == "****abcd"

    assert validate_secret_value("  my-key-123  ") == "my-key-123"
    with pytest.raises(CredentialError):
        validate_secret_value("   ")
    with pytest.raises(CredentialError):
        validate_secret_value("bad\nkey")
    with pytest.raises(CredentialError):
        validate_secret_value("bad\x00key")


def test_derive_fernet_key_uses_salt_and_independent_halves():
    import base64

    k1 = derive_fernet_key("secret-pass", b"0123456789abcdef")
    k2 = derive_fernet_key("secret-pass", b"fedcba9876543210")
    assert k1 != k2
    raw = base64.urlsafe_b64decode(k1)
    assert len(raw) == 32
    # Signing key half and encryption key half must NOT be identical (unlike md5+md5).
    assert raw[:16] != raw[16:]


def test_resolve_default_vault_path():
    p_default = resolve_default_vault_path({})
    assert p_default.name == "credentials.enc.json"
    assert p_default.parent.name == ".dotacore"

    p_dir = resolve_default_vault_path({"DOTACORE_CONFIG_DIR": "/tmp/dc-cfg"})
    assert p_dir == Path("/tmp/dc-cfg") / "credentials.enc.json"

    p_file = resolve_default_vault_path(
        {
            "DOTACORE_CONFIG_DIR": "/tmp/dc-cfg",
            "DOTACORE_CREDENTIALS_FILE": "/tmp/custom/my.enc.yaml",
        }
    )
    assert p_file == Path("/tmp/custom/my.enc.yaml")


@pytest.mark.parametrize("ext", [".json", ".yaml"])
def test_encrypted_file_vault_roundtrip_and_security(tmp_path: Path, ext: str):
    vault_path = tmp_path / f"credentials.enc{ext}"
    vault = EncryptedFileVault(vault_path)
    assert not vault.exists()
    assert vault.list_keys() == []

    secret_val = "stratz-super-secret-jwt-9988"
    vault.set("stratz_api_key", secret_val, "correct-horse-battery")
    assert vault.exists()
    assert vault.list_keys() == ["stratz_api_key"]

    # Plaintext must never appear on disk.
    raw_disk = vault_path.read_text(encoding="utf-8")
    assert secret_val not in raw_disk
    assert "scrypt" in raw_disk

    # Right password decrypts cleanly.
    assert vault.get("stratz_api_key", "correct-horse-battery") == secret_val
    assert vault.verify_password("correct-horse-battery") is True

    # Wrong password raises CredentialDecryptionError.
    with pytest.raises(CredentialDecryptionError):
        vault.get("stratz_api_key", "wrong-password")
    with pytest.raises(CredentialDecryptionError):
        vault.set("opendota_api_key", "od-key-123", "wrong-password")

    # Adding a second key with the matching password succeeds.
    vault.set("opendota_api_key", "od-key-123", "correct-horse-battery")
    assert vault.list_keys() == ["opendota_api_key", "stratz_api_key"]
    assert vault.get("opendota_api_key", "correct-horse-battery") == "od-key-123"

    # Deleting both keys removes the vault file cleanly.
    assert vault.delete("stratz_api_key") is True
    assert vault.delete("stratz_api_key") is False
    assert vault.exists()
    assert vault.delete("opendota_api_key") is True
    assert not vault.exists()


def test_encrypted_file_vault_tamper_detection(tmp_path: Path):
    vault_path = tmp_path / "credentials.enc.json"
    vault = EncryptedFileVault(vault_path)
    vault.set("stratz_api_key", "my-secret-token-1234", "pw123")

    data = json.loads(vault_path.read_text(encoding="utf-8"))
    token = data["entries"]["stratz_api_key"]
    raw = bytearray(base64.urlsafe_b64decode(token.encode("ascii")))
    raw[-1] ^= 0xFF
    flipped = base64.urlsafe_b64encode(bytes(raw)).decode("ascii")
    data["entries"]["stratz_api_key"] = flipped
    vault_path.write_text(json.dumps(data), encoding="utf-8")

    with pytest.raises(CredentialDecryptionError):
        vault.get("stratz_api_key", "pw123")


def test_is_keyring_available_rejects_fail_and_null_backends():
    from keyring.backends import fail, null

    with patch("keyring.get_keyring", return_value=fail.Keyring()):
        ok, reason = is_keyring_available()
        assert ok is False
        assert reason is not None

    with patch("keyring.get_keyring", return_value=null.Keyring()):
        ok, reason = is_keyring_available()
        assert ok is False
        assert reason is not None

    fake_real = MagicMock()
    del fake_real.backends  # not a ChainerBackend
    with patch("keyring.get_keyring", return_value=fake_real):
        ok, reason = is_keyring_available()
        assert ok is True
        assert reason is None


def test_keyring_backend_operations():
    kb = KeyringBackend(service_name="dotacore-test")
    with (
        patch.object(kb, "is_available", return_value=(True, None)),
        patch("keyring.set_password") as mock_set,
        patch("keyring.get_password", return_value="val-123") as mock_get,
        patch("keyring.delete_password") as mock_del,
    ):
        kb.set("stratz_api_key", "val-123")
        mock_set.assert_called_once_with("dotacore-test", "stratz_api_key", "val-123")
        assert kb.get("stratz_api_key") == "val-123"
        mock_get.assert_called_once_with("dotacore-test", "stratz_api_key")
        assert kb.delete("stratz_api_key") is True
        mock_del.assert_called_once_with("dotacore-test", "stratz_api_key")

    from keyring.errors import KeyringError, PasswordDeleteError

    with (
        patch.object(kb, "is_available", return_value=(True, None)),
        patch("keyring.delete_password", side_effect=PasswordDeleteError("missing")),
    ):
        assert kb.delete("stratz_api_key") is False

    with (
        patch.object(kb, "is_available", return_value=(True, None)),
        patch("keyring.set_password", side_effect=KeyringError("boom")),
    ):
        with pytest.raises(CredentialStoreUnavailableError):
            kb.set("stratz_api_key", "x")


def test_credential_manager_priority_and_non_mutating_env(tmp_path: Path):
    kr = InMemoryKeyring(available=True)
    vault = EncryptedFileVault(tmp_path / "vault.enc.json")
    env: dict[str, str] = {}
    mgr = CredentialManager(keyring_backend=kr, vault=vault, env=env)

    # Save to vault first, then save to keyring (auto cleans up stale vault copy).
    assert mgr.set_secret("stratz_api_key", "vault-secret-1111", backend="vault", password="pw") == "vault"
    assert vault.has_entry("stratz_api_key") is True
    assert mgr.resolve_source("stratz_api_key") == "vault"
    assert mgr.get_secret("stratz_api_key") is None  # no password, non-blocking
    assert mgr.get_secret("stratz_api_key", password="pw") == "vault-secret-1111"

    # Saving with auto uses keyring and cleans stale vault entry.
    assert mgr.set_secret("stratz_api_key", "keyring-secret-2222", backend="auto") == "keyring"
    assert vault.has_entry("stratz_api_key") is False
    assert mgr.resolve_source("stratz_api_key") == "keyring"
    assert mgr.get_secret("stratz_api_key") == "keyring-secret-2222"

    # Env var overrides at runtime WITHOUT mutating keyring.
    env["STRATZ_API_KEY"] = "env-override-3333"
    assert mgr.resolve_source("stratz_api_key") == "env"
    assert mgr.get_secret("stratz_api_key") == "env-override-3333"
    assert kr.data["stratz_api_key"] == "keyring-secret-2222"

    statuses = {s.name: s for s in mgr.list_statuses()}
    st = statuses["stratz_api_key"]
    assert st.configured is True
    assert st.source == "env"
    assert st.masked_preview == "****3333"
    assert st.has_env_override is True
    assert st.in_keyring is True
    assert "env-override-3333" not in json.dumps(st.to_dict())


def test_credential_manager_fails_closed_without_keyring_or_password(tmp_path: Path):
    kr = InMemoryKeyring(available=False, reason="headless Linux")
    vault = EncryptedFileVault(tmp_path / "vault.enc.json")
    mgr = CredentialManager(keyring_backend=kr, vault=vault, env={})

    with pytest.raises(CredentialStoreUnavailableError, match="plaintext"):
        mgr.set_secret("stratz_api_key", "secret-val", backend="auto")
    assert not vault.exists()

    # With master password env var, falls back to encrypted vault cleanly.
    mgr_with_pw = CredentialManager(
        keyring_backend=kr,
        vault=vault,
        env={MASTER_PASSWORD_ENV_VAR: "vault-pw"},
    )
    assert mgr_with_pw.set_secret("stratz_api_key", "secret-val-9876", backend="auto") == "vault"
    assert vault.exists()
    assert mgr_with_pw.get_secret("stratz_api_key") == "secret-val-9876"


def test_service_resolves_opendota_api_key_and_exposes_capability(tmp_path: Path):
    kr = InMemoryKeyring(available=True)
    kr.data["opendota_api_key"] = "stored-od-key"
    mgr = CredentialManager(
        keyring_backend=kr,
        vault=EncryptedFileVault(tmp_path / "vault.enc.json"),
        env={},
    )
    svc = DotaCoreService(credentials=mgr)
    assert svc.api.api_key == "stored-od-key"
    assert svc.supports("credentials.manage", check_runtime=True) is True

    manifest = svc.export_capabilities_manifest(check_runtime=True)
    assert manifest["environment"]["has_api_key"] is True
    assert manifest["environment"]["has_stratz_api_key"] is False
    assert manifest["environment"]["keyring_available"] is True
    assert "stored-od-key" not in json.dumps(manifest)


def test_credentials_cli_set_status_delete_and_json_masking(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
):
    kr = InMemoryKeyring(available=True)
    vault = EncryptedFileVault(tmp_path / "vault.enc.json")
    mgr = CredentialManager(keyring_backend=kr, vault=vault, env={})
    svc = DotaCoreService(credentials=mgr)
    cli = CredentialsCLI(
        ui=TerminalUI(),
        service=svc,
        getpass_fn=lambda _prompt: "stratz-cli-secret-4321",
        isatty_fn=lambda: True,
    )

    assert cli.set_command("stratz_api_key") == 0
    out = capsys.readouterr().out
    assert "****4321" in out
    assert "stratz-cli-secret-4321" not in out

    assert cli.status_command(as_json=True) == 0
    payload = json.loads(capsys.readouterr().out)
    serialized = json.dumps(payload)
    assert "stratz-cli-secret-4321" not in serialized
    by_name = {c["name"]: c for c in payload["credentials"]}
    assert by_name["stratz_api_key"]["configured"] is True
    assert by_name["stratz_api_key"]["source"] == "keyring"
    assert by_name["stratz_api_key"]["masked_preview"] == "****4321"

    assert cli.delete_command("stratz_api_key") == 0
    assert mgr.resolve_source("stratz_api_key") == "none"

    # --from-stdin works non-interactively
    monkeypatch.setattr("sys.stdin", io.StringIO("piped-secret-7788\n"))
    cli_pipe = CredentialsCLI(
        ui=TerminalUI(),
        service=svc,
        isatty_fn=lambda: False,
    )
    assert cli_pipe.set_command("stratz_api_key", from_stdin=True) == 0
    assert mgr.get_secret("stratz_api_key") == "piped-secret-7788"

    # Non-TTY without --from-stdin returns usage exit code 2.
    assert cli_pipe.set_command("stratz_api_key", from_stdin=False) == 2


def test_credentials_cli_vault_password_retries(tmp_path: Path):
    kr = InMemoryKeyring(available=False, reason="headless")
    vault = EncryptedFileVault(tmp_path / "vault.enc.json")
    vault.set("opendota_api_key", "existing-secret-1111", "right-pass")

    mgr = CredentialManager(keyring_backend=kr, vault=vault, env={})
    svc = DotaCoreService(credentials=mgr)

    prompts = iter(["new-secret-9999", "wrong-1", "wrong-2", "right-pass"])
    cli = CredentialsCLI(
        ui=TerminalUI(),
        service=svc,
        getpass_fn=lambda _p: next(prompts),
        isatty_fn=lambda: True,
    )
    assert cli.set_command("stratz_api_key", backend="vault") == 0
    assert vault.get("stratz_api_key", "right-pass") == "new-secret-9999"


def test_dotacore_cli_credentials_subcommand_aliases(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    vault_file = tmp_path / "cli_vault.enc.json"
    code = dotacore.main(["creds", "status", "--vault-path", str(vault_file), "--json"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["storage"]["vault_path"] == str(vault_file)

    assert dotacore.main(["credentials"]) == 0
    help_out = capsys.readouterr().out
    assert "stratz_api_key" in help_out

    with pytest.raises(SystemExit) as exc_info:
        dotacore.main(["-m", "12345", "credentials", "status"])
    assert exc_info.value.code == 2
