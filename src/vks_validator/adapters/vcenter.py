"""vCenter access: vSphere Automation REST API plus pyVmomi for data REST does not expose.

Paths starting with ``vim:`` are served from pyVmomi and return plain dictionaries, so checks and
fixtures see one uniform interface:

* ``vim:hosts``     connection, maintenance mode, alarms, NTP servers, cluster
* ``vim:clusters``  HA, admission control, DRS, capacity and demand
* ``vim:vms``       name, power state, host (used for Supervisor and node VMs)
* ``vim:licenses``  licence name, edition, expiry
"""

from __future__ import annotations

import ssl
import threading
from typing import Any

from ..config import Endpoint
from ..errors import AdapterError, AuthError, EndpointError
from ..model import JSON
from .base import HttpSource, RateLimiter, tls_context


class VCenterSource(HttpSource):
    def __init__(self, cfg: Endpoint, timeout: float, retries: int, limiter: RateLimiter) -> None:
        self._tls = tls_context(cfg.ca_bundle, cfg.verify_tls)
        super().__init__("vcenter", cfg.base_url, verify=self._tls, timeout=timeout, retries=retries, limiter=limiter)
        self._cfg = cfg
        self._session = False
        self._si: Any = None
        self._vim_lock = threading.Lock()
        self._vim_cache: dict[str, Any] = {}

    # -- REST ---------------------------------------------------------------------------------
    def _login(self) -> None:
        response = self.request("POST", "/api/session", auth=(self._cfg.username, self._cfg.secret()))
        if response.status_code not in (200, 201):
            raise AuthError(f"vcenter: login failed (HTTP {response.status_code}).",
                            "Check the vCenter account; it needs the Read-only role propagated from the root.")
        self._client.headers["vmware-api-session-id"] = str(response.json())
        self._session = True

    def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        if path.startswith("vim:"):
            return self._vim(path)
        with self._lock:
            if not self._session:
                self._login()
        return super().get(path, params)

    def close(self) -> None:
        try:
            if self._session:
                self._client.delete("/api/session")
            if self._si is not None:
                from pyVim.connect import Disconnect

                Disconnect(self._si)  # type: ignore[no-untyped-call]
        except Exception:  # noqa: S110 - best effort logout
            pass
        super().close()

    # -- pyVmomi ------------------------------------------------------------------------------
    def _connect(self) -> Any:
        if self._si is None:
            from pyVim.connect import SmartConnect

            context: ssl.SSLContext
            if isinstance(self._tls, ssl.SSLContext):
                context = self._tls
            elif self._tls is False:
                context = ssl.create_default_context()
                context.check_hostname = False
                context.verify_mode = ssl.CERT_NONE
            else:
                context = ssl.create_default_context()
            try:
                self._si = SmartConnect(  # type: ignore[no-untyped-call]
                    host=self._cfg.host, port=self._cfg.port, user=self._cfg.username,
                    pwd=self._cfg.secret(), sslContext=context, httpConnectionTimeout=20)
            except OSError as exc:
                raise EndpointError(f"vcenter: cannot open the vSphere API session: {exc}.",
                                    "Check reachability of vCenter port 443 and the CA bundle.") from exc
            except Exception as exc:
                if type(exc).__name__ == "InvalidLogin":
                    raise AuthError("vcenter: the vSphere API rejected the credentials.",
                                    "Check the vCenter account and password.") from exc
                raise AdapterError(f"vcenter: vSphere API session failed: {type(exc).__name__}.") from exc
        return self._si

    def _objects(self, vim_type: Any) -> list[Any]:
        content = self._connect().RetrieveContent()
        view = content.viewManager.CreateContainerView(content.rootFolder, [vim_type], True)
        try:
            return list(view.view)
        finally:
            view.Destroy()

    def _vim(self, key: str) -> list[JSON]:
        with self._vim_lock:
            if key not in self._vim_cache:
                collector = {"vim:hosts": self._hosts, "vim:clusters": self._clusters,
                             "vim:vms": self._vms, "vim:licenses": self._licenses}.get(key)
                if collector is None:
                    raise AdapterError(f"vcenter: unknown inventory key {key}.")
                try:
                    self._vim_cache[key] = collector()
                except (AdapterError, AuthError, EndpointError):
                    raise
                except Exception as exc:
                    raise AdapterError(f"vcenter: reading {key} failed: {type(exc).__name__}: {exc}",
                                       "The account may lack read access to part of the inventory.") from exc
            return list(self._vim_cache[key])

    def _hosts(self) -> list[JSON]:
        from pyVmomi import vim

        hosts = []
        for host in self._objects(vim.HostSystem):
            ntp: list[str] = []
            config = host.config
            if config is not None and config.dateTimeInfo is not None and config.dateTimeInfo.ntpConfig is not None:
                ntp = list(config.dateTimeInfo.ntpConfig.server or [])
            alarms = [
                f"{state.alarm.info.name} ({state.overallStatus})"
                for state in (host.triggeredAlarmState or [])
                if str(state.overallStatus) in ("red", "yellow") and not state.acknowledged
            ]
            parent = host.parent
            hosts.append({
                "name": host.name, "cluster": parent.name if isinstance(parent, vim.ClusterComputeResource) else "",
                "connection_state": str(host.runtime.connectionState), "in_maintenance": bool(host.runtime.inMaintenanceMode),
                "overall_status": str(host.overallStatus), "alarms": alarms, "ntp_servers": ntp,
                "version": host.config.product.version if config is not None else "",
                "build": host.config.product.build if config is not None else "",
            })
        return hosts

    def _clusters(self) -> list[JSON]:
        from pyVmomi import vim

        clusters = []
        for cluster in self._objects(vim.ClusterComputeResource):
            das, drs = cluster.configurationEx.dasConfig, cluster.configurationEx.drsConfig
            usage = getattr(cluster.summary, "usageSummary", None)
            policy = das.admissionControlPolicy if das is not None else None
            clusters.append({
                "name": cluster.name, "overall_status": str(cluster.overallStatus),
                "num_hosts": int(cluster.summary.numHosts), "num_effective_hosts": int(cluster.summary.numEffectiveHosts),
                "ha_enabled": bool(das.enabled) if das is not None else False,
                "admission_control_enabled": bool(das.admissionControlEnabled) if das is not None else False,
                "failover_level": int(getattr(policy, "failoverLevel", 0) or 0) if policy is not None else 0,
                "drs_enabled": bool(drs.enabled) if drs is not None else False,
                "drs_behavior": str(drs.defaultVmBehavior) if drs is not None else "",
                "cpu_capacity_mhz": int(usage.totalCpuCapacityMhz) if usage is not None else 0,
                "cpu_demand_mhz": int(usage.cpuDemandMhz) if usage is not None else 0,
                "mem_capacity_mb": int(usage.totalMemCapacityMB) if usage is not None else 0,
                "mem_demand_mb": int(usage.memDemandMB) if usage is not None else 0,
            })
        return clusters

    def _vms(self) -> list[JSON]:
        from pyVmomi import vim

        return [
            {"name": vm.name, "power_state": str(vm.runtime.powerState),
             "host": vm.runtime.host.name if vm.runtime.host is not None else ""}
            for vm in self._objects(vim.VirtualMachine)
        ]

    def _licenses(self) -> list[JSON]:
        licenses = []
        for lic in self._connect().RetrieveContent().licenseManager.licenses or []:
            expiry = next((str(p.value) for p in (lic.properties or []) if p.key == "expirationDate"), "")
            licenses.append({"name": lic.name, "edition": lic.editionKey, "expires": expiry,
                             "evaluation": "eval" in (lic.editionKey or "").lower() or lic.name == "Evaluation Mode"})
        return licenses
