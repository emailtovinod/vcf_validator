"""Check catalogue and registry.

``data/catalogue.yaml`` describes all checks. A check becomes *implemented* when a function
decorated with ``@check("ID")`` exists in any module under ``vks_validator.checks``; modules are
discovered automatically, so adding a check never requires editing a central list.
"""

from __future__ import annotations

import importlib
import pkgutil
from collections.abc import Callable
from functools import lru_cache
from typing import TYPE_CHECKING

import yaml

from .config import data_text
from .errors import ConfigError
from .model import CheckMeta, Mode, Outcome, Scope, Severity, Tier

if TYPE_CHECKING:
    from .runner import Context

CheckFn = Callable[["Context"], Outcome]

DOMAINS: dict[str, str] = {
    "INF": "Infrastructure foundation", "SUP": "Supervisor", "CP": "VKS cluster control plane",
    "NODE": "Worker nodes", "ADD": "Add-ons and packages", "REG": "Registry and image supply",
    "NET": "Pod and cluster networking", "NSX": "NSX", "AVI": "Avi load balancer",
    "STO": "Storage and CSI", "FUN": "Functional tests", "RES": "Resiliency tests",
    "SEC": "Security and compliance", "OBS": "Observability", "LCM": "Lifecycle and upgrade readiness",
    "PERF": "Performance baseline", "DRF": "Drift", "SYN": "Synthetic probes",
    "OPS": "Operational readiness", "PHY": "Physical layer",
}

_IMPLEMENTATIONS: dict[str, CheckFn] = {}
NOT_IMPLEMENTED = "Not implemented in this release; run this test by hand if your SLO tier requires it."


@lru_cache(maxsize=1)
def catalogue() -> dict[str, CheckMeta]:
    """All catalogue entries by ID, in catalogue order."""
    raw = yaml.safe_load(data_text("catalogue.yaml"))
    defaults = raw.get("defaults", {})
    entries: dict[str, CheckMeta] = {}
    for item in raw["checks"]:
        cid = item["id"]
        prefix = cid.split("-")[0]
        if prefix not in DOMAINS:
            raise ConfigError(f"Catalogue entry {cid} has an unknown domain prefix.")
        merged = {**defaults.get(prefix, {}), **item}
        try:
            entries[cid] = CheckMeta(
                id=cid, domain=prefix, title=merged["title"], tier=Tier(merged.get("tier", "T0")),
                severity=Severity(merged.get("severity", "major")), mode=Mode(merged.get("mode", "automated")),
                scope=Scope(merged.get("scope", "cluster")), expected=merged["expected"],
                requires=tuple(merged.get("requires", ())), remediation=merged.get("remediation", ""),
                reference=merged.get("reference", ""), verify=merged.get("verify", ""),
                skip_reason=merged.get("skip_reason", ""),
            )
        except (KeyError, ValueError) as exc:
            raise ConfigError(f"Catalogue entry {cid} is invalid: {exc}.") from exc
    return entries


def check(check_id: str) -> Callable[[CheckFn], CheckFn]:
    """Register the decorated function as the implementation of one catalogue ID."""

    def decorator(fn: CheckFn) -> CheckFn:
        if check_id not in catalogue():
            raise ConfigError(f"@check('{check_id}'): no such ID in data/catalogue.yaml.")
        if check_id in _IMPLEMENTATIONS and _IMPLEMENTATIONS[check_id].__module__ != fn.__module__:
            raise ConfigError(f"Check {check_id} is implemented twice.")
        _IMPLEMENTATIONS[check_id] = fn
        return fn

    return decorator


def implementations() -> dict[str, CheckFn]:
    """Import every module under ``vks_validator.checks`` once and return the registered functions."""
    from . import checks

    for module in pkgutil.iter_modules(checks.__path__):
        importlib.import_module(f"{checks.__name__}.{module.name}")
    return _IMPLEMENTATIONS
