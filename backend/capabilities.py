"""Declarative capability registry and runtime probe system for DotaCore backend."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import inspect
import platform
import sys
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple, Type

from .interfaces import BaseUI

CAPABILITY_ATTR = "_dotacore_capability_meta"

# Methods on DotaCoreService that provide capability introspection rather than domain features.
INTROSPECTION_METHODS = frozenset(
    {
        "get_capabilities",
        "supports",
        "export_capabilities_manifest",
    }
)

CapabilityProbe = Callable[[Any], Tuple[bool, Optional[str]]]


class CapabilityStatus(str, Enum):
    """Lifecycle status of a backend capability."""

    STABLE = "stable"
    BETA = "beta"
    DEPRECATED = "deprecated"


@dataclass(frozen=True)
class CapabilityMethodInfo:
    """Introspected metadata for a single method belonging to a capability."""

    name: str
    signature: str
    summary: str

    def to_dict(self) -> Dict[str, str]:
        return {
            "name": self.name,
            "signature": self.signature,
            "summary": self.summary,
        }


@dataclass(frozen=True)
class CapabilitySpec:
    """Static definition of a domain-grouped backend capability."""

    id: str
    name: str
    domain: str
    description: str
    methods: Tuple[str, ...]
    status: CapabilityStatus = CapabilityStatus.STABLE
    since: Optional[str] = None
    deprecated_reason: Optional[str] = None
    replaced_by: Optional[str] = None
    required_ui_hooks: Tuple[str, ...] = ()
    runtime_note: Optional[str] = None
    probe: Optional[CapabilityProbe] = field(default=None, repr=False, compare=False)

    @property
    def has_probe(self) -> bool:
        return self.probe is not None


@dataclass
class CapabilityInfo:
    """Resolved capability entry combining static metadata, signatures, and optional probe state."""

    id: str
    name: str
    domain: str
    description: str
    methods: List[CapabilityMethodInfo]
    status: CapabilityStatus = CapabilityStatus.STABLE
    since: Optional[str] = None
    deprecated_reason: Optional[str] = None
    replaced_by: Optional[str] = None
    required_ui_hooks: Tuple[str, ...] = ()
    runtime_note: Optional[str] = None
    has_probe: bool = False
    available: Optional[bool] = None
    unavailable_reason: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "domain": self.domain,
            "description": self.description,
            "status": self.status.value,
            "since": self.since,
            "deprecated_reason": self.deprecated_reason,
            "replaced_by": self.replaced_by,
            "methods": [m.to_dict() for m in self.methods],
            "required_ui_hooks": list(self.required_ui_hooks),
            "runtime_note": self.runtime_note,
            "has_probe": self.has_probe,
            "available": self.available,
            "unavailable_reason": self.unavailable_reason,
        }


def capability(
    capability_id: str,
    *,
    name: Optional[str] = None,
    domain: Optional[str] = None,
    description: Optional[str] = None,
    status: CapabilityStatus = CapabilityStatus.STABLE,
    since: Optional[str] = None,
    deprecated_reason: Optional[str] = None,
    replaced_by: Optional[str] = None,
    required_ui_hooks: Sequence[str] = (),
    runtime_note: Optional[str] = None,
    probe: Optional[CapabilityProbe] = None,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """
    Attach backend capability metadata directly to a service method.

    For domain-grouped capabilities spanning multiple methods, provide full
    metadata (name, domain, description, etc.) on the primary method and tag
    companion methods with just ``@capability("<capability_id>")``.
    """
    clean_id = capability_id.strip()
    if not clean_id or "." not in clean_id:
        raise ValueError(
            f"Invalid capability ID '{capability_id}'. Expected '<domain>.<action>' format."
        )

    is_primary = any(
        (
            name is not None,
            domain is not None,
            description is not None,
            status is not CapabilityStatus.STABLE,
            since is not None,
            deprecated_reason is not None,
            replaced_by is not None,
            bool(required_ui_hooks),
            runtime_note is not None,
            probe is not None,
        )
    )

    meta: Dict[str, Any] = {
        "id": clean_id,
        "is_primary": is_primary,
        "name": name,
        "domain": domain,
        "description": description,
        "status": status,
        "since": since,
        "deprecated_reason": deprecated_reason,
        "replaced_by": replaced_by,
        "required_ui_hooks": tuple(required_ui_hooks),
        "runtime_note": runtime_note,
        "probe": probe,
    }

    def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
        setattr(func, CAPABILITY_ATTR, meta)
        return func

    return decorator


def is_zstd_available() -> bool:
    """Return True if Zstandard decompression is available in the current Python environment."""
    try:
        from compression import zstd  # type: ignore[attr-defined]  # noqa: F401

        return True
    except ImportError:
        pass

    try:
        import zstandard  # noqa: F401

        return True
    except ImportError:
        return False


def probe_zstd_support(_service: Any) -> Tuple[bool, Optional[str]]:
    """Runtime probe checking Zstandard replay decompression support."""
    if is_zstd_available():
        return True, None
    return (
        False,
        "Zstandard (zstd) support is unavailable. Install 'zstandard' or use Python 3.14+ "
        "(bz2, gzip, and uncompressed demos remain supported).",
    )


def probe_dota_installation(service: Any) -> Tuple[bool, Optional[str]]:
    """Runtime probe checking whether a local Dota 2 installation is discoverable."""
    dota_path = service.find_game_installation()
    if dota_path is not None:
        return True, None
    return False, "No local Dota 2 installation was found on this machine."


def probe_dota_launch(service: Any) -> Tuple[bool, Optional[str]]:
    """Runtime probe checking executable availability, permissions, and Linux display."""
    from .game_finder import DotaGameFinder

    ok, reason, _exe = DotaGameFinder.check_launch_support(service.find_game_installation())
    return ok, reason


def probe_console_log(service: Any) -> Tuple[bool, Optional[str]]:
    """Runtime probe checking whether Dota 2's game/dota/console.log exists."""
    dota_path = service.find_game_installation()
    if dota_path is None:
        return False, "No local Dota 2 installation was found on this machine."
    log_path = service.get_console_log_path(dota_path)
    if log_path.is_file():
        return True, None
    return (
        False,
        f"Console log not found at {log_path}. Add '-condebug' to Dota 2 Steam Launch Options.",
    )


