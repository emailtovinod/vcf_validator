"""INF: infrastructure foundation (vCenter, ESXi, datastores, time, DNS, PKI, licences, backups)."""

from __future__ import annotations

from ..errors import NotFound, SkipCheck, ValidatorError
from ..helpers import days_until, hours_since, matrix_rows, pct, tls_findings, version_listed
from ..model import Outcome, dig, judge, warn
from ..registry import check
from ..runner import Context


@check("INF-01")
def vcenter_health(ctx: Context) -> Outcome:
    problems: list[str] = []
    notes: list[str] = []
    for part in ("system", "load", "mem", "storage", "database-storage", "swap"):
        try:
            colour = str(ctx.vc.get(f"/api/appliance/health/{part}"))
        except NotFound:
            if part == "system":
                raise
            continue
        (notes if colour == "green" else problems).append(f"appliance health {part}: {colour}")
    services = ctx.vc.get("/api/vcenter/services")
    for name in ("vpxd", "wcp"):
        svc = services.get(name)
        if svc is None:
            problems.append(f"service {name}: not present")
        elif svc.get("state") != "STARTED" or svc.get("health") not in ("HEALTHY", "HEALTHY_WITH_WARNINGS"):
            problems.append(f"service {name}: state {svc.get('state')}, health {svc.get('health')}")
        else:
            notes.append(f"service {name}: {svc.get('state')}, {svc.get('health')}")
    return judge(problems, "Appliance health green; vpxd and wcp started", "{n} vCenter health finding(s)", notes=notes)


@check("INF-02")
def version_compatibility(ctx: Context) -> Outcome:
    rows, note = matrix_rows(ctx)
    found = {k: v for k, v in ctx.discovery.versions.items() if k in ("vcenter", "nsx", "avi")}
    hosts = {h["version"] for h in ctx.vc.items("vim:hosts") if h.get("version")}
    kube = {v for k, v in ctx.discovery.versions.items() if k.startswith("cluster/")}
    best: list[str] | None = None
    for row in rows:
        misses = [f"{name} {version} not in {row['name']}" for name, version in found.items()
                  if not version_listed(version, row.get(name, []))]
        misses += [f"ESXi {v} not in {row['name']}" for v in sorted(hosts) if not version_listed(v, row.get("esxi", []))]
        misses += [f"Kubernetes {v} not in {row['name']}" for v in sorted(kube) if not version_listed(v, row.get("kubernetes", []))]
        if best is None or len(misses) < len(best):
            best = misses
    observed = ", ".join(f"{k} {v}" for k, v in sorted(found.items())) + f"; ESXi {', '.join(sorted(hosts)) or '?'}"
    if best is None:
        return warn("The compatibility matrix has no rows", [note])
    return judge(best, f"All versions listed ({observed})", "{n} version(s) outside the matrix", notes=[note])


@check("INF-03")
def esxi_host_state(ctx: Context) -> Outcome:
    hosts = ctx.vc.items("vim:hosts")
    problems: list[str] = []
    for host in hosts:
        if host["connection_state"] != "connected":
            problems.append(f"host {host['name']}: {host['connection_state']}")
        if host["in_maintenance"]:
            problems.append(f"host {host['name']}: in maintenance mode")
        problems += [f"host {host['name']}: alarm {alarm}" for alarm in host.get("alarms", [])]
    return judge(problems, f"{len(hosts)} host(s) connected, none in maintenance, no open alarm", "{n} host finding(s)")


@check("INF-04")
def ha_and_drs(ctx: Context) -> Outcome:
    clusters = ctx.vc.items("vim:clusters")
    problems: list[str] = []
    notes: list[str] = []
    for c in clusters:
        name = c["name"]
        if not c["ha_enabled"]:
            problems.append(f"cluster {name}: vSphere HA is off")
        elif not c["admission_control_enabled"]:
            problems.append(f"cluster {name}: HA admission control is off")
        elif c["failover_level"] < 1:
            notes.append(f"cluster {name}: admission control on (percentage or dedicated-host policy; confirm it covers 1 host)")
        if not c["drs_enabled"]:
            problems.append(f"cluster {name}: DRS is off")
        elif c["drs_behavior"] != "fullyAutomated":
            problems.append(f"cluster {name}: DRS automation is {c['drs_behavior']}, Supervisor needs fullyAutomated")
    return judge(problems, f"HA with admission control and fully automated DRS on {len(clusters)} cluster(s)",
                 "{n} HA/DRS finding(s)", notes=notes)


