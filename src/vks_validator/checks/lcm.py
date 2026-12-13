"""LCM: lifecycle and upgrade readiness."""

from __future__ import annotations

import re

from ..errors import NotFound, SkipCheck
from ..helpers import hours_since, matrix_rows, mem_bytes, name_of, version_listed
from ..model import Outcome, dig, failed, judge, passed, warn
from ..registry import check
from ..runner import Context, parse_version
from .reg import missing_images
from .sup import release_versions


def _target(ctx: Context) -> tuple[int, int, int]:
    target = parse_version(ctx.cfg.lifecycle.target_kubernetes_version or "")
    if target is None:
        raise SkipCheck("lifecycle.target_kubernetes_version is not a version.")
    return target


def _current(ctx: Context) -> tuple[int, int, int]:
    current = parse_version(ctx.discovery.versions.get(f"cluster/{ctx.cl.name}", ""))
    if current is None:
        raise SkipCheck("The cluster's current version is unknown.")
    return current


@check("LCM-01")
def upgrade_path(ctx: Context) -> Outcome:
    target, current = _target(ctx), _current(ctx)
    text = f"{'.'.join(map(str, current))} -> {'.'.join(map(str, target))}"
    problems: list[str] = []
    if target < current:
        problems.append(f"{text}: target is older than the current version")
    elif target[0] != current[0] or target[1] - current[1] > 1:
        problems.append(f"{text}: skips a minor version")
    if not release_versions(ctx).get(target):
        problems.append(f"Kubernetes {'.'.join(map(str, target))} has no ready release on the Supervisor")
    return judge(problems, f"Upgrade path {text} is valid and the release is available", "{n} upgrade path finding(s)")


@check("LCM-02")
def rolling_update_headroom(ctx: Context) -> Outcome:
    largest = max((mem_bytes(dig(n, "status.capacity.memory", 0)) for n in ctx.k8s.items("/api/v1/nodes")), default=0)
    need_mb = largest / 2**20
    clusters = ctx.vc.items("vim:clusters")
    free = max(((c["mem_capacity_mb"] - c["mem_demand_mb"], c["name"]) for c in clusters), default=(0, "?"))
    notes = ["IP address headroom for the surge node: see NSX-08 and AVI-08."]
    if free[0] < need_mb:
        return failed(f"Largest node needs {need_mb:.0f} MB; most free memory is {free[0]:.0f} MB on {free[1]}", notes)
    return passed(f"Surge node of {need_mb:.0f} MB fits ({free[0]:.0f} MB free on {free[1]})", notes)


@check("LCM-03")
def drain_blockers(ctx: Context) -> Outcome:
    problems = [f"PDB {name_of(p)}: 0 disruptions allowed"
                for p in ctx.k8s.items("/apis/policy/v1/poddisruptionbudgets")
                if int(dig(p, "status.disruptionsAllowed", 1)) == 0 and int(dig(p, "status.expectedPods", 0)) > 0]
    for pod in ctx.k8s.items("/api/v1/pods"):
        if not dig(pod, "metadata.ownerReferences") and dig(pod, "status.phase") == "Running" \
                and "kubernetes.io/config.mirror" not in (dig(pod, "metadata.annotations", {}) or {}):
            problems.append(f"pod {name_of(pod)}: bare pod, lost on drain")
    warnings = [f"deployment {name_of(d)}: single replica, short outage on drain"
                for d in ctx.k8s.items("/apis/apps/v1/deployments")
                if int(dig(d, "spec.replicas", 1)) == 1 and not str(dig(d, "metadata.namespace", "")).startswith("kube-")][:40]
    return judge(problems, "No PodDisruptionBudget or bare pod blocks a drain", "{n} drain blocker(s)", warnings=warnings)


