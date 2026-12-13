"""NSX: manager cluster, transport nodes, tunnels, edges, routing, pools, firewall, alarms."""

from __future__ import annotations

from ..errors import NotFound, SkipCheck
from ..helpers import days_until, hours_since, pct
from ..model import Outcome, dig, info, judge
from ..registry import check
from ..runner import Context

MAX_OBJECTS = 300  # upper bound of per-object status calls, to keep API load low


def _realized(ctx: Context, intent_path: str) -> str:
    data = ctx.nsx.get("/policy/api/v1/infra/realized-state/status", {"intent_path": intent_path})
    return str(dig(data, "consolidated_status.consolidated_status", "UNKNOWN"))


@check("NSX-01")
def manager_cluster(ctx: Context) -> Outcome:
    status = ctx.nsx.get("/api/v1/cluster/status")
    mgmt = dig(status, "mgmt_cluster_status.status", "UNKNOWN")
    control = dig(status, "control_cluster_status.status", "UNKNOWN")
    online = len(dig(status, "mgmt_cluster_status.online_nodes", []) or [])
    problems: list[str] = []
    if mgmt != "STABLE":
        problems.append(f"management cluster status {mgmt}")
    if control != "STABLE":
        problems.append(f"control cluster status {control}")
    if online < 3:
        problems.append(f"{online} manager node(s) online, expected 3")
    for group in dig(status, "detailed_cluster_status.groups", []) or []:
        if group.get("group_status") != "STABLE":
            problems.append(f"service group {group.get('group_type')}: {group.get('group_status')}")
    return judge(problems, f"Manager cluster STABLE, {online} nodes online", "{n} manager cluster finding(s)")


@check("NSX-02")
def transport_nodes(ctx: Context) -> Outcome:
    states = ctx.nsx.items("/api/v1/transport-nodes/state")
    problems = [f"transport node {s.get('transport_node_id')}: configuration state {s.get('state')}"
                for s in states if s.get("state") != "success"]
    statuses = ctx.nsx.items("/api/v1/transport-zones/transport-node-status")
    problems += [f"transport node {s.get('node_display_name', s.get('node_uuid'))}: status {s.get('status')}"
                 for s in statuses if s.get("status") != "UP"]
    return judge(problems, f"{len(states)} transport node(s) configured and up", "{n} transport node finding(s)")


@check("NSX-03")
def tunnels(ctx: Context) -> Outcome:
    statuses = ctx.nsx.items("/api/v1/transport-zones/transport-node-status")
    problems: list[str] = []
    up = 0
    for s in statuses:
        tunnel = s.get("tunnel_status", {})
        up += int(tunnel.get("up_count", 0))
        if int(tunnel.get("down_count", 0)) > 0 or tunnel.get("status") == "DOWN":
            problems.append(f"{s.get('node_display_name', s.get('node_uuid'))}: {tunnel.get('down_count', '?')} tunnel(s) down")
    return judge(problems, f"{up} tunnel(s) up, none down", "{n} node(s) with tunnels down")


@check("NSX-04")
def mtu(ctx: Context) -> Outcome:
    minimum = int(ctx.t("nsx_mtu_min"))
    config = ctx.nsx.get("/api/v1/global-configs/SwitchingGlobalConfig")
    uplink = int(config.get("physical_uplink_mtu", 0))
    problems = [f"global physical uplink MTU is {uplink}"] if uplink < minimum else []
    notes = ["End-to-end path MTU on the physical switches is attested in PHY-04."]
    return judge(problems, f"Global physical uplink MTU {uplink}", "MTU below the minimum", notes=notes,
                 expected=f"Physical uplink MTU at least {minimum}")


@check("NSX-05")
def edge_cluster(ctx: Context) -> Outcome:
    clusters = ctx.nsx.items("/api/v1/edge-clusters")
    if not clusters:
        raise SkipCheck("No NSX edge cluster exists.")
    problems: list[str] = []
    notes: list[str] = []
    for cluster in clusters:
        status = ctx.nsx.get(f"/api/v1/edge-clusters/{cluster['id']}/status")
        name = cluster.get("display_name", cluster["id"])
        if status.get("edge_cluster_status") != "UP":
            problems.append(f"edge cluster {name}: {status.get('edge_cluster_status')}")
        members = status.get("member_status", [])
        problems += [f"edge cluster {name}: member {m.get('transport_node_id')} {m.get('status')}"
                     for m in members if m.get("status") != "UP"]
        if len(members) < 2:
            problems.append(f"edge cluster {name}: {len(members)} member(s), no failover")
        notes.append(f"edge cluster {name}: {len(members)} member(s)")
    return judge(problems, f"{len(clusters)} edge cluster(s) up", "{n} edge finding(s)", notes=notes)


@check("NSX-06")
def gateways_and_routing(ctx: Context) -> Outcome:
    tier0s = ctx.nsx.items("/policy/api/v1/infra/tier-0s")
    if not tier0s:
        raise SkipCheck("No Tier-0 gateway exists.")
    problems: list[str] = []
    notes: list[str] = []
    for gw in tier0s:
        state = _realized(ctx, gw["path"])
        if state != "SUCCESS":
            problems.append(f"tier-0 {gw['id']}: realization {state}")
        for ls in ctx.nsx.items(f"/policy/api/v1/infra/tier-0s/{gw['id']}/locale-services"):
            base = f"/policy/api/v1/infra/tier-0s/{gw['id']}/locale-services/{ls['id']}/bgp/neighbors"
            for neighbour in ctx.nsx.items(base):
                for st in ctx.nsx.items(f"{base}/{neighbour['id']}/status"):
                    line = f"tier-0 {gw['id']}: BGP neighbour {st.get('neighbor_address')} {st.get('connection_state')}"
                    (notes if st.get("connection_state") == "ESTABLISHED" else problems).append(line)
    return judge(problems, f"{len(tier0s)} Tier-0 gateway(s) realized, BGP established", "{n} gateway finding(s)", notes=notes)


