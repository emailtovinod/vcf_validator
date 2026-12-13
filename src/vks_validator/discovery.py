"""Builds the adapters, checks that each endpoint answers, and discovers versions and topology."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from .adapters.avi import AviSource
from .adapters.base import HttpSource, KubeSource, RateLimiter, Source, tls_context
from .adapters.fixture import FixtureSource
from .adapters.kubernetes import from_kubeconfig, from_supervisor_secret, in_cluster
from .adapters.nsx import NsxSource
from .adapters.probes import FixtureProbes, Probes
from .adapters.registry import RegistrySource
from .adapters.vcenter import VCenterSource
from .config import Config
from .errors import ConfigError, ValidatorError
from .logs import REDACTOR, event
from .model import dig

CAPABILITY_HELP = {
    "vcenter": "vCenter is not configured (config key 'vcenter').",
    "nsx": "NSX is not configured or is not the network provider of this Supervisor.",
    "avi": "Avi is not configured or is not the load balancer of this site.",
    "supervisor": "No Supervisor kubeconfig is configured (config key 'supervisor').",
    "cluster": "No VKS cluster is configured (config key 'clusters').",
    "registry": "No private registry is configured (config key 'registry').",
    "prometheus": "No Prometheus URL is configured (observability.prometheus_url).",
    "grafana": "No Grafana URL is configured (observability.grafana_url).",
    "target_version": "No upgrade target is configured (lifecycle.target_kubernetes_version).",
}


class FixtureRegistry(FixtureSource):
    def ping(self) -> int:
        return int(self._data.get("ping", 200))

    def manifest_exists(self, repository: str, reference: str) -> bool:
        return f"{repository}@{reference}" in self._data.get("manifests", [])


@dataclass
class Sources:
    probes: Any
    now: datetime
    vcenter: Source | None = None
    nsx: Source | None = None
    avi: Source | None = None
    supervisor: KubeSource | None = None
    clusters: dict[str, KubeSource] = field(default_factory=dict)
    registry: Any = None
    prometheus: Source | None = None
    grafana: Source | None = None
    broken: dict[str, str] = field(default_factory=dict)

    def all(self) -> list[Any]:
        singles = [self.vcenter, self.nsx, self.avi, self.supervisor, self.registry, self.prometheus, self.grafana]
        return [s for s in [*singles, *self.clusters.values()] if s is not None]

    def close(self) -> None:
        for source in self.all():
            close = getattr(source, "close", None)
            if close:
                close()


def fixture_sources(cfg: Config, fixture: dict[str, Any]) -> Sources:
    """Sources that replay a recorded fixture; no network connection is made."""
    now = datetime.fromisoformat(str(fixture["now"]).replace("Z", "+00:00")) if fixture.get("now") else datetime.now(UTC)
    src = Sources(probes=FixtureProbes(fixture.get("probes", {})), now=now)
    for role in ("vcenter", "nsx", "avi", "prometheus", "grafana"):
        if role in fixture:
            setattr(src, role, FixtureSource(role, fixture[role]))
    if "supervisor" in fixture:
        src.supervisor = FixtureSource("supervisor", fixture["supervisor"])
    if "registry" in fixture:
        src.registry = FixtureRegistry("registry", fixture["registry"])
    for cluster in cfg.clusters:
        data = fixture.get("clusters", {}).get(cluster.name)
        if data is None:
            raise ConfigError(f"Fixture has no data for cluster '{cluster.name}'.")
        src.clusters[cluster.name] = FixtureSource(f"cluster/{cluster.name}", data)
    return src


def live_sources(cfg: Config) -> Sources:
    """Create one adapter per configured system. Configuration problems are fatal here."""
    run = cfg.run
    limiter = RateLimiter(run.rate_limit_per_s)
    common: dict[str, Any] = {"timeout": run.http_timeout_s, "retries": run.retries, "limiter": limiter}
    src = Sources(probes=Probes(timeout=run.http_timeout_s), now=datetime.now(UTC))
    for endpoint in cfg.endpoints().values():
        endpoint.secret()  # fail early, and register the value for redaction
    if cfg.vcenter:
        src.vcenter = VCenterSource(cfg.vcenter, **common)
    if cfg.nsx:
        src.nsx = NsxSource(cfg.nsx, **common)
    if cfg.avi:
        src.avi = AviSource(cfg.avi, **common)
    if cfg.registry:
        src.registry = RegistrySource(cfg.registry, **common)
    if cfg.supervisor:
        sup = cfg.supervisor
        if sup.in_cluster:
            src.supervisor = in_cluster("supervisor", **common)
        elif sup.kubeconfig:
            src.supervisor = from_kubeconfig("supervisor", sup.kubeconfig, sup.context, **common)
        else:
            raise ConfigError("supervisor: set kubeconfig or in_cluster.", "See docs/CONFIG-REFERENCE.md.")
    for cluster in cfg.clusters:
        name = f"cluster/{cluster.name}"
        if cluster.in_cluster:
            src.clusters[cluster.name] = in_cluster(name, **common)
        elif cluster.kubeconfig:
            src.clusters[cluster.name] = from_kubeconfig(name, cluster.kubeconfig, cluster.context, **common)
        elif cluster.kubeconfig_from_supervisor and src.supervisor is not None:
            try:
                src.clusters[cluster.name] = from_supervisor_secret(cluster.name, cluster.namespace, src.supervisor, **common)
            except ValidatorError as exc:
                src.broken[f"cluster:{cluster.name}"] = str(exc)
        else:
            raise ConfigError(f"clusters[{cluster.name}]: set kubeconfig, in_cluster or kubeconfig_from_supervisor.",
                              "See docs/CONFIG-REFERENCE.md.")
    obs = cfg.observability
    verify = tls_context(obs.ca_bundle, True)
    if obs.prometheus_url:
        src.prometheus = HttpSource("prometheus", obs.prometheus_url, verify=verify, **common)
    if obs.grafana_url:
        headers = {}
        if obs.grafana_token_env:
            token = os.environ.get(obs.grafana_token_env, "")
            REDACTOR.register(token)
            headers["Authorization"] = f"Bearer {token}"
        src.grafana = HttpSource("grafana", obs.grafana_url, verify=verify, headers=headers, **common)
    return src


@dataclass
class Discovery:
    capabilities: set[str] = field(default_factory=set)
    versions: dict[str, str] = field(default_factory=dict)
    topology: dict[str, Any] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"capabilities": sorted(self.capabilities), "versions": dict(sorted(self.versions.items())),
                "topology": self.topology, "notes": self.notes}


def _preflight(src: Sources, capability: str, label: str, call: Any) -> Any:
    """Run one cheap call; on failure mark the capability broken so its checks report ERROR at once."""
    try:
        value = call()
        event("preflight.ok", f"{label} answers.", system=label)
        return value
    except ValidatorError as exc:
        src.broken[capability] = str(exc)
        event("preflight.failed", f"{label} is not usable: {exc}", 40, system=label, error_code=exc.code)
        return None


def discover(cfg: Config, src: Sources) -> Discovery:
    """Find out which components exist, their versions and the topology; never raises."""
    found = Discovery()
    if src.vcenter is not None:
        found.capabilities.add("vcenter")
        vc = src.vcenter
        version = _preflight(src, "vcenter", "vCenter", lambda: vc.get("/api/appliance/system/version"))
        if version:
            found.versions["vcenter"] = f"{version.get('version', '?')} build {version.get('build', '?')}"
            supervisors = _preflight(src, "vcenter", "vCenter Workload Management",
                                     lambda: vc.items("/api/vcenter/namespace-management/clusters")) or []
            wanted = cfg.supervisor.vcenter_cluster if cfg.supervisor else None
            chosen = [s for s in supervisors if not wanted or wanted in (s.get("cluster"), s.get("cluster_name"))]
            if chosen:
                found.topology["supervisor_cluster"] = chosen[0].get("cluster")
                found.topology["supervisor_name"] = chosen[0].get("cluster_name")
                try:
                    detail = vc.get(f"/api/vcenter/namespace-management/clusters/{chosen[0].get('cluster')}")
                    found.topology["network_provider"] = detail.get("network_provider", "unknown")
                except ValidatorError:
                    found.topology["network_provider"] = "unknown"
            elif "vcenter" not in src.broken:
                found.notes.append("vCenter reports no Supervisor matching the configuration.")
    if src.nsx is not None:
        found.capabilities.add("nsx")
        nsx = src.nsx
        version = _preflight(src, "nsx", "NSX Manager", lambda: nsx.get("/api/v1/node/version"))
        if version:
            found.versions["nsx"] = str(version.get("product_version") or version.get("node_version", "?"))
    elif "NSX" in str(found.topology.get("network_provider", "")).upper():
        found.notes.append("The Supervisor uses NSX but no NSX endpoint is configured: NSX checks are skipped.")
    if src.avi is not None:
        found.capabilities.add("avi")
        avi = src.avi
        initial = _preflight(src, "avi", "Avi Controller", lambda: avi.get("/api/initial-data"))
        if initial:
            found.versions["avi"] = str(dig(initial, "version.Version", "?"))
            _preflight(src, "avi", "Avi Controller login", lambda: avi.get("/api/cluster/runtime"))
    found.topology["load_balancer"] = "avi" if src.avi is not None else (
        "nsx" if "NSX" in str(found.topology.get("network_provider", "")).upper() else "unknown")
    if src.supervisor is not None:
        found.capabilities.add("supervisor")
        sup = src.supervisor
        version = _preflight(src, "supervisor", "Supervisor API", lambda: sup.get("/version"))
        if version:
            found.versions["supervisor"] = str(version.get("gitVersion", "?"))
            try:
                zones = {dig(n, "metadata.labels", {}).get("topology.kubernetes.io/zone", "") for n in sup.items("/api/v1/nodes")}
                found.topology["supervisor_zones"] = sorted(z for z in zones if z)
            except ValidatorError:
                found.topology["supervisor_zones"] = []
    for name, source in src.clusters.items():
        key = f"cluster:{name}"
        version = _preflight(src, key, f"cluster {name}", lambda s=source: s.get("/version"))
        if version:
            found.versions[f"cluster/{name}"] = str(version.get("gitVersion", "?"))
    if cfg.clusters:
        found.capabilities.add("cluster")
    if src.registry is not None:
        found.capabilities.add("registry")
    for role in ("prometheus", "grafana"):
        if getattr(src, role) is not None:
            found.capabilities.add(role)
    if cfg.lifecycle.target_kubernetes_version:
        found.capabilities.add("target_version")
    return found
