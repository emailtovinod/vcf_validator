"""STO: read-only part of storage and CSI."""

from __future__ import annotations

from ..helpers import name_of, workload_ready
from ..model import Outcome, dig, judge
from ..registry import check
from ..runner import Context
from .add import find_workloads

DEFAULT = "storageclass.kubernetes.io/is-default-class"


@check("STO-01")
def storage_policies(ctx: Context) -> Outcome:
    classes = ctx.k8s.items("/apis/storage.k8s.io/v1/storageclasses")
    defaults = [dig(c, "metadata.name") for c in classes if (dig(c, "metadata.annotations", {}) or {}).get(DEFAULT) == "true"]
    problems: list[str] = []
    if not classes:
        problems.append("no StorageClass")
    elif len(defaults) != 1:
        problems.append(f"{len(defaults)} default StorageClass(es): {', '.join(map(str, defaults)) or 'none'}")
    notes = [f"{dig(c, 'metadata.name')} ({c.get('provisioner')})" for c in classes]
    return judge(problems, f"{len(classes)} StorageClass(es), default {defaults[0] if defaults else '-'}",
                 "{n} storage class finding(s)", notes=notes)


@check("STO-02")
def csi_components(ctx: Context) -> Outcome:
    problems: list[str] = []
    notes: list[str] = []
    for name in ("CSI controller", "CSI node"):
        spec = next(s for s in ctx.components["core_addons"] if s["name"] == name)
        found = find_workloads(ctx, spec)
        if not found:
            problems.append(f"{name}: not found in {spec['namespace']}")
        for obj in found:
            ready, desired = workload_ready(obj, spec["kind"])
            line = f"{name}: {ready}/{desired} ready"
            (problems if ready < desired or desired == 0 else notes).append(line)
    return judge(problems, "CSI controller and node pods ready", "{n} CSI finding(s)", notes=notes)


@check("STO-08")
def orphans_and_quota(ctx: Context) -> Outcome:
    volumes = ctx.k8s.items("/api/v1/persistentvolumes")
    claims = ctx.k8s.items("/api/v1/persistentvolumeclaims")
    problems = [f"PV {dig(v, 'metadata.name')}: {dig(v, 'status.phase')}" for v in volumes
                if dig(v, "status.phase") in ("Released", "Failed")]
    problems += [f"PVC {name_of(c)}: {dig(c, 'status.phase')}" for c in claims if dig(c, "status.phase") in ("Pending", "Lost")]
    notes = ["Stale CNS volumes in vCenter and namespace storage quota are not read by this release: use the manual step."]
    return judge(problems, f"{len(volumes)} PV(s) and {len(claims)} PVC(s), none orphaned or pending", "{n} volume finding(s)", notes=notes)