@check("NSX-07")
def supervisor_network_objects(ctx: Context) -> Outcome:
    segments = ctx.nsx.items("/policy/api/v1/infra/segments")
    problems: list[str] = []
    for segment in segments[:MAX_OBJECTS]:
        state = _realized(ctx, segment["path"])
        if state not in ("SUCCESS", "IN_PROGRESS"):
            problems.append(f"segment {segment.get('display_name', segment['id'])}: realization {state}")
    notes = [f"only the first {MAX_OBJECTS} of {len(segments)} segments were checked"] if len(segments) > MAX_OBJECTS else []
    notes.append("NSX VPC subnets are not read by this release.")
    return judge(problems, f"{min(len(segments), MAX_OBJECTS)} segment(s) realized", "{n} segment(s) not realized", notes=notes)


@check("NSX-08")
def ip_pools(ctx: Context) -> Outcome:
    limit = float(ctx.t("pool_usage_max_pct"))
    problems: list[str] = []
    notes: list[str] = []
    for pool in ctx.nsx.items("/api/v1/pools/ip-pools"):
        usage = pool.get("pool_usage", {})
        used = pct(usage.get("allocated_ids", 0), usage.get("total_ids", 0))
        line = f"IP pool {pool.get('display_name')}: {used}% used ({usage.get('allocated_ids', 0)}/{usage.get('total_ids', 0)})"
        (problems if used >= limit else notes).append(line)
    return judge(problems, "All IP pools below the limit", "{n} IP pool(s) above the limit", notes=notes,
                 expected=f"Every IP pool below {limit:g}% used")


@check("NSX-09")
def distributed_firewall(ctx: Context) -> Outcome:
    allowed, expired = ctx.policy.allowed("dfw_any_any_rules")
    policies = ctx.nsx.items("/policy/api/v1/infra/domains/default/security-policies")
    problems: list[str] = []
    notes: list[str] = list(expired)
    for policy in policies[:MAX_OBJECTS]:
        try:
            rules = ctx.nsx.items(f"/policy/api/v1/infra/domains/default/security-policies/{policy['id']}/rules")
        except NotFound:
            continue
        for rule in rules:
            wide = all(rule.get(k) == ["ANY"] for k in ("source_groups", "destination_groups", "services"))
            if wide and rule.get("action") == "ALLOW" and not rule.get("disabled"):
                name = f"{policy['id']}/{rule['id']}"
                if name in allowed:
                    notes.append(f"rule {name}: any-any allow, approved in the allowlist")
                else:
                    problems.append(f"rule {name} ('{rule.get('display_name', '')}'): allow any to any on any service")
    return judge(problems, f"{len(policies)} security polic(ies) reviewed, no unapproved any-any allow rule",
                 "{n} unapproved any-any allow rule(s)", notes=notes)


@check("NSX-10")
def nsx_load_balancer(ctx: Context) -> Outcome:
    services = ctx.nsx.items("/policy/api/v1/infra/lb-services")
    if not services:
        return info("NSX load balancer is not in use")
    problems = [f"load balancer {s['id']}: realization {state}" for s in services
                if (state := _realized(ctx, s["path"])) != "SUCCESS"]
    notes = ["The NSX load balancer entitlement in VCF 9 ends on 30 May 2027: plan migration to Avi."]
    return judge(problems, f"{len(services)} NSX load balancer(s) realized", "{n} load balancer(s) not realized", warnings=notes)


@check("NSX-11")
def alarms(ctx: Context) -> Outcome:
    open_alarms = ctx.nsx.items("/api/v1/alarms", {"status": "OPEN"})
    problems = [f"{a.get('severity')}: {a.get('feature_name')}/{a.get('event_type')} - {a.get('summary', '')}"
                for a in open_alarms if a.get("severity") in ("CRITICAL", "HIGH")]
    return judge(problems, f"No open CRITICAL or HIGH alarm ({len(open_alarms)} open in total)", "{n} open CRITICAL/HIGH alarm(s)")


@check("NSX-12")
def certificates_and_backup(ctx: Context) -> Outcome:
    minimum, rpo = int(ctx.t("cert_min_days")), float(ctx.t("backup_rpo_hours"))
    problems: list[str] = []
    notes: list[str] = []
    for cert in ctx.nsx.items("/api/v1/trust-management/certificates"):
        if not cert.get("used_by"):
            continue
        left = min((d for d in (days_until(x.get("not_after"), ctx.now) for x in cert.get("details", [])) if d is not None),
                   default=None)
        if left is not None and left < minimum:
            problems.append(f"certificate {cert.get('display_name')}: {left} days left")
    history = ctx.nsx.get("/api/v1/cluster/backups/history").get("cluster_backup_statuses", [])
    if not history:
        problems.append("no backup in history")
    else:
        last = max(history, key=lambda h: h.get("end_time", 0))
        age = hours_since(last.get("end_time"), ctx.now)
        if not last.get("success"):
            problems.append("last backup failed")
        elif age is not None and age > rpo:
            problems.append(f"last successful backup {age:g} h ago, RPO {rpo:g} h")
        else:
            notes.append(f"last successful backup {age:g} h ago")
    return judge(problems, "In-use certificates valid; backup recent", "{n} certificate/backup finding(s)", notes=notes,
                 expected=f"In-use certificates valid more than {minimum} days; backup success within {rpo:g} h")
