from __future__ import annotations

from typing import Optional


class DotaCoreError(Exception):
    """Base exception for all DotaCore operations."""

    def __init__(self, message: str = "", *, hint: Optional[str] = None):
        super().__init__(message)
        self.hint = hint


class AuthenticationError(DotaCoreError):
    """Raised when an API provider rejects or lacks required authentication credentials."""


class MatchNotFoundError(DotaCoreError):
    """Raised when the specified match ID cannot be found on OpenDota."""


class ProfileNotFoundError(DotaCoreError):
    """Raised when the specified player profile ID cannot be found on OpenDota."""


class ReplayExpiredError(DotaCoreError):
    """Raised when Valve has already purged the replay from their servers."""


class ReplayNotAvailableError(DotaCoreError):
    """Raised when replay metadata or download links are missing."""


class RateLimitExceededError(DotaCoreError):
    """Raised when OpenDota's API rate limits are reached."""


class NetworkError(DotaCoreError):
    """Raised when a network failure occurs during communication."""


class DownloadError(DotaCoreError):
    """Raised when an error occurs during replay download or decompression."""


class ParseTimeoutError(DotaCoreError):
    """Raised when waiting for OpenDota to parse a match exceeds the deadline."""


class ConsoleLogNotFoundError(DotaCoreError):
    """Raised when Dota 2's game/dota/console.log file cannot be found."""


class WindowControlError(DotaCoreError):
    """Raised when Dota 2 window detection, focus, or input automation fails."""


class CredentialError(DotaCoreError):
    """Base exception for credential storage and retrieval failures."""


class CredentialStoreUnavailableError(CredentialError):
    """Raised when no secure storage backend (keyring or encrypted vault) is usable."""


class CredentialDecryptionError(CredentialError):
    """Raised when decrypting an encrypted credential vault fails (wrong password or tampered data)."""


class FailoverError(DotaCoreError):
    """Base exception for outage failover operations."""


class FailoverAuthError(FailoverError):
    """Raised when failover HMAC authentication fails or a token is missing."""


class FailoverTransportError(FailoverError):
    """Raised when failover HTTP communication fails."""