@check("LCM-04")
def deprecated_apis(ctx: Context) -> Outcome:
    target = _target(ctx)
    pattern = re.compile(r'^apiserver_requested_deprecated_apis\{(.*)\}\s+1')
    problems: list[str] = []
    notes: list[str] = []
    for line in ctx.k8s.text("/metrics").splitlines():
        match = pattern.match(line)
        if not match:
            continue
        labels = dict(re.findall(r'(\w+)="([^"]*)"', match.group(1)))
        removed = parse_version(labels.get("removed_release", ""))
        api = f"{labels.get('group') or 'core'}/{labels.get('version')} {labels.get('resource')}"
        if removed and removed[:2] <= target[:2]:
            problems.append(f"{api}: requested recently, removed in {labels.get('removed_release')}")
        else:
            notes.append(f"{api}: deprecated, removed in {labels.get('removed_release') or 'a later release'}")
    notes.append("The metric covers requests since the API server last started.")
    return judge(
        sorted(set(problems)),
        "No requested API is removed in the target version", "{n} API(s) in use are removed in the target",
        notes=notes,
    )


@check("LCM-05")
def addon_compatibility(ctx: Context) -> Outcome:
    rows, note = matrix_rows(ctx)
    text = ".".join(map(str, _target(ctx)))
    if any(version_listed(text, row.get("kubernetes", [])) for row in rows):
        if f"{_target(ctx)[0]}.{_target(ctx)[1]}" not in ctx.matrix.get("kubernetes_addons", {}):
            return warn(f"Kubernetes {text} is listed, but the matrix has no add-on row for it", [note])
        return passed(f"Kubernetes {text} and its add-ons are listed", [note])
    return failed(f"Target Kubernetes {text} is not in the compatibility matrix", [note])


@check("LCM-06")
def target_images_present(ctx: Context) -> Outcome:
    missing, total = missing_images(ctx)
    return judge(missing, f"All {total} required image(s) present", "{n} of " + str(total) + " required image(s) missing",
                 notes=["Uses the same list as REG-05; list the target release images there."])


@check("LCM-07")
def recent_backup(ctx: Context) -> Outcome:
    rpo = float(ctx.t("backup_rpo_hours"))
    try:
        backups = ctx.k8s.items(ctx.path("velero_backups"))
    except NotFound:
        return warn("Velero is not installed in this cluster", ["Confirm by hand that another backup covers this cluster."])
    ages = [age for b in backups if dig(b, "status.phase") == "Completed"
            for age in [hours_since(dig(b, "status.completionTimestamp"), ctx.now)] if age is not None]
    if not ages:
        return failed("No completed Velero backup exists", expected=f"A completed backup within {rpo:g} h")
    newest = min(ages)
    return judge([f"newest completed backup is {newest:g} h old"] if newest > rpo else [],
                 f"Newest completed backup is {newest:g} h old", "Backup older than the RPO",
                 expected=f"A completed backup within {rpo:g} h")


@check("LCM-08")
def admission_webhooks(ctx: Context) -> Outcome:
    problems: list[str] = []
    checked = 0
    for kind in ("validatingwebhookconfigurations", "mutatingwebhookconfigurations"):
        for config in ctx.k8s.items(f"/apis/admissionregistration.k8s.io/v1/{kind}"):
            for hook in config.get("webhooks", []):
                service = dig(hook, "clientConfig.service")
                if hook.get("failurePolicy", "Fail") != "Fail" or not service:
                    continue
                checked += 1
                path = f"/api/v1/namespaces/{service['namespace']}/endpoints/{service['name']}"
                try:
                    ready = any(subset.get("addresses") for subset in ctx.k8s.get(path).get("subsets") or [])
                except NotFound:
                    ready = False
                if not ready:
                    problems.append(f"{dig(config, 'metadata.name')}/{hook.get('name')}: failurePolicy Fail, "
                                    f"service {service['namespace']}/{service['name']} has no ready endpoint")
    return judge(problems, f"{checked} fail-closed webhook(s) have a healthy backend", "{n} fail-closed webhook(s) without a backend")
