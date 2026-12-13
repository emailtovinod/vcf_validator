"""ADD: core add-ons, packages, pod health and events."""

from __future__ import annotations

import re

from ..errors import NotFound, SkipCheck
from ..helpers import (
    condition,
    hours_since,
    image_tag,
    images_of,
    matrix_rows,
    name_of,
    pod_problems,
    version_listed,
    workload_ready,
)
from ..model import JSON, Outcome, dig, judge, warn
from ..registry import check
from ..runner import Context, parse_version


def find_workloads(ctx: Context, spec: JSON) -> list[JSON]:
    try:
        items = ctx.k8s.items(f"/apis/apps/v1/namespaces/{spec['namespace']}/{spec['kind']}")
    except NotFound:
        return []
    return [i for i in items if re.search(spec["match"], str(dig(i, "metadata.name", "")))]


@check("ADD-01")
def core_addons(ctx: Context) -> Outcome:
    problems: list[str] = []
    notes: list[str] = []
    for spec in ctx.components["core_addons"]:
        found = find_workloads(ctx, spec)
        if not found:
            (notes if spec.get("optional") else problems).append(f"{spec['name']}: not found in {spec['namespace']}")
            continue
        for obj in found:
            ready, desired = workload_ready(obj, spec["kind"])
            line = f"{spec['name']} ({dig(obj, 'metadata.name')}): {ready}/{desired} ready"
            short = ready < desired or ready < int(spec.get("min_ready", 1))
            (problems if short else notes).append(line + (f", needs {spec['min_ready']}" if ready < int(spec.get("min_ready", 1)) else ""))
    return judge(problems, "All core add-ons running", "{n} core add-on finding(s)", notes=notes)


def _packages(ctx: Context, kind: str) -> list[JSON]:
    try:
        return ctx.k8s.items(ctx.path(kind))
    except NotFound as exc:
        raise SkipCheck("kapp-controller packaging API is not installed in this cluster.") from exc


@check("ADD-02")
def package_installs(ctx: Context) -> Outcome:
    installs = _packages(ctx, "packageinstalls")
    problems = [f"{name_of(p)}: {msg or 'not reconciled'}" for p in installs
                for ok, msg in [condition(p, "ReconcileSucceeded")] if not ok]
    return judge(problems, f"{len(installs)} PackageInstall(s) reconciled", "{n} PackageInstall(s) not reconciled")


@check("ADD-03")
def package_repository(ctx: Context) -> Outcome:
    repos = _packages(ctx, "packagerepositories")
    if not repos:
        return warn("No PackageRepository is configured", ["Standard packages cannot be installed without one."])
    registry = ctx.cfg.registry.host if ctx.cfg.registry else ""
    problems: list[str] = []
    notes: list[str] = []
    for repo in repos:
        image = str(dig(repo, "spec.fetch.imgpkgBundle.image", ""))
        ok, msg = condition(repo, "ReconcileSucceeded")
        if not ok:
            problems.append(f"{name_of(repo)}: {msg or 'not reconciled'}")
        elif not image.startswith(registry):
            problems.append(f"{name_of(repo)}: fetched from {image.split('/')[0]}, not the private registry {registry}")
        else:
            notes.append(f"{name_of(repo)}: {image}")
    return judge(problems, f"{len(repos)} repository(ies) reconciled from {registry}", "{n} repository finding(s)", notes=notes)


@check("ADD-04")
def standard_packages(ctx: Context) -> Outcome:
    required = ctx.cfg.addons.required_packages
    if not required:
        raise SkipCheck("No required package is listed (addons.required_packages).")
    installs = _packages(ctx, "packageinstalls")
    problems: list[str] = []
    notes: list[str] = []
    for wanted in required:
        match = next((p for p in installs if wanted in str(dig(p, "spec.packageRef.refName", "")) + str(dig(p, "metadata.name", ""))), None)
        if match is None:
            problems.append(f"{wanted}: not installed")
        elif not condition(match, "ReconcileSucceeded")[0]:
            problems.append(f"{wanted}: installed but not reconciled")
        else:
            notes.append(f"{wanted}: version {dig(match, 'status.version', '?')}")
    return judge(problems, f"{len(required)} required package(s) installed", "{n} required package(s) missing", notes=notes)


@check("ADD-05")
def cpi_and_csi_versions(ctx: Context) -> Outcome:
    _, note = matrix_rows(ctx)
    version = parse_version(ctx.discovery.versions.get(f"cluster/{ctx.cl.name}", ""))
    minor = f"{version[0]}.{version[1]}" if version else "?"
    expected = ctx.matrix.get("kubernetes_addons", {}).get(minor)
    if expected is None:
        return warn(f"Kubernetes {minor} has no add-on row in the compatibility matrix", [note])
    problems: list[str] = []
    notes = [note]
    for key, component in (("csi", "CSI controller"), ("cloud-provider", "Cloud provider")):
        spec = next(s for s in ctx.components["core_addons"] if s["name"] == component)
        for obj in find_workloads(ctx, spec):
            tag = image_tag(str(dig(obj, "spec.template.spec.containers.0.image", "")))
            line = f"{component}: image tag {tag or '(none)'}"
            (notes if version_listed(tag, expected.get(key, [])) else problems).append(line)
    return judge(
        problems,
        f"CSI and cloud provider images match Kubernetes {minor}", "{n} add-on version(s) outside the matrix",
        notes=notes,
    )


@check("ADD-06")
def pod_health(ctx: Context) -> Outcome:
    pods = ctx.k8s.items("/api/v1/pods")
    problems = pod_problems(pods, int(ctx.t("pod_restart_max")))
    return judge(problems, f"{len(pods)} pod(s), none unhealthy", "{n} unhealthy pod(s)",
                 expected=f"No pod Pending, crash-looping, OOM-killed or above {ctx.t('pod_restart_max')} restarts")


@check("ADD-07")
def warning_events(ctx: Context) -> Outcome:
    window, reasons = float(ctx.t("event_window_hours")), set(ctx.t("critical_event_reasons"))
    events = ctx.k8s.items("/api/v1/events", {"fieldSelector": "type=Warning"})
    recent = [e for e in events if e.get("type") == "Warning"
              and (hours_since(e.get("lastTimestamp") or e.get("eventTime"), ctx.now) or 1e9) <= window]
    critical = [e for e in recent if e.get("reason") in reasons]
    problems = [f"{e.get('reason')} x{e.get('count', 1)}: {dig(e, 'involvedObject.kind')} "
                f"{dig(e, 'involvedObject.namespace', '')}/{dig(e, 'involvedObject.name')}: {str(e.get('message', ''))[:120]}"
                for e in critical[:50]]
    return judge(problems, f"No critical warning event in {window:g} h", "{n} critical warning event(s)",
                 notes=[f"{len(recent)} warning event(s) in the window in total"],
                 expected=f"No event with reason {', '.join(sorted(reasons))} in {window:g} h")


__all__ = ["find_workloads", "images_of"]
