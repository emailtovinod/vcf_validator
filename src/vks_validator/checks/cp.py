"""CP: VKS cluster control plane."""

from __future__ import annotations

import time
from collections import Counter
from urllib.parse import urlparse

from ..helpers import (
    condition,
    hours_since,
    matrix_rows,
    name_of,
    restarts,
    role_of,
    tls_findings,
    version_listed,
)
from ..model import JSON, Outcome, dig, judge
from ..registry import check
from ..runner import Context, parse_version


def owned(ctx: Context, kind: str) -> list[JSON]:
    """Cluster API objects of one kind that belong to the cluster under test (read from the Supervisor)."""
    label = ctx.components["cluster_name_label"]
    items = ctx.sup.items(ctx.path(kind, namespace=ctx.cl.namespace))
    return [i for i in items if dig(i, "spec.clusterName") == ctx.cl.name
            or (dig(i, "metadata.labels", {}) or {}).get(label) == ctx.cl.name]


def cluster_object(ctx: Context) -> JSON:
    return dict(ctx.sup.get(ctx.path("cluster", namespace=ctx.cl.namespace, name=ctx.cl.name)))


@check("CP-01")
def cluster_object_status(ctx: Context) -> Outcome:
    problems: list[str] = []
    notes: list[str] = []
    ok, message = condition(cluster_object(ctx))
    (notes if ok else problems).append(f"Cluster {ctx.cl.name}: " + ("Ready" if ok else f"not Ready ({message})"))
    for kind in ("kubeadmcontrolplanes", "machinedeployments"):
        for obj in owned(ctx, kind):
            desired = int(dig(obj, "spec.replicas", 0))
            ready = int(dig(obj, "status.readyReplicas", 0))
            line = f"{kind[:-1]} {dig(obj, 'metadata.name')}: {ready}/{desired} ready"
            (problems if ready != desired or desired == 0 else notes).append(line)
    return judge(problems, "Cluster, control plane and node pools Ready", "{n} Cluster API object(s) not ready", notes=notes)


@check("CP-02")
def api_server(ctx: Context) -> Outcome:
    limit = int(ctx.t("api_p99_max_ms"))
    verbose = ctx.k8s.text("/readyz?verbose")
    problems = [line.strip() for line in verbose.splitlines() if line.startswith("[-]")]
    samples = []
    for _ in range(20):
        started = time.monotonic()
        ctx.k8s.text("/readyz")
        samples.append((time.monotonic() - started) * 1000)
    samples.sort()
    p99 = round(samples[min(len(samples) - 1, int(len(samples) * 0.99))])
    if p99 > limit:
        problems.append(f"p99 latency of /readyz is {p99} ms")
    passing = sum(1 for line in verbose.splitlines() if line.startswith("[+]"))
    return judge(problems, f"{passing} readiness checks ok; p99 {p99} ms over 20 calls", "{n} API server finding(s)",
                 expected=f"All /readyz checks ok; p99 at most {limit} ms")


@check("CP-03")
def etcd(ctx: Context) -> Outcome:
    pods = ctx.k8s.items("/api/v1/namespaces/kube-system/pods", {"labelSelector": "component=etcd"})
    pods = [p for p in pods if (dig(p, "metadata.labels", {}) or {}).get("component") == "etcd"]
    problems = [f"etcd pod {name_of(p)}: not Ready" for p in pods if not condition(p)[0]]
    if len(pods) % 2 == 0:
        problems.append(f"{len(pods)} etcd member(s): an even number cannot keep quorum through one failure")
    health = ctx.k8s.text("/readyz/etcd").strip()
    if health != "ok":
        problems.append(f"API server reports etcd: {health[:80]}")
    notes = ["Database size and alarms are not readable through the API: use the manual step."]
    return judge(problems, f"{len(pods)} etcd member(s) Ready; API server reports etcd ok", "{n} etcd finding(s)", notes=notes)


@check("CP-04")
def scheduler_and_controller_manager(ctx: Context) -> Outcome:
    limit = int(ctx.t("controller_restart_max"))
    problems: list[str] = []
    notes: list[str] = []
    leases = {dig(lease, "metadata.name"): lease
              for lease in ctx.k8s.items("/apis/coordination.k8s.io/v1/namespaces/kube-system/leases")}
    for name in ("kube-scheduler", "kube-controller-manager"):
        lease = leases.get(name)
        holder = dig(lease or {}, "spec.holderIdentity")
        age = hours_since(dig(lease or {}, "spec.renewTime"), ctx.now)
        if not holder:
            problems.append(f"{name}: no leader")
        elif age is not None and age * 3600 > 120:
            problems.append(f"{name}: leader lease not renewed for {age * 60:.0f} min")
        else:
            notes.append(f"{name}: leader {holder}")
    for pod in ctx.k8s.items("/api/v1/namespaces/kube-system/pods"):
        component = (dig(pod, "metadata.labels", {}) or {}).get("component")
        if component in ("kube-scheduler", "kube-controller-manager") and restarts(pod) > limit:
            problems.append(f"pod {name_of(pod)}: {restarts(pod)} restarts")
    return judge(problems, "One leader each; restarts within limit", "{n} scheduler/controller-manager finding(s)", notes=notes,
                 expected=f"One current leader each; at most {limit} restarts")