@check("INF-05")
def capacity_headroom(ctx: Context) -> Outcome:
    minimum = float(ctx.t("headroom_min_pct"))
    problems: list[str] = []
    notes: list[str] = []
    for c in ctx.vc.items("vim:clusters"):
        hosts = max(int(c["num_effective_hosts"]), 1)
        usable = (hosts - 1) / hosts if hosts > 1 else 1.0
        for label, demand, capacity in (("CPU", c["cpu_demand_mhz"], c["cpu_capacity_mhz"]),
                                        ("memory", c["mem_demand_mb"], c["mem_capacity_mb"])):
            if not capacity:
                notes.append(f"cluster {c['name']}: {label} capacity not reported")
                continue
            headroom = round(100 - pct(demand, capacity * usable), 1)
            line = f"cluster {c['name']}: {label} headroom {headroom}% after losing 1 of {hosts} hosts"
            (problems if headroom < minimum else notes).append(line)
    return judge(problems, f"CPU and memory headroom at least {minimum:g}% after N+1", "{n} cluster resource(s) below headroom",
                 notes=notes, expected=f"Headroom at least {minimum:g}% after N+1")


@check("INF-06")
def time_sync(ctx: Context) -> Outcome:
    limit = float(ctx.t("clock_skew_max_s"))
    problems: list[str] = []
    notes: list[str] = []
    if not ctx.vc.get("/api/appliance/ntp"):
        problems.append("vCenter: no NTP server configured")
    mode = str(ctx.vc.get("/api/appliance/timesync"))
    if mode != "NTP":
        problems.append(f"vCenter: time synchronisation mode is {mode}, expected NTP")
    problems += [f"host {h['name']}: no NTP server configured" for h in ctx.vc.items("vim:hosts") if not h.get("ntp_servers")]
    if ctx.has("nsx") and not dig(ctx.nsx.get("/api/v1/node/services/ntp"), "service_properties.servers"):
        problems.append("NSX Manager: no NTP server configured")
    if ctx.has("avi") and not dig(ctx.avi.get("/api/systemconfiguration"), "ntp_configuration.ntp_servers"):
        problems.append("Avi Controller: no NTP server configured")
    for role, endpoint in ctx.cfg.endpoints().items():
        if role == "registry":
            continue
        skew = ctx.probes.http(endpoint.base_url + "/", endpoint.ca_bundle).get("skew_s")
        if skew is None:
            notes.append(f"{role}: clock could not be compared (no Date header)")
        elif skew > limit:
            problems.append(f"{role}: clock differs from the validator by {skew:.0f} s")
        else:
            notes.append(f"{role}: clock within {skew:.0f} s of the validator")
    notes.append("Clock comparison uses the HTTP Date header (1 s resolution) against the validator host's clock.")
    return judge(problems, "NTP configured everywhere; clocks agree", "{n} time finding(s)", notes=notes,
                 expected=f"NTP configured; clock difference at most {limit:g} s")


@check("INF-07")
def dns_and_pki(ctx: Context) -> Outcome:
    problems: list[str] = []
    notes: list[str] = []
    for role, endpoint in ctx.cfg.endpoints().items():
        dns = ctx.probes.dns(endpoint.host)
        if not dns["addresses"]:
            problems.append(f"{role} {endpoint.host}: does not resolve ({dns.get('error', '')})")
        else:
            missing = [ip for ip, name in dns["reverse"].items() if not name]
            if missing:
                problems.append(f"{role} {endpoint.host}: no reverse record for {', '.join(missing)}")
            else:
                notes.append(f"{role} {endpoint.host}: resolves to {', '.join(dns['addresses'])}, reverse ok")
        try:
            tls_findings(ctx, role, endpoint.host, endpoint.port, endpoint.ca_bundle, problems, notes)
        except ValidatorError as exc:
            problems.append(f"{role} {endpoint.host}: {exc.message}")
    return judge(problems, f"DNS and certificates good for {len(ctx.cfg.endpoints())} endpoint(s)", "{n} DNS/PKI finding(s)", notes=notes)


