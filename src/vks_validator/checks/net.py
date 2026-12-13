"""NET: read-only part of pod and cluster networking."""

from __future__ import annotations

import ipaddress

from ..errors import SkipCheck
from ..helpers import pct, restarts, workload_ready
from ..model import JSON, Outcome, dig, judge
from ..registry import check
from ..runner import Context
from .add import find_workloads
from .cp import cluster_object


def _spec(ctx: Context, name: str) -> JSON:
    return dict(next(s for s in ctx.components["core_addons"] if s["name"] == name))


@check("NET-01")
def cni_health(ctx: Context) -> Outcome:
    problems: list[str] = []
    notes: list[str] = []
    for name in ("CNI agent", "CNI controller"):
        spec = _spec(ctx, name)
        found = find_workloads(ctx, spec)
        if not found:
            problems.append(f"{name}: not found (looked for {spec['match']} in {spec['namespace']})")
        for obj in found:
            ready, desired = workload_ready(obj, spec["kind"])
            line = f"{name} {dig(obj, 'metadata.name')}: {ready}/{desired} ready"
            (problems if ready < desired or desired == 0 else notes).append(line)
    return judge(problems, "CNI agent ready on every node; controller available", "{n} CNI finding(s)", notes=notes)


@check("NET-02")
def cidr_plan(ctx: Context) -> Outcome:
    minimum = float(ctx.t("pod_cidr_free_min_pct"))
    network = dig(cluster_object(ctx), "spec.clusterNetwork", {}) or {}
    pods = [ipaddress.ip_network(c) for c in dig(network, "pods.cidrBlocks", []) or []]
    services = [ipaddress.ip_network(c) for c in dig(network, "services.cidrBlocks", []) or []]
    if not pods:
        raise SkipCheck("The Cluster object does not state a pod CIDR.")
    infra = [ipaddress.ip_network(c) for c in ctx.cfg.network.infrastructure_cidrs]
    problems: list[str] = []
    notes: list[str] = []
    for label, ranges in (("pod", pods), ("service", services)):
        for cidr in ranges:
            problems += [f"{label} CIDR {cidr} overlaps infrastructure network {other}" for other in infra if cidr.overlaps(other)]
    problems += [f"pod CIDR {p} overlaps service CIDR {s}" for p in pods for s in services if p.overlaps(s)]
    if not infra:
        notes.append("no infrastructure CIDR configured (network.infrastructure_cidrs): overlap not checked")
    allocated = sum(ipaddress.ip_network(c).num_addresses for n in ctx.k8s.items("/api/v1/nodes")
                    for c in (dig(n, "spec.podCIDRs") or ([dig(n, "spec.podCIDR")] if dig(n, "spec.podCIDR") else [])))
    total = sum(p.num_addresses for p in pods)
    if allocated:
        free = round(100 - pct(allocated, total), 1)
        line = f"pod CIDR: {free}% not yet assigned to nodes"
        (problems if free < minimum else notes).append(line)
    else:
        notes.append("nodes carry no podCIDR (CNI-managed IPAM): free share not computed")
    return judge(problems, "No CIDR overlap; pod range has room", "{n} CIDR finding(s)", notes=notes,
                 expected=f"No overlap; at least {minimum:g}% of the pod CIDR free")


@check("NET-04")
def dns(ctx: Context) -> Outcome:
    limit = int(ctx.t("pod_restart_max"))
    spec = _spec(ctx, "CoreDNS")
    found = find_workloads(ctx, spec)
    if not found:
        return judge(["CoreDNS deployment not found"], "", "CoreDNS not found")
    problems: list[str] = []
    notes: list[str] = []
    for obj in found:
        ready, desired = workload_ready(obj, spec["kind"])
        line = f"CoreDNS: {ready}/{desired} ready"
        (problems if ready < max(desired, 2) else notes).append(line + (" (needs 2 for HA)" if ready < 2 else ""))
    for pod in ctx.k8s.items("/api/v1/namespaces/kube-system/pods"):
        if str(dig(pod, "metadata.name", "")).startswith("coredns") and restarts(pod) > limit:
            problems.append(f"pod {dig(pod, 'metadata.name')}: {restarts(pod)} restarts")
    notes.append("Lookup latency and external resolution are measured by the T1 tests.")
    return judge(problems, "CoreDNS available with HA", "{n} DNS finding(s)", notes=notes)


@check("NET-10")
def proxy(ctx: Context) -> Outcome:
    baseline = ctx.cfg.network.proxy
    variables = dig(cluster_object(ctx), "spec.topology.variables", []) or []
    name = ctx.components["cluster_variables"]["proxy"]
    actual = next((v.get("value") or {} for v in variables if v.get("name") == name), None)
    if baseline is None:
        if actual is None:
            raise SkipCheck("No proxy baseline is configured and the cluster uses no proxy.")
        return judge(["the cluster sets a proxy but no baseline is configured (network.proxy)"], "", "Proxy set without a baseline")
    if actual is None:
        return judge([f"baseline expects a proxy but the cluster has no '{name}' variable"], "", "Cluster has no proxy setting")
    problems: list[str] = []
    for key, wanted in (("httpProxy", baseline.http_proxy), ("httpsProxy", baseline.https_proxy)):
        if wanted and actual.get(key) != wanted:
            problems.append(f"{key} is {actual.get(key)}, baseline {wanted}")
    missing = sorted(set(baseline.no_proxy) - set(actual.get("noProxy") or []))
    if missing:
        problems.append(f"noProxy lacks {', '.join(missing)}")
    return judge(problems, "Cluster proxy settings match the baseline", "{n} proxy difference(s)")
