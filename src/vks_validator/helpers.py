"""Small functions shared by the checks."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from .model import JSON, dig

if TYPE_CHECKING:
    from .runner import Context

_CPU = re.compile(r"^(\d+(?:\.\d+)?)(m|n|u)?$")
_MEM_UNITS = {"Ki": 2**10, "Mi": 2**20, "Gi": 2**30, "Ti": 2**40, "k": 10**3, "M": 10**6, "G": 10**9, "T": 10**12, "": 1}


def cpu_millis(quantity: Any) -> float:
    """Kubernetes CPU quantity in millicores ('250m', '2', '1500000n')."""
    match = _CPU.match(str(quantity or "0"))
    if not match:
        return 0.0
    value, unit = float(match.group(1)), match.group(2)
    return value * {None: 1000.0, "m": 1.0, "u": 1e-3, "n": 1e-6}[unit]


def mem_bytes(quantity: Any) -> float:
    """Kubernetes memory quantity in bytes ('128Mi', '2Gi', '1000000')."""
    match = re.match(r"^(\d+(?:\.\d+)?)([A-Za-z]*)$", str(quantity or "0"))
    if not match or match.group(2) not in _MEM_UNITS:
        return 0.0
    return float(match.group(1)) * _MEM_UNITS[match.group(2)]


def pct(part: float, whole: float) -> float:
    return round(100.0 * part / whole, 1) if whole else 0.0


def parse_time(value: Any) -> datetime | None:
    """ISO 8601 text, or epoch seconds / milliseconds, to an aware datetime."""
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value / 1000 if value > 1e11 else value, UTC)
    text = str(value).strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        try:
            parsed = datetime.fromisoformat(text.replace(" ", "T", 1))
        except ValueError:
            return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def days_until(value: Any, now: datetime) -> int | None:
    when = parse_time(value)
    return (when - now).days if when else None


def hours_since(value: Any, now: datetime) -> float | None:
    when = parse_time(value)
    return round((now - when).total_seconds() / 3600, 1) if when else None


def condition(obj: JSON, kind: str = "Ready") -> tuple[bool, str]:
    """(is True, message) for one status condition of a Kubernetes object."""
    for cond in dig(obj, "status.conditions", []) or []:
        if cond.get("type") == kind:
            return cond.get("status") == "True", str(cond.get("message") or cond.get("reason") or "")
    return False, f"condition {kind} not reported"


def name_of(obj: JSON) -> str:
    ns = dig(obj, "metadata.namespace")
    return f"{ns}/{dig(obj, 'metadata.name', '?')}" if ns else str(dig(obj, "metadata.name", "?"))


def is_system_ns(ctx: Context, namespace: str) -> bool:
    return any(re.search(p, namespace) for p in ctx.components["system_namespaces"])


def restarts(pod: JSON) -> int:
    return sum(int(c.get("restartCount", 0)) for c in dig(pod, "status.containerStatuses", []) or [])


def pod_problems(pods: list[JSON], restart_max: int) -> list[str]:
    """Pods that are Pending, crash-looping, OOM-killed or restarting too often."""
    problems = []
    for pod in pods:
        phase = dig(pod, "status.phase", "")
        if phase == "Succeeded":
            continue
        reasons = []
        if phase in ("Pending", "Failed", "Unknown"):
            reasons.append(phase)
        for status in dig(pod, "status.containerStatuses", []) or []:
            waiting = dig(status, "state.waiting.reason")
            if waiting in ("CrashLoopBackOff", "ImagePullBackOff", "ErrImagePull", "CreateContainerConfigError"):
                reasons.append(str(waiting))
            if dig(status, "lastState.terminated.reason") == "OOMKilled":
                reasons.append("OOMKilled")
        if restarts(pod) > restart_max:
            reasons.append(f"{restarts(pod)} restarts")
        if reasons:
            problems.append(f"pod {name_of(pod)}: {', '.join(dict.fromkeys(reasons))}")
    return problems


def workload_ready(obj: JSON, kind: str) -> tuple[int, int]:
    """(ready, desired) for a Deployment, StatefulSet or DaemonSet."""
    status = obj.get("status", {})
    if kind == "daemonsets":
        return int(status.get("numberReady", 0)), int(status.get("desiredNumberScheduled", 0))
    return int(status.get("readyReplicas", 0)), int(dig(obj, "spec.replicas", 1))


def role_of(node: JSON) -> str:
    labels = dig(node, "metadata.labels", {}) or {}
    return "control-plane" if "node-role.kubernetes.io/control-plane" in labels else "worker"


def images_of(pod: JSON) -> list[str]:
    spec = pod.get("spec", {})
    return [c.get("image", "") for c in (spec.get("containers", []) + spec.get("initContainers", []))]


def image_registry(image: str) -> str:
    """Registry host of an image reference; Docker Hub when the reference has no host."""
    first = image.split("/")[0]
    return first if ("." in first or ":" in first or first == "localhost") and "/" in image else "docker.io"


def image_tag(image: str) -> str:
    """Tag of an image reference, '' when untagged, '@digest' when pinned by digest."""
    if "@" in image:
        return "@digest"
    last = image.rsplit("/", 1)[-1]
    return last.split(":", 1)[1] if ":" in last else ""


def matrix_rows(ctx: Context) -> tuple[list[JSON], str]:
    """Matrix rows and the note that must accompany any result based on them."""
    matrix = ctx.matrix
    note = f"compatibility matrix as of {matrix.get('as_of', '?')}"
    if not matrix.get("authoritative"):
        note += " is SAMPLE DATA, not a Broadcom support statement (see OPS-05)"
    return list(matrix.get("releases", [])), note


def version_listed(version: str, prefixes: list[str]) -> bool:
    bare = version.lstrip("v")
    return any(bare.startswith(str(p).lstrip("v")) for p in prefixes)


def tls_findings(ctx: Context, label: str, host: str, port: int, ca: Any, problems: list[str], notes: list[str]) -> None:
    """Probe one TLS endpoint and add expiry and trust findings."""
    result = ctx.probes.tls(host, port, ca)
    minimum = int(ctx.t("cert_min_days"))
    line = f"{label} {host}:{port}: certificate expires {result['not_after']} ({result['days_left']} days)"
    if result["days_left"] < minimum:
        problems.append(line + f", less than {minimum} days")
    else:
        notes.append(line)
    if not result["verified"]:
        problems.append(f"{label} {host}:{port}: certificate not trusted: {result['verify_error']}")
