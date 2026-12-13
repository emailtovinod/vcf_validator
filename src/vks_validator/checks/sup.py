"""SUP: Supervisor status, control plane, API, services, releases, namespaces, controllers, zones."""

from __future__ import annotations

import base64
import re
from collections import Counter
from urllib.parse import urlparse

from ..adapters.probes import cert_days_left
from ..errors import SkipCheck
from ..helpers import condition, name_of, pod_problems, restarts, role_of, tls_findings
from ..model import JSON, Outcome, dig, judge
from ..registry import check
from ..runner import Context, parse_version


def _supervisor_id(ctx: Context) -> str:
    cluster = ctx.discovery.topology.get("supervisor_cluster")
    if not cluster:
        raise SkipCheck("vCenter reports no Supervisor for this site.")
    return str(cluster)


def _endpoint(source_url: str) -> tuple[str, int]:
    parsed = urlparse(source_url)
    return parsed.hostname or "", parsed.port or 443


@check("SUP-01")
def config_status(ctx: Context) -> Outcome:
    detail = ctx.vc.get(f"/api/vcenter/namespace-management/clusters/{_supervisor_id(ctx)}")
    config, kube = detail.get("config_status"), detail.get("kubernetes_status")
    problems: list[str] = []
    if config != "RUNNING":
        problems.append(f"config status {config}")
    if kube != "READY":
        problems.append(f"Kubernetes status {kube}")
    for message in (detail.get("messages") or []) + (detail.get("kubernetes_status_messages") or []):
        if message.get("severity") in ("ERROR", "WARNING"):
            problems.append(f"{message.get('severity')}: {dig(message, 'details.default_message', '')}")
    return judge(problems, f"Supervisor config status {config}, Kubernetes status {kube}", "{n} Supervisor status finding(s)")


@check("SUP-02")
def control_plane_vms(ctx: Context) -> Outcome:
    prefix = ctx.components["supervisor_cp_vm_prefix"]
    vms = [vm for vm in ctx.vc.items("vim:vms") if vm["name"].startswith(prefix)]
    problems = [f"{vm['name']}: {vm['power_state']}" for vm in vms if vm["power_state"] != "poweredOn"]
    if len(vms) != 3:
        problems.append(f"{len(vms)} control plane VM(s) found, expected 3")
    hosts = Counter(vm["host"] for vm in vms)
    problems += [f"host {host} runs {count} control plane VMs" for host, count in hosts.items() if count > 1]
    notes = [f"{vm['name']} on {vm['host']}" for vm in vms]
    return judge(
        problems,
        f"{len(vms)} control plane VMs powered on, on {len(hosts)} hosts", "{n} control plane VM finding(s)",
        notes=notes,
    )


@check("SUP-03")
def api_endpoint(ctx: Context) -> Outcome:
    problems: list[str] = []
    notes: list[str] = []
    for path in ("/readyz", "/livez"):
        body = ctx.sup.text(path).strip()
        (notes if body == "ok" else problems).append(f"{path}: {body[:80]}")
    host, port = _endpoint(ctx.sup.base_url)
    tls_findings(ctx, "Supervisor API", host, port, None, problems, notes)
    problems = [p for p in problems if "not trusted" not in p]  # trust comes from the kubeconfig, not the system store
    return judge(problems, "Supervisor API ready and live; certificate valid", "{n} API endpoint finding(s)", notes=notes)


@check("SUP-04")
def nodes_and_system_pods(ctx: Context) -> Outcome:
    nodes = ctx.sup.items("/api/v1/nodes")
    problems = [f"node {name_of(n)}: not Ready ({msg})" for n in nodes for ok, msg in [condition(n)] if not ok]
    pods = [p for p in ctx.sup.items("/api/v1/pods")
            if re.search(r"^(kube-system|vmware-system-.*)$", dig(p, "metadata.namespace", ""))]
    problems += pod_problems(pods, int(ctx.t("pod_restart_max")))
    return judge(problems, f"{len(nodes)} node(s) Ready; {len(pods)} system pods healthy", "{n} node or system pod finding(s)")


@check("SUP-05")
def supervisor_services(ctx: Context) -> Outcome:
    services = ctx.vc.items(f"/api/vcenter/namespace-management/clusters/{_supervisor_id(ctx)}/supervisor-services")
    problems: list[str] = []
    notes: list[str] = []
    for svc in services:
        line = f"{svc.get('supervisor_service')}: {svc.get('config_status')}, version {svc.get('current_version')}"
        bad = svc.get("config_status") != "CONFIGURED" or (
            svc.get("desired_version") and svc.get("desired_version") != svc.get("current_version"))
        (problems if bad else notes).append(line + (f" (desired {svc.get('desired_version')})" if bad else ""))
    return judge(problems, f"{len(services)} Supervisor Service(s) configured", "{n} Supervisor Service finding(s)", notes=notes)


def releases(ctx: Context) -> list[JSON]:
    return ctx.sup.items(ctx.path("kubernetes_releases"))


def release_versions(ctx: Context) -> dict[tuple[int, int, int], bool]:
    """Kubernetes versions offered by the Supervisor, with their readiness."""
    found: dict[tuple[int, int, int], bool] = {}
    for item in releases(ctx):
        version = parse_version(str(dig(item, "spec.version", dig(item, "metadata.name", ""))))
        if version:
            ready = condition(item)[0] and condition(item, "Compatible")[0]
            found[version] = found.get(version, False) or ready
    return found


