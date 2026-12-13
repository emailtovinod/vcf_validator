"""OBS: metrics pipeline, dashboards, infrastructure log forwarding and retention."""

from __future__ import annotations

import re

from ..errors import NotFound, SkipCheck
from ..helpers import condition
from ..model import Outcome, dig, judge
from ..registry import check
from ..runner import Context


@check("OBS-01")
def metrics_pipeline(ctx: Context) -> Outcome:
    problems: list[str] = []
    notes: list[str] = []
    try:
        service = ctx.k8s.get("/apis/apiregistration.k8s.io/v1/apiservices/v1beta1.metrics.k8s.io")
        ok, message = condition(service, "Available")
        (notes if ok else problems).append("metrics API: " + ("available" if ok else f"not available ({message})"))
    except NotFound:
        problems.append("metrics API (metrics-server) is not registered")
    if ctx.sources.prometheus is not None:
        targets = dig(ctx.sources.prometheus.get("/api/v1/targets", {"state": "active"}), "data.activeTargets", []) or []
        down = [t for t in targets if t.get("health") != "up"]
        problems += [f"Prometheus target down: {dig(t, 'labels.job')} {t.get('scrapeUrl', '')}" for t in down[:30]]
        notes.append(f"Prometheus: {len(targets) - len(down)}/{len(targets)} targets up")
    else:
        notes.append("Prometheus targets not checked (observability.prometheus_url not set)")
    return judge(problems, "Metrics pipeline healthy", "{n} metrics pipeline finding(s)", notes=notes)


@check("OBS-04")
def dashboards(ctx: Context) -> Outcome:
    required = ctx.cfg.observability.required_dashboards
    if not required or ctx.sources.grafana is None:
        raise SkipCheck("No required dashboard is listed (observability.required_dashboards).")
    titles = {str(d.get("title")) for d in ctx.sources.grafana.items("/api/search", {"type": "dash-db"})}
    problems = [f"dashboard '{title}' is missing" for title in required if title not in titles]
    notes = ["Whether the dashboards are useful stays a manual review."]
    return judge(problems, f"{len(required)} required dashboard(s) present", "{n} required dashboard(s) missing", notes=notes)


@check("OBS-05")
def infrastructure_monitoring(ctx: Context) -> Outcome:
    problems: list[str] = []
    notes: list[str] = []
    if ctx.has("vcenter"):
        targets = ctx.vc.get("/api/appliance/logging/forwarding") or []
        (notes if targets else problems).append(f"vCenter: {len(targets)} log forwarding target(s)")
    if ctx.has("nsx"):
        exporters = ctx.nsx.items("/api/v1/node/services/syslog/exporters")
        (notes if exporters else problems).append(f"NSX Manager: {len(exporters)} syslog exporter(s)")
    if ctx.has("avi"):
        notes.append("Avi syslog target is judged in AVI-12.")
    if not ctx.has("vcenter") and not ctx.has("nsx"):
        raise SkipCheck("Neither vCenter nor NSX is configured.")
    notes.append("Alert definitions in VCF Operations are not read by this release: review by hand.")
    return judge(problems, "vCenter and NSX forward logs", "{n} component(s) without log forwarding", notes=notes)


@check("OBS-06")
def retention(ctx: Context) -> Outcome:
    minimum = float(ctx.t("prometheus_retention_min_days"))
    assert ctx.sources.prometheus is not None
    flags = dig(ctx.sources.prometheus.get("/api/v1/status/flags"), "data", {}) or {}
    raw = str(flags.get("storage.tsdb.retention.time") or flags.get("storage.tsdb.retention") or "")
    match = re.match(r"^(\d+)([dhwy])$", raw)
    if not match:
        raise SkipCheck(f"Prometheus reports no time-based retention ('{raw}').")
    days = int(match.group(1)) * {"d": 1, "h": 1 / 24, "w": 7, "y": 365}[match.group(2)]
    problems = [f"retention is {raw}"] if days < minimum else []
    return judge(problems, f"Prometheus retention {raw}", "Retention below policy",
                 expected=f"Retention at least {minimum:g} days")