def probe_auto_accept_platform(_service: Any) -> Tuple[bool, Optional[str]]:
    """Runtime probe checking whether window focus/input automation is supported on this OS."""
    from .window_control import check_auto_accept_support

    return check_auto_accept_support()


def probe_credential_storage(service: Any) -> Tuple[bool, Optional[str]]:
    """Runtime probe checking whether OS keyring or encrypted vault storage is available."""
    from .credentials import probe_credential_storage as _probe

    return _probe(service)


def _format_signature(func: Callable[..., Any]) -> str:
    """Format a method signature cleanly without the leading 'self' parameter or string quotes."""
    sig = inspect.signature(func)
    params = [p for name, p in sig.parameters.items() if name != "self"]
    formatted_params: List[str] = []
    for p in params:
        if p.kind is inspect.Parameter.VAR_POSITIONAL:
            prefix = "*"
        elif p.kind is inspect.Parameter.VAR_KEYWORD:
            prefix = "**"
        else:
            prefix = ""
        part = f"{prefix}{p.name}"
        if p.annotation is not inspect.Parameter.empty:
            ann = p.annotation if isinstance(p.annotation, str) else inspect.formatannotation(p.annotation)
            part += f": {ann}"
        if p.default is not inspect.Parameter.empty:
            part += f" = {p.default!r}"
        formatted_params.append(part)

    ret = ""
    if sig.return_annotation is not inspect.Signature.empty:
        ret_ann = (
            sig.return_annotation
            if isinstance(sig.return_annotation, str)
            else inspect.formatannotation(sig.return_annotation)
        )
        ret = f" -> {ret_ann}"
    return f"({', '.join(formatted_params)}){ret}"


def _first_doc_line(func: Callable[..., Any]) -> str:
    """Extract the first summary line from a method docstring."""
    doc = inspect.getdoc(func) or ""
    for line in doc.splitlines():
        stripped = line.strip()
        if stripped:
            return stripped
    return ""


def collect_capability_specs(service_cls: Type[Any]) -> Dict[str, CapabilitySpec]:
    """
    Collect and validate all domain-grouped CapabilitySpec entries from a service class.
    Preserves declaration order of primary capabilities and their methods.
    """
    primaries: Dict[str, Dict[str, Any]] = {}
    methods_by_id: Dict[str, List[str]] = {}

    for attr_name, attr_value in service_cls.__dict__.items():
        if attr_name.startswith("_"):
            continue
        meta = getattr(attr_value, CAPABILITY_ATTR, None)
        if not meta:
            continue

        cap_id = meta["id"]
        methods_by_id.setdefault(cap_id, []).append(attr_name)

        if meta["is_primary"]:
            if cap_id in primaries:
                raise ValueError(
                    f"Capability '{cap_id}' defines metadata on multiple methods "
                    f"('{primaries[cap_id]['primary_method']}' and '{attr_name}')."
                )
            primaries[cap_id] = {**meta, "primary_method": attr_name}

    missing_primary = [cid for cid in methods_by_id if cid not in primaries]
    if missing_primary:
        raise ValueError(
            "Capabilities missing primary metadata (name/domain/description): "
            + ", ".join(sorted(missing_primary))
        )

    specs: Dict[str, CapabilitySpec] = {}
    for cap_id, meta in primaries.items():
        name = meta["name"]
        domain = meta["domain"]
        description = meta["description"]
        if not name or not domain or not description:
            raise ValueError(
                f"Capability '{cap_id}' requires non-empty name, domain, and description."
            )

        specs[cap_id] = CapabilitySpec(
            id=cap_id,
            name=name,
            domain=domain,
            description=description,
            methods=tuple(methods_by_id[cap_id]),
            status=meta["status"],
            since=meta["since"],
            deprecated_reason=meta["deprecated_reason"],
            replaced_by=meta["replaced_by"],
            required_ui_hooks=meta["required_ui_hooks"],
            runtime_note=meta["runtime_note"],
            probe=meta["probe"],
        )

    return specs


