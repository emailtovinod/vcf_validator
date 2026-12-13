"""AVI: controller cluster, clouds, Service Engines, Virtual Services, pools, AKO, data path."""

from __future__ import annotations

from ..errors import SkipCheck
from ..helpers import days_until, matrix_rows, pct, version_listed, workload_ready
from ..model import Outcome, dig, failed, judge, warn
from ..registry import check
from ..runner import Context


@check("AVI-01")
def controller_cluster(ctx: Context) -> Outcome:
    runtime = ctx.avi.get("/api/cluster/runtime")
    state = dig(runtime, "cluster_state.state", "UNKNOWN")
    nodes = runtime.get("node_states", [])
    problems: list[str] = []
    if state != "CLUSTER_UP_HA_ACTIVE":
        problems.append(f"cluster state {state}")
    if len(nodes) < 3:
        problems.append(f"{len(nodes)} controller node(s), expected 3")
    problems += [f"node {n.get('name')}: {n.get('state')}" for n in nodes if n.get("state") != "CLUSTER_ACTIVE"]
    if sum(1 for n in nodes if n.get("role") == "CLUSTER_LEADER") != 1:
        problems.append("no single cluster leader")
    return judge(problems, f"Controller cluster {state}, {len(nodes)} nodes active", "{n} controller finding(s)")


@check("AVI-02")
def version_compatibility(ctx: Context) -> Outcome:
    rows, note = matrix_rows(ctx)
    version = ctx.discovery.versions.get("avi", "")
    if any(version_listed(version, row.get("avi", [])) for row in rows):
        return judge([], f"Avi {version} is listed", notes=[note])
    return failed(f"Avi {version} is not in the compatibility matrix", [note])


@check("AVI-03")
def cloud_connector(ctx: Context) -> Outcome:
    clouds = ctx.avi.items("/api/cloud-inventory")
    problems: list[str] = []
    notes: list[str] = []
    for cloud in clouds:
        state = dig(cloud, "status.state", "UNKNOWN")
        line = f"cloud {dig(cloud, 'config.name')} ({dig(cloud, 'config.vtype')}): {state}"
        (notes if state == "CLOUD_STATE_PLACEMENT_READY" else problems).append(line)
    return judge(problems, f"{len(clouds)} cloud(s) placement ready", "{n} cloud(s) not ready", notes=notes)


@check("AVI-04")
def service_engine_groups(ctx: Context) -> Outcome:
    problems: list[str] = []
    notes: list[str] = []
    for group in ctx.avi.items("/api/serviceenginegroup"):
        mode, max_se = group.get("ha_mode", "?"), int(group.get("max_se", 0))
        line = f"SE group {group.get('name')}: {mode}, max {max_se} SE, buffer {group.get('buffer_se', 0)}"
        no_ha = max_se < 2 or (mode == "HA_MODE_SHARED" and int(group.get("buffer_se", 0)) < 1
                               and int(group.get("min_scaleout_per_vs", 1)) < 2)
        (problems if no_ha else notes).append(line + (" - no redundancy" if no_ha else ""))
    return judge(problems, "Every Service Engine group provides redundancy", "{n} Service Engine group(s) without redundancy", notes=notes)


@check("AVI-05")
def service_engines(ctx: Context) -> Outcome:
    engines = ctx.avi.items("/api/serviceengine-inventory")
    if not engines:
        return warn("No Service Engine exists yet", ["Service Engines are created with the first Virtual Service."])
    problems = [f"SE {dig(e, 'config.name')}: {dig(e, 'runtime.oper_status.state')}"
                for e in engines if dig(e, "runtime.oper_status.state") != "OPER_UP"]
    versions = sorted({str(dig(e, "runtime.version", "?")).split("(")[0] for e in engines})
    if len(versions) > 1:
        problems.append(f"mixed Service Engine versions: {', '.join(versions)}")
    return judge(problems, f"{len(engines)} Service Engine(s) up, version {versions[0]}", "{n} Service Engine finding(s)")


@check("AVI-06")
def virtual_services(ctx: Context) -> Outcome:
    minimum = int(ctx.t("avi_vs_health_min"))
    services = ctx.avi.items("/api/virtualservice-inventory")
    problems: list[str] = []
    for vs in services:
        state, score = dig(vs, "runtime.oper_status.state", "UNKNOWN"), dig(vs, "health_score.health_score")
        if state != "OPER_UP":
            problems.append(f"vs/{dig(vs, 'config.name')}: {state}")
        elif score is not None and float(score) < minimum:
            problems.append(f"vs/{dig(vs, 'config.name')}: score {float(score):g}")
    return judge(problems, f"{len(services)} Virtual Service(s) up with score at least {minimum}",
                 "{n} of " + str(len(services)) + " Virtual Services down or below the health score",
                 expected=f"All Virtual Services operational up, score >= {minimum}")


