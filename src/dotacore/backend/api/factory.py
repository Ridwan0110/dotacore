"""Factory and registry for pluggable Dota 2 API providers."""

from __future__ import annotations

from typing import Optional

from ..credentials import CredentialManager
from .base import DotaAPIProvider
from .opendota import OpenDotaClient
from .stratz import StratzClient

PROVIDER_REGISTRY: dict[str, type[DotaAPIProvider]] = {
    "opendota": OpenDotaClient,
    "stratz": StratzClient,
}


def list_providers() -> list[str]:
    """Return sorted identifiers of all registered API providers."""
    return sorted(PROVIDER_REGISTRY.keys())


def create_api_provider(
    provider_name: str,
    *,
    api_key: Optional[str] = None,
    credentials: Optional[CredentialManager] = None,
) -> DotaAPIProvider:
    """Instantiate the requested DotaAPIProvider wired with the matching credential."""
    key = provider_name.strip().lower()
    cls = PROVIDER_REGISTRY.get(key)
    if cls is None:
        supported = ", ".join(list_providers())
        raise ValueError(
            f"Unsupported API provider '{provider_name}'. Supported providers: {supported}"
        )

    resolved_key = (
        api_key
        if api_key is not None
        else (credentials.get_secret(cls.api_key_name) if credentials is not None else None)
    )

    if cls is StratzClient:
        od_key_provider = (
            (lambda: credentials.get_secret("opendota_api_key"))
            if credentials is not None
            else None
        )
        return StratzClient(api_key=resolved_key, opendota_key_provider=od_key_provider)

    return cls(api_key=resolved_key)
