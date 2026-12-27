from __future__ import annotations

from dataclasses import dataclass
import inspect
from typing import Any, Callable, Dict, FrozenSet, Iterable, List, Optional, Type, Union

from dotacore.backend.capabilities import (
    CapabilityStatus,
    collect_capability_specs,
    verify_ui_hooks,
)
from dotacore.backend.interfaces import BaseUI
from dotacore.backend.service import DotaCoreService
from dotacore.backend.workflow import WorkflowEngine

# Factory type: either a BaseUI subclass/instance, or an App class/runner callable
UIFactory = Union[Type[BaseUI], BaseUI, Callable[..., Any]]


@dataclass(frozen=True)
class UIRegistration:
    """Metadata describing a registered frontend and its declared backend capabilities."""

    name: str
    target: UIFactory
    capabilities: Optional[FrozenSet[str]] = None
    ui_class: Optional[Type[Any]] = None
    description: str = ""


_REGISTRY: Dict[str, UIFactory] = {}
_META: Dict[str, UIRegistration] = {}


def _resolve_ui_class(target: UIFactory, explicit: Optional[Type[Any]]) -> Optional[Type[Any]]:
    if explicit is not None:
        return explicit
    if isinstance(target, type) and issubclass(target, BaseUI):
        return target
    if isinstance(target, BaseUI):
        return type(target)
    return None


def _resolve_capabilities(
    target: UIFactory,
    explicit: Optional[Iterable[str]],
) -> Optional[FrozenSet[str]]:
    if explicit is not None:
        return frozenset(cap.strip() for cap in explicit if cap.strip())
    attr = getattr(target, "capabilities", None)
    if attr is not None and isinstance(attr, (set, frozenset, list, tuple)):
        return frozenset(str(cap).strip() for cap in attr if str(cap).strip())
    return None


def register_ui(
    name: str,
    target: UIFactory,
    *,
    capabilities: Optional[Iterable[str]] = None,
    ui_class: Optional[Type[Any]] = None,
    description: str = "",
) -> None:
    """
    Register a UI frontend in the plug-and-play registry.

    `target` can be:
    - A subclass or instance of `backend.interfaces.BaseUI`
    - A custom application class with a `.start()` or `.run()` method
    - A callable function that takes `api_key: Optional[str] = None` and launches the UI

    Optional `capabilities` declares which backend capability IDs this frontend supports.
    If omitted, a `capabilities` iterable attribute on `target` is read when present.
    """
    key = name.strip().lower()
    if not key:
        raise ValueError("UI name cannot be empty.")

    resolved_caps = _resolve_capabilities(target, capabilities)
    resolved_ui_cls = _resolve_ui_class(target, ui_class)

    _REGISTRY[key] = target
    _META[key] = UIRegistration(
        name=key,
        target=target,
        capabilities=resolved_caps,
        ui_class=resolved_ui_cls,
        description=description,
    )


def unregister_ui(name: str) -> bool:
    """Remove a UI frontend from the registry."""
    key = name.strip().lower()
    _META.pop(key, None)
    return _REGISTRY.pop(key, None) is not None


def list_uis() -> List[str]:
    """Return a sorted list of registered UI frontend identifiers."""
    return sorted(_REGISTRY.keys())


def get_ui(name: str) -> UIFactory:
    """Retrieve the registered UI factory by name."""
    key = name.strip().lower()
    if key not in _REGISTRY:
        available = ", ".join(list_uis()) or "none"
        raise KeyError(f"UI '{name}' is not registered. Available UIs: {available}")
    return _REGISTRY[key]


def get_ui_metadata(name: str) -> UIRegistration:
    """Retrieve capability and metadata registration details for a UI frontend."""
    key = name.strip().lower()
    if key not in _META:
        available = ", ".join(list_uis()) or "none"
        raise KeyError(f"UI '{name}' is not registered. Available UIs: {available}")
    return _META[key]


def get_ui_capabilities(name: str) -> Optional[FrozenSet[str]]:
    """Return the declared backend capability IDs for a UI, or None if undeclared."""
    return get_ui_metadata(name).capabilities