@check("AVI-07")
def pools(ctx: Context) -> Outcome:
    all_pools = ctx.avi.items("/api/pool-inventory")
    problems: list[str] = []
    for pool in all_pools:
        up, enabled = int(dig(pool, "runtime.num_servers_up", 0)), int(dig(pool, "runtime.num_servers_enabled", 0))
        if up < enabled:
            problems.append(f"pool {dig(pool, 'config.name')}: {up}/{enabled} servers up")
    return judge(problems, f"{len(all_pools)} pool(s), all enabled members up", "{n} pool(s) with members down")


@check("AVI-08")
def vip_network(ctx: Context) -> Outcome:
    limit = float(ctx.t("pool_usage_max_pct"))
    problems: list[str] = []
    notes: list[str] = []
    for network in ctx.avi.items("/api/networkruntime"):
        for subnet in network.get("subnet_runtime", []):
            total = int(subnet.get("total_ip_count", 0))
            if not total:
                continue
            used = pct(subnet.get("used_ip_count", 0), total)
            line = f"network {network.get('name')}: {used}% of {total} addresses used"
            (problems if used >= limit else notes).append(line)
    if not problems and not notes:
        raise SkipCheck("No Avi network has a static IP pool.")
    return judge(problems, "All VIP network pools below the limit", "{n} VIP network pool(s) above the limit", notes=notes,
                 expected=f"Every VIP network pool below {limit:g}% used")


@check("AVI-09")
def ako(ctx: Context) -> Outcome:
    spec = ctx.components["ako"]
    sets = ctx.k8s.items(f"/apis/apps/v1/namespaces/{spec['namespace']}/statefulsets")
    found = next((s for s in sets if dig(s, "metadata.name") == spec["statefulset"]), None)
    if found is None:
        raise SkipCheck(f"AKO is not installed in this cluster (no statefulset {spec['namespace']}/{spec['statefulset']}).")
    ready, desired = workload_ready(found, "statefulsets")
    image = dig(found, "spec.template.spec.containers.0.image", "?")
    problems = [f"AKO {ready}/{desired} ready"] if ready < desired or desired == 0 else []
    return judge(problems, f"AKO {ready}/{desired} ready", "AKO is not ready", notes=[f"image {image}"])


@check("AVI-10")
def certificates(ctx: Context) -> Outcome:
    minimum = int(ctx.t("cert_min_days"))
    certs = ctx.avi.items("/api/sslkeyandcertificate")
    problems: list[str] = []
    for cert in certs:
        left = days_until(dig(cert, "certificate.not_after"), ctx.now)
        if left is not None and left < minimum:
            problems.append(f"certificate {cert.get('name')}: {left} days left")
    return judge(problems, f"{len(certs)} certificate(s), none expiring soon", "{n} certificate(s) expiring",
                 expected=f"Certificates valid more than {minimum} days")


@check("AVI-11")
def alerts(ctx: Context) -> Outcome:
    found = ctx.avi.items("/api/alert")
    problems = [f"{a.get('level')}: {a.get('obj_name', '')} - {a.get('summary', a.get('name', ''))}"
                for a in found if a.get("level") == "ALERT_HIGH"]
    return judge(problems, f"No HIGH alert ({len(found)} alert(s) in total)", "{n} HIGH alert(s) open")


@check("AVI-12")
def operations_hygiene(ctx: Context) -> Outcome:
    system = ctx.avi.get("/api/systemconfiguration")
    problems: list[str] = []
    warnings: list[str] = []
    if not dig(system, "ntp_configuration.ntp_servers"):
        problems.append("no NTP server configured")
    if not dig(system, "dns_configuration.server_list"):
        problems.append("no DNS server configured")
    backups = [s for s in ctx.avi.items("/api/scheduler") if s.get("scheduler_action") == "SCHEDULER_ACTION_BACKUP"]
    if not any(s.get("enabled") for s in backups):
        problems.append("no enabled configuration backup scheduler")
    if not ctx.avi.items("/api/alertsyslogconfig"):
        warnings.append("no syslog notification target configured")
    return judge(problems, "NTP, DNS, backup and syslog configured", "{n} missing setting(s)", warnings=warnings)


@check("AVI-13")
def data_path(ctx: Context) -> Outcome:
    limit = int(ctx.t("probe_latency_max_ms"))
    probes = ctx.cfg.network.probes
    if not probes:
        raise SkipCheck("No probe URL is configured (network.probes).")
    problems: list[str] = []
    notes: list[str] = []
    for probe in probes:
        result = ctx.probes.http(probe.url)
        line = f"{probe.name} {probe.url}: HTTP {result['status']} in {result['ms']} ms"
        if result["status"] == 0:
            problems.append(f"{probe.name} {probe.url}: no answer ({result['error']})")
        elif result["status"] >= 500 or result["ms"] > limit:
            problems.append(line)
        else:
            notes.append(line)
    return judge(problems, f"{len(probes)} probe(s) answered", "{n} probe(s) failed or slow", notes=notes,
                 expected=f"Every probe answers below HTTP 500 within {limit} ms")
