"""NODE: worker node health, sizing, uniformity and spread."""

from __future__ import annotations

from collections import Counter, defaultdict

from ..errors import NotFound, SkipCheck
from ..helpers import condition, cpu_millis, mem_bytes, name_of, pct, role_of
from ..model import JSON, Outcome, dig, judge
from ..registry import check
from ..runner import Context
from .cp import owned

PRESSURE = ("DiskPressure", "MemoryPressure", "PIDPressure", "NetworkUnavailable")


def _nodes(ctx: Context) -> list[JSON]:
    return ctx.k8s.items("/api/v1/nodes")


def _pool(ctx: Context, node: JSON) -> str:
    labels = dig(node, "metadata.labels", {}) or {}
    return str(labels.get(ctx.cl.node_pool_label) or role_of(node))


@check("NODE-01")
def readiness(ctx: Context) -> Outcome:
    nodes = _nodes(ctx)
    problems: list[str] = []
    for node in nodes:
        ok, message = condition(node)
        if not ok:
            problems.append(f"node {name_of(node)}: not Ready ({message})")
        problems += [f"node {name_of(node)}: {kind}" for kind in PRESSURE if condition(node, kind)[0]]
    return judge(problems, f"{len(nodes)} node(s) Ready, no pressure", "{n} node condition finding(s)")


@check("NODE-02")
def machine_to_vm_mapping(ctx: Context) -> Outcome:
    machines = owned(ctx, "machines")
    vms = {vm["name"]: vm for vm in ctx.vc.items("vim:vms")} if ctx.has("vcenter") else None
    problems: list[str] = []
    for machine in machines:
        name = dig(machine, "metadata.name")
        if dig(machine, "status.phase") != "Running":
            problems.append(f"machine {name}: phase {dig(machine, 'status.phase')}")
        elif not dig(machine, "spec.providerID") or not dig(machine, "status.nodeRef.name"):
            problems.append(f"machine {name}: no provider ID or node")
        elif vms is not None:
            vm = vms.get(str(name))
            if vm is None:
                problems.append(f"machine {name}: no VM of that name in vCenter")
            elif vm["power_state"] != "poweredOn":
                problems.append(f"machine {name}: VM is {vm['power_state']}")
    nodes = {dig(n, "metadata.name") for n in _nodes(ctx)}
    mapped = {dig(m, "status.nodeRef.name") for m in machines}
    problems += [f"node {n}: no Machine object" for n in sorted(nodes - mapped)]
    notes = [] if vms is not None else ["VM power state not checked (vCenter not configured)"]
    return judge(problems, f"{len(machines)} machine(s) map one to one to nodes and VMs", "{n} mapping finding(s)", notes=notes)


@check("NODE-03")
def sizing(ctx: Context) -> Outcome:
    limit = float(ctx.t("node_request_max_pct"))
    cpu: dict[str, float] = defaultdict(float)
    mem: dict[str, float] = defaultdict(float)
    for pod in ctx.k8s.items("/api/v1/pods"):
        node = dig(pod, "spec.nodeName")
        if not node or dig(pod, "status.phase") in ("Succeeded", "Failed"):
            continue
        for container in dig(pod, "spec.containers", []) or []:
            cpu[node] += cpu_millis(dig(container, "resources.requests.cpu", 0))
            mem[node] += mem_bytes(dig(container, "resources.requests.memory", 0))
    problems: list[str] = []
    notes: list[str] = []
    for node in _nodes(ctx):
        name = str(dig(node, "metadata.name"))
        c = pct(cpu[name], cpu_millis(dig(node, "status.allocatable.cpu", 0)))
        m = pct(mem[name], mem_bytes(dig(node, "status.allocatable.memory", 0)))
        line = f"node {name}: CPU requests {c}%, memory requests {m}% of allocatable"
        (problems if max(c, m) >= limit else notes).append(line)
    return judge(problems, "Requests below the limit on every node", "{n} node(s) above the request limit", notes=notes,
                 expected=f"Requests below {limit:g}% of allocatable")


def _uniform(ctx: Context, fields: dict[str, str], what: str) -> Outcome:
    pools: dict[str, set[tuple[str, ...]]] = defaultdict(set)
    for node in _nodes(ctx):
        pools[_pool(ctx, node)].add(tuple(str(dig(node, path, "?")) for path in fields.values()))
    problems: list[str] = []
    notes: list[str] = []
    for pool, variants in sorted(pools.items()):
        if len(variants) > 1:
            problems.append(f"pool {pool}: {len(variants)} variants: " + " | ".join(", ".join(v) for v in sorted(variants)))
        else:
            notes.append(f"pool {pool}: " + ", ".join(next(iter(variants))))
    return judge(problems, f"{what} uniform in {len(pools)} pool(s)", "{n} pool(s) with drift", notes=notes)