@check("CP-05")
def control_plane_layout(ctx: Context) -> Outcome:
    minimum = int(ctx.t("min_control_plane_nodes"))
    nodes = [n for n in ctx.k8s.items("/api/v1/nodes") if role_of(n) == "control-plane"]
    problems: list[str] = []
    notes: list[str] = []
    if len(nodes) < minimum:
        problems.append(f"{len(nodes)} control plane node(s), SLO tier needs {minimum}")
    zones = Counter((dig(n, "metadata.labels", {}) or {}).get("topology.kubernetes.io/zone", "") for n in nodes)
    zones.pop("", None)
    if len(zones) > 1 and max(zones.values()) > 1 and len(nodes) <= len(zones):
        problems.append("control plane nodes share a zone although more zones exist")
    if ctx.has("vcenter") and len(nodes) > 1:
        names = {dig(n, "metadata.name") for n in nodes}
        hosts = Counter(vm["host"] for vm in ctx.vc.items("vim:vms") if vm["name"] in names)
        problems += [f"ESXi host {h} runs {c} control plane nodes" for h, c in hosts.items() if c > 1]
        notes.append(f"control plane VMs on {len(hosts)} host(s)")
    else:
        notes.append("host placement not checked (vCenter not configured or single node)")
    return judge(problems, f"{len(nodes)} control plane node(s), spread ok", "{n} control plane layout finding(s)", notes=notes,
                 expected=f"At least {minimum} control plane node(s), on different hosts or zones")


@check("CP-06")
def kubernetes_version(ctx: Context) -> Outcome:
    rows, note = matrix_rows(ctx)
    problems, notes = [], [note]
    control = [parse_version(str(dig(k, "spec.version", ""))) for k in owned(ctx, "kubeadmcontrolplanes")]
    cp_version = control[0] if control and control[0] else parse_version(ctx.discovery.versions.get(f"cluster/{ctx.cl.name}", ""))
    if cp_version is None:
        return judge(["control plane version could not be read"], "", "Version unknown")
    text = ".".join(map(str, cp_version))
    if not any(version_listed(text, row.get("kubernetes", [])) for row in rows):
        problems.append(f"Kubernetes {text} is not in the compatibility matrix")
    for md in owned(ctx, "machinedeployments"):
        worker = parse_version(str(dig(md, "spec.template.spec.version", "")))
        if worker is None:
            continue
        label = f"node pool {dig(md, 'metadata.name')} at {'.'.join(map(str, worker))}"
        if worker > cp_version:
            problems.append(f"{label} is newer than the control plane {text}")
        elif cp_version[1] - worker[1] > 1 and worker[0] == cp_version[0]:
            problems.append(f"{label} is more than one minor behind the control plane {text}")
        else:
            notes.append(label)
    return judge(problems, f"Control plane {text}; node pools within skew", "{n} version finding(s)", notes=notes)


@check("CP-07")
def certificates(ctx: Context) -> Outcome:
    problems: list[str] = []
    notes: list[str] = []
    parsed = urlparse(ctx.k8s.base_url)
    tls_findings(ctx, "API server", parsed.hostname or "", parsed.port or 443, None, problems, notes)
    problems = [p for p in problems if "not trusted" not in p]
    notes.append("Kubelet certificate rotation is a node setting: use the manual step.")
    return judge(problems, "API server certificate valid", "{n} certificate finding(s)", notes=notes,
                 expected=f"API server certificate valid more than {ctx.t('cert_min_days')} days")


@check("CP-08")
def authentication_and_admission(ctx: Context) -> Outcome:
    problems: list[str] = []
    notes: list[str] = []
    status = ctx.k8s.anonymous_status("/api/v1/namespaces")
    (notes if status in (401, 403) else problems).append(f"anonymous GET /api/v1/namespaces returned HTTP {status}")
    harmless = {"system:public-info-viewer", "system:discovery", "system:basic-user"}
    for binding in ctx.k8s.items("/apis/rbac.authorization.k8s.io/v1/clusterrolebindings"):
        for subject in binding.get("subjects") or []:
            if subject.get("name") in ("system:anonymous", "system:unauthenticated") and dig(binding, "roleRef.name") not in harmless:
                problems.append(f"binding {dig(binding, 'metadata.name')} grants {dig(binding, 'roleRef.name')} to {subject.get('name')}")
    notes.append("OIDC and admission plugin flags are not visible through the API: use the manual step.")
    return judge(problems, "Anonymous access rejected; no rights for unauthenticated users", "{n} authentication finding(s)", notes=notes)