def validate_frontend_capabilities(
    service_cls: Type[Any] = DotaCoreService,
    ui_names: Optional[Iterable[str]] = None,
) -> Dict[str, List[str]]:
    """
    Validate all (or selected) registered frontends against backend capability specs.
    Checks for unknown capability IDs and missing/no-op required BaseUI hooks.

    Returns a mapping of `{ui_name: [error_messages...]}` containing only failing UIs.
    """
    specs = collect_capability_specs(service_cls)
    names = sorted(_META.keys()) if ui_names is None else [n.strip().lower() for n in ui_names]
    errors_by_ui: Dict[str, List[str]] = {}

    for name in names:
        meta = get_ui_metadata(name)
        if meta.capabilities is None:
            continue

        ui_errors: List[str] = []
        unknown = sorted(cap_id for cap_id in meta.capabilities if cap_id not in specs)
        for cap_id in unknown:
            ui_errors.append(f"Declares unknown backend capability '{cap_id}'.")

        if meta.ui_class is not None:
            known_caps = [cap_id for cap_id in meta.capabilities if cap_id in specs]
            ui_errors.extend(verify_ui_hooks(meta.ui_class, known_caps, specs))

        if ui_errors:
            errors_by_ui[name] = ui_errors

    return errors_by_ui


def get_capability_matrix(
    service_cls: Type[Any] = DotaCoreService,
) -> Dict[str, Dict[str, str]]:
    """
    Build a coverage matrix mapping each capability ID to `{ui_name: status}`.

    Cell values:
    - "supported": frontend declares capability and passes hook verification
    - "missing": backend provides capability, frontend does not declare it
    - "undeclared": frontend did not declare a capability set
    - "deprecated": backend capability is deprecated (still listed for visibility)
    - "invalid": capability ID is unknown to backend, or required UI hooks fail
    """
    specs = collect_capability_specs(service_cls)
    ui_names = list_uis()

    all_cap_ids: List[str] = list(specs.keys())
    for name in ui_names:
        caps = _META[name].capabilities
        if caps is None:
            continue
        for cap_id in sorted(caps):
            if cap_id not in specs and cap_id not in all_cap_ids:
                all_cap_ids.append(cap_id)

    matrix: Dict[str, Dict[str, str]] = {}
    for cap_id in all_cap_ids:
        row: Dict[str, str] = {}
        spec = specs.get(cap_id)
        for name in ui_names:
            meta = _META[name]
            if spec is None:
                row[name] = "invalid" if (meta.capabilities and cap_id in meta.capabilities) else "missing"
                continue
            if meta.capabilities is None:
                row[name] = "undeclared"
                continue
            if cap_id in meta.capabilities:
                hook_errors = (
                    verify_ui_hooks(meta.ui_class, (cap_id,), specs)
                    if meta.ui_class is not None
                    else []
                )
                if hook_errors:
                    row[name] = "invalid"
                elif spec.status is CapabilityStatus.DEPRECATED:
                    row[name] = "deprecated"
                else:
                    row[name] = "supported"
            else:
                row[name] = "deprecated" if spec.status is CapabilityStatus.DEPRECATED else "missing"
        matrix[cap_id] = row

    return matrix


def launch_ui(
    name: str = "cli",
    api_key: Optional[str] = None,
    service: Optional[DotaCoreService] = None,
    **kwargs: Any,
) -> Any:
    """
    Instantiate and launch the requested UI frontend by name.

    If the target is a BaseUI, it will automatically be wrapped in a
    WorkflowEngine and executed.
    """
    target = get_ui(name)

    # 1. If target is a BaseUI class or instance
    if (isinstance(target, type) and issubclass(target, BaseUI)) or isinstance(target, BaseUI):
        ui_instance = target() if isinstance(target, type) else target
        engine = WorkflowEngine(ui=ui_instance, service=service, api_key=api_key, **kwargs)
        return engine.run()

    # 2. If target is a class with start() or run()
    if inspect.isclass(target):
        try:
            instance = target(api_key=api_key, **kwargs)
        except TypeError:
            instance = target(**kwargs)

        if hasattr(instance, "start"):
            return instance.start()
        if hasattr(instance, "run"):
            return instance.run()
        return instance

    # 3. If target is a callable runner function
    if callable(target):
        try:
            return target(api_key=api_key, **kwargs)
        except TypeError:
            return target(**kwargs)

    raise TypeError(f"Invalid UI target registered under '{name}': {type(target)}")


# Auto-register default CLI frontend
from .cli.app import CLIApp
from .cli.ui import TerminalUI

register_ui(
    "cli",
    CLIApp,
    capabilities=CLIApp.capabilities,
    ui_class=TerminalUI,
    description="Non-interactive ANSI command-line interface.",
)