@check("NODE-04")
def os_and_runtime(ctx: Context) -> Outcome:
    return _uniform(ctx, {"os": "status.nodeInfo.osImage", "kernel": "status.nodeInfo.kernelVersion",
                          "runtime": "status.nodeInfo.containerRuntimeVersion"}, "OS image, kernel and runtime")


@check("NODE-05")
def kubelet(ctx: Context) -> Outcome:
    return _uniform(ctx, {"kubelet": "status.nodeInfo.kubeletVersion", "max pods": "status.capacity.pods"},
                    "Kubelet version and pod capacity")


@check("NODE-06")
def resource_use(ctx: Context) -> Outcome:
    cpu_limit, mem_limit = float(ctx.t("node_cpu_max_pct")), float(ctx.t("node_mem_max_pct"))
    try:
        usage = {dig(m, "metadata.name"): m for m in ctx.k8s.items("/apis/metrics.k8s.io/v1beta1/nodes")}
    except NotFound as exc:
        raise SkipCheck("The metrics API is not available (metrics-server missing); see OBS-01.") from exc
    problems: list[str] = []
    notes: list[str] = []
    for node in _nodes(ctx):
        name = dig(node, "metadata.name")
        if name not in usage:
            notes.append(f"node {name}: no metrics")
            continue
        c = pct(cpu_millis(dig(usage[name], "usage.cpu")), cpu_millis(dig(node, "status.allocatable.cpu")))
        m = pct(mem_bytes(dig(usage[name], "usage.memory")), mem_bytes(dig(node, "status.allocatable.memory")))
        line = f"node {name}: CPU {c}%, memory {m}%"
        (problems if c >= cpu_limit or m >= mem_limit else notes).append(line)
    notes.append("Disk, inode and ephemeral storage use are covered by the pressure conditions in NODE-01.")
    return judge(problems, "CPU and memory use below the limits", "{n} node(s) above the limits", notes=notes,
                 expected=f"CPU below {cpu_limit:g}% and memory below {mem_limit:g}%")


@check("NODE-07")
def spread(ctx: Context) -> Outcome:
    limit = float(ctx.t("worker_share_max_pct"))
    workers = [n for n in _nodes(ctx) if role_of(n) == "worker"]
    if len(workers) < 2:
        raise SkipCheck("Fewer than 2 workers: spread does not apply.")
    problems: list[str] = []
    notes: list[str] = []
    zones = Counter((dig(n, "metadata.labels", {}) or {}).get("topology.kubernetes.io/zone", "") for n in workers)
    zones.pop("", None)
    groups = [("zone", zones)] if len(zones) > 1 else []
    if ctx.has("vcenter"):
        names = {dig(n, "metadata.name") for n in workers}
        groups.append(("ESXi host", Counter(vm["host"] for vm in ctx.vc.items("vim:vms") if vm["name"] in names)))
    if not groups:
        raise SkipCheck("Neither zone labels nor vCenter placement are available.")
    for label, counter in groups:
        for key, count in sorted(counter.items()):
            share = pct(count, len(workers))
            line = f"{label} {key}: {count} of {len(workers)} workers ({share}%)"
            (problems if share > limit else notes).append(line)
    return judge(problems, "Workers are spread", "{n} zone(s) or host(s) hold too many workers", notes=notes,
                 expected=f"No zone or host holds more than {limit:g}% of workers")


@check("NODE-09")
def machine_health_check(ctx: Context) -> Outcome:
    checks = owned(ctx, "machinehealthchecks")
    notes = [f"{dig(c, 'metadata.name')}: unhealthy timeout "
             f"{', '.join(str(u.get('timeout')) for u in dig(c, 'spec.unhealthyConditions', []) or [])}" for c in checks]
    return judge([] if checks else ["no MachineHealthCheck targets this cluster"],
                 f"{len(checks)} MachineHealthCheck(s) present", "No MachineHealthCheck", notes=notes)


@check("NODE-10")
def labels_and_taints(ctx: Context) -> Outcome:
    allowed = set(ctx.cl.expected_worker_taints)
    problems: list[str] = []
    notes: list[str] = []
    for node in _nodes(ctx):
        taints = {f"{t.get('key')}:{t.get('effect')}" for t in dig(node, "spec.taints", []) or []}
        name = dig(node, "metadata.name")
        if role_of(node) == "control-plane":
            if "node-role.kubernetes.io/control-plane:NoSchedule" not in taints:
                problems.append(f"control plane node {name}: no control-plane NoSchedule taint")
        else:
            extra = {t for t in taints - allowed if not t.startswith("node.kubernetes.io/")}
            if extra:
                problems.append(f"worker {name}: unexpected taint(s) {', '.join(sorted(extra))}")
            condition_taints = {t for t in taints if t.startswith("node.kubernetes.io/")}
            if condition_taints:
                notes.append(f"worker {name}: condition taint(s) {', '.join(sorted(condition_taints))}")
    return judge(problems, "Taints match the policy", "{n} taint finding(s)", notes=notes)