@check("SUP-06")
def kubernetes_releases(ctx: Context) -> Outcome:
    available = release_versions(ctx)
    usable = sorted(v for v, ok in available.items() if ok)
    problems = [] if usable else ["no ready and compatible Kubernetes release on the Supervisor"]
    wanted = {k: parse_version(v) for k, v in ctx.discovery.versions.items() if k.startswith("cluster/")}
    target = parse_version(ctx.cfg.lifecycle.target_kubernetes_version or "")
    if target:
        wanted["upgrade target"] = target
    for label, version in wanted.items():
        if version and version not in usable:
            problems.append(f"{label}: Kubernetes {'.'.join(map(str, version))} has no ready release on the Supervisor")
    notes = ["available: " + ", ".join(".".join(map(str, v)) for v in usable)]
    return judge(problems, f"{len(usable)} usable Kubernetes release(s)", "{n} Kubernetes release finding(s)", notes=notes)


@check("SUP-07")
def vsphere_namespaces(ctx: Context) -> Outcome:
    wanted = sorted({c.namespace for c in ctx.cfg.clusters})
    if not wanted:
        raise SkipCheck("No cluster namespace is configured.")
    problems: list[str] = []
    notes: list[str] = []
    for namespace in wanted:
        detail = ctx.vc.get(f"/api/vcenter/namespaces/instances/{namespace}")
        missing = []
        if detail.get("config_status") != "RUNNING":
            missing.append(f"status {detail.get('config_status')}")
        if not detail.get("storage_specs"):
            missing.append("no storage policy")
        if not dig(detail, "vm_service_spec.vm_classes"):
            missing.append("no VM class")
        if not any(a.get("role") in ("OWNER", "EDIT") for a in detail.get("access_list", [])):
            missing.append("no owner or editor")
        (problems if missing else notes).append(f"namespace {namespace}: " + (", ".join(missing) or "complete"))
    return judge(problems, f"{len(wanted)} namespace(s) complete", "{n} namespace(s) incomplete", notes=notes)


@check("SUP-08")
def cluster_api_controllers(ctx: Context) -> Outcome:
    patterns = ctx.components["supervisor_controller_namespaces"]
    limit = int(ctx.t("controller_restart_max"))
    pods = [p for p in ctx.sup.items("/api/v1/pods")
            if any(re.search(pat, dig(p, "metadata.namespace", "")) for pat in patterns)]
    if not pods:
        return judge(["no controller pod found in the expected namespaces"], "", "No Cluster API controller pod found",
                     notes=[f"namespaces searched: {', '.join(patterns)}"])
    problems = pod_problems(pods, limit)
    problems += [f"pod {name_of(p)}: {restarts(p)} restarts" for p in pods
                 if limit < restarts(p) and not any(name_of(p) in x for x in problems)]
    return judge(problems, f"{len(pods)} controller pod(s) running", "{n} controller pod finding(s)",
                 expected=f"Controllers running, at most {limit} restarts")


@check("SUP-09")
def certificates(ctx: Context) -> Outcome:
    minimum = int(ctx.t("cert_min_days"))
    problems: list[str] = []
    notes: list[str] = []
    host, port = _endpoint(ctx.sup.base_url)
    tls_findings(ctx, "Supervisor API", host, port, None, problems, notes)
    problems = [p for p in problems if "not trusted" not in p]
    checked = 0
    for kind in ("validatingwebhookconfigurations", "mutatingwebhookconfigurations"):
        for config in ctx.sup.items(f"/apis/admissionregistration.k8s.io/v1/{kind}"):
            for hook in config.get("webhooks", []):
                bundle = dig(hook, "clientConfig.caBundle")
                if not bundle:
                    continue
                try:
                    days, not_after, _ = cert_days_left(base64.b64decode(bundle), ctx.now)
                except ValueError:
                    continue
                checked += 1
                if days < minimum:
                    problems.append(f"webhook {dig(config, 'metadata.name')}/{hook.get('name')}: CA expires {not_after} ({days} days)")
    notes.append(f"{checked} webhook CA certificate(s) read")
    return judge(list(dict.fromkeys(problems)), "Supervisor API and webhook CA certificates valid", "{n} certificate finding(s)",
                 notes=notes, expected=f"Certificates valid more than {minimum} days")


@check("SUP-10")
def zones(ctx: Context) -> Outcome:
    nodes = [n for n in ctx.sup.items("/api/v1/nodes") if role_of(n) == "control-plane"]
    per_zone = Counter(dig(n, "metadata.labels", {}).get("topology.kubernetes.io/zone", "") for n in nodes)
    per_zone.pop("", None)
    if len(per_zone) <= 1:
        raise SkipCheck("Single-zone Supervisor: zone balance does not apply.")
    spread = max(per_zone.values()) - min(per_zone.values())
    notes = [f"zone {zone}: {count} control plane node(s)" for zone, count in sorted(per_zone.items())]
    return judge(
        notes if spread > 1 else [],
        f"Control plane spread over {len(per_zone)} zones", "Control plane nodes are unbalanced across zones",
        notes=notes,
    )