@check("INF-08")
def vsan_and_datastores(ctx: Context) -> Outcome:
    minimum = float(ctx.t("datastore_free_min_pct"))
    problems: list[str] = []
    notes: list[str] = []
    for ds in ctx.vc.items("/api/vcenter/datastore"):
        free = pct(ds.get("free_space", 0), ds.get("capacity", 0))
        line = f"datastore {ds['name']} ({ds.get('type', '?')}): {free}% free"
        (problems if free < minimum else notes).append(line)
    problems += [f"cluster {c['name']}: overall status red" for c in ctx.vc.items("vim:clusters") if c["overall_status"] == "red"]
    notes.append("vSAN resync and storage policy compliance are not read by this release: use the manual step.")
    return judge(problems, "Datastores have free space; no cluster red", "{n} storage finding(s)", notes=notes,
                 expected=f"Each datastore at least {minimum:g}% free; cluster status not red")


@check("INF-09")
def licensing(ctx: Context) -> Outcome:
    minimum = int(ctx.t("license_min_days"))
    problems: list[str] = []
    notes: list[str] = []
    for lic in ctx.vc.items("vim:licenses"):
        left = days_until(lic.get("expires"), ctx.now)
        if lic.get("evaluation"):
            problems.append(f"vSphere licence '{lic['name']}': evaluation mode")
        elif left is not None and left < minimum:
            problems.append(f"vSphere licence '{lic['name']}': expires in {left} days")
        else:
            notes.append(f"vSphere licence '{lic['name']}': valid" + (f", {left} days left" if left is not None else ", no expiry"))
    if ctx.has("nsx"):
        for lic in ctx.nsx.items("/api/v1/licenses"):
            left = days_until(lic.get("expiry"), ctx.now) if lic.get("expiry") else None
            label = f"NSX licence '{lic.get('description', '?')}'"
            if lic.get("is_eval") or lic.get("is_expired"):
                problems.append(f"{label}: evaluation or expired")
            elif left is not None and left < minimum:
                problems.append(f"{label}: expires in {left} days")
            else:
                notes.append(f"{label}: valid")
    if ctx.has("avi"):
        notes.append("Avi licence state is not read by this release: use the manual step.")
    return judge(problems, "No evaluation or expiring licence", "{n} licence finding(s)", notes=notes)


@check("INF-10")
def backups(ctx: Context) -> Outcome:
    rpo = float(ctx.t("backup_rpo_hours"))
    problems: list[str] = []
    notes: list[str] = []

    def assess(label: str, ok: bool, finished: object) -> None:
        age = hours_since(finished, ctx.now)
        if not ok or age is None:
            problems.append(f"{label}: last backup did not succeed")
        elif age > rpo:
            problems.append(f"{label}: last successful backup {age:g} h ago, RPO {rpo:g} h")
        else:
            notes.append(f"{label}: last successful backup {age:g} h ago")

    if not ctx.vc.get("/api/appliance/recovery/backup/schedules"):
        problems.append("vCenter: no backup schedule")
    jobs = ctx.vc.get("/api/appliance/recovery/backup/job/details") or {}
    done = sorted((j for j in jobs.values() if j.get("end_time")), key=lambda j: str(j["end_time"]))
    if done:
        assess("vCenter", done[-1].get("status") == "SUCCEEDED", done[-1]["end_time"])
    else:
        problems.append("vCenter: no finished backup job")
    if ctx.has("nsx"):
        history = ctx.nsx.get("/api/v1/cluster/backups/history").get("cluster_backup_statuses", [])
        if history:
            last = max(history, key=lambda h: h.get("end_time", 0))
            assess("NSX", bool(last.get("success")), last.get("end_time"))
        else:
            problems.append("NSX: no backup in history")
    if ctx.has("avi"):
        schedulers = [s for s in ctx.avi.items("/api/scheduler") if s.get("scheduler_action") == "SCHEDULER_ACTION_BACKUP"]
        if any(s.get("enabled") for s in schedulers):
            notes.append("Avi: backup scheduler enabled (last result: check by hand)")
        else:
            problems.append("Avi: no enabled backup scheduler")
    if not problems and not notes:
        raise SkipCheck("No backup information available.")
    return judge(problems, "Backups configured and recent", "{n} backup finding(s)", notes=notes,
                 expected=f"Backups configured; last success within {rpo:g} h")