def resolve_capabilities(
    service: Any,
    check_runtime: bool = False,
) -> List[CapabilityInfo]:
    """
    Build resolved CapabilityInfo entries for a live service instance.
    When check_runtime=True, executes attached runtime probes (no network calls).
    """
    service_cls = service if inspect.isclass(service) else type(service)
    specs = collect_capability_specs(service_cls)
    resolved: List[CapabilityInfo] = []

    for spec in specs.values():
        method_infos: List[CapabilityMethodInfo] = []
        for method_name in spec.methods:
            func = service_cls.__dict__[method_name]
            method_infos.append(
                CapabilityMethodInfo(
                    name=method_name,
                    signature=_format_signature(func),
                    summary=_first_doc_line(func),
                )
            )

        available: Optional[bool] = None
        unavailable_reason: Optional[str] = None
        if check_runtime and not inspect.isclass(service):
            if spec.probe is not None:
                try:
                    available, unavailable_reason = spec.probe(service)
                except Exception as exc:
                    available = False
                    unavailable_reason = f"Probe failed: {exc}"
            else:
                available = True

        resolved.append(
            CapabilityInfo(
                id=spec.id,
                name=spec.name,
                domain=spec.domain,
                description=spec.description,
                methods=method_infos,
                status=spec.status,
                since=spec.since,
                deprecated_reason=spec.deprecated_reason,
                replaced_by=spec.replaced_by,
                required_ui_hooks=spec.required_ui_hooks,
                runtime_note=spec.runtime_note,
                has_probe=spec.has_probe,
                available=available,
                unavailable_reason=unavailable_reason,
            )
        )

    return resolved


def build_runtime_environment(service: Any) -> Dict[str, Any]:
    """Build lightweight environment diagnostics for JSON manifests and automation."""
    api = getattr(service, "api", None)
    has_api_key = bool(getattr(api, "api_key", None))
    dota_found = False
    find_install = getattr(service, "find_game_installation", None)
    if callable(find_install):
        try:
            dota_found = find_install() is not None
        except Exception:
            dota_found = False

    keyring_available = False
    has_stratz_api_key = False
    credentials_vault_exists = False
    creds = getattr(service, "credentials", None)
    if creds is not None:
        try:
            diag = creds.storage_diagnostics()
            keyring_available = bool(diag.get("keyring_available"))
            credentials_vault_exists = bool(diag.get("vault_exists"))
            has_stratz_api_key = creds.resolve_source("stratz_api_key") != "none"
        except Exception:
            pass

    return {
        "python_version": platform.python_version(),
        "platform": sys.platform,
        "api_provider": getattr(service, "provider_id", getattr(api, "provider_id", "opendota")),
        "has_api_key": has_api_key,
        "has_stratz_api_key": has_stratz_api_key,
        "keyring_available": keyring_available,
        "credentials_vault_exists": credentials_vault_exists,
        "zstd_available": is_zstd_available(),
        "dota_installation_found": dota_found,
    }


def export_manifest(service: Any, check_runtime: bool = False) -> Dict[str, Any]:
    """Export a JSON-serializable capability manifest for external frontends and automation."""
    caps = resolve_capabilities(service, check_runtime=check_runtime)
    manifest: Dict[str, Any] = {
        "schema_version": 1,
        "capabilities": [cap.to_dict() for cap in caps],
    }
    if check_runtime and not inspect.isclass(service):
        manifest["environment"] = build_runtime_environment(service)
    return manifest


def verify_ui_hooks(
    ui_target: Type[Any],
    capability_ids: Iterable[str],
    specs: Dict[str, CapabilitySpec],
) -> List[str]:
    """
    Verify that a BaseUI subclass actually overrides all hooks required by the
    declared capabilities rather than inheriting BaseUI's silent no-op defaults.

    Returns a list of error strings (empty if valid).
    """
    if not (inspect.isclass(ui_target) and issubclass(ui_target, BaseUI)):
        return []

    errors: List[str] = []
    for cap_id in capability_ids:
        spec = specs.get(cap_id)
        if spec is None:
            continue
        for hook_name in spec.required_ui_hooks:
            base_attr = getattr(BaseUI, hook_name, None)
            impl_attr = getattr(ui_target, hook_name, None)
            if impl_attr is None:
                errors.append(
                    f"Capability '{cap_id}' requires UI hook '{hook_name}', which is missing on {ui_target.__name__}."
                )
            elif base_attr is not None and impl_attr is base_attr:
                errors.append(
                    f"Capability '{cap_id}' requires UI hook '{hook_name}', "
                    f"but {ui_target.__name__} inherits BaseUI's default no-op implementation."
                )
    return errors
