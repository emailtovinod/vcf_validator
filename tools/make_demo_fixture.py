#!/usr/bin/env python3
"""Regenerates src/vks_validator/data/fixtures/demo.yaml (the data behind `vks-validator demo`).

The fixture describes an invented site with a handful of deliberate findings so that the demo
report shows every result type. Run: python tools/make_demo_fixture.py
"""

from __future__ import annotations

import base64
import copy
from datetime import UTC, datetime, timedelta
from pathlib import Path

import yaml
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
REG = "harbor.demo.example"
ISO = "%Y-%m-%dT%H:%M:%SZ"


def ago(**kw: float) -> str:
    return (NOW - timedelta(**kw)).strftime(ISO)


def ca_bundle() -> str:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "demo-webhook-ca")])
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(1000).not_valid_before(NOW - timedelta(days=100)).not_valid_after(NOW + timedelta(days=900))
            .sign(key, hashes.SHA256()))
    return base64.b64encode(cert.public_bytes(serialization.Encoding.PEM)).decode()


def cond(kind: str = "Ready", status: str = "True", message: str = "") -> dict:
    return {"type": kind, "status": status, "message": message}


def node(name: str, cp: bool, pool: str, host_cidr: int, version: str = "v1.33.4+vmware.1") -> dict:
    labels = {"kubernetes.io/hostname": name}
    taints = []
    if cp:
        labels["node-role.kubernetes.io/control-plane"] = ""
        taints = [{"key": "node-role.kubernetes.io/control-plane", "effect": "NoSchedule"}]
    else:
        labels["run.tanzu.vmware.com/node-pool"] = pool
    return {
        "metadata": {"name": name, "labels": labels},
        "spec": {"podCIDR": f"192.168.{host_cidr}.0/24", "taints": taints},
        "status": {
            "conditions": [cond(), cond("DiskPressure", "False"), cond("MemoryPressure", "False"),
                           cond("PIDPressure", "False"), cond("NetworkUnavailable", "False")],
            "allocatable": {"cpu": "3800m", "memory": "15Gi", "pods": "110"},
            "capacity": {"cpu": "4", "memory": "16Gi", "pods": "110"},
            "nodeInfo": {"kubeletVersion": version, "osImage": "VMware Photon OS/Linux", "kernelVersion": "6.1.141-1.ph5",
                         "containerRuntimeVersion": "containerd://1.7.27"},
        },
    }


def pod(ns: str, name: str, node_name: str, image: str, *, restarts: int = 0, owner: str | None = "rs", labels: dict | None = None,
        spec_extra: dict | None = None, phase: str = "Running", cpu: str = "200m", mem: str = "512Mi") -> dict:
    meta: dict = {"namespace": ns, "name": name, "labels": labels or {}}
    if owner:
        meta["ownerReferences"] = [{"kind": "ReplicaSet", "name": owner}]
    spec = {"nodeName": node_name, "containers": [{"name": "main", "image": image,
                                                   "resources": {"requests": {"cpu": cpu, "memory": mem}}}]}
    spec.update(spec_extra or {})
    return {"metadata": meta, "spec": spec,
            "status": {"phase": phase, "conditions": [cond()], "containerStatuses": [{"restartCount": restarts, "state": {"running": {}}}]}}


def workload(name: str, ns: str, ready: int, desired: int, image: str, daemon: bool = False) -> dict:
    status = ({"numberReady": ready, "desiredNumberScheduled": desired} if daemon else {"readyReplicas": ready})
    return {"metadata": {"name": name, "namespace": ns},
            "spec": {"replicas": desired, "template": {"spec": {"containers": [{"image": image}]}}}, "status": status}


def cluster(name: str, ns: str, octet: int, *, healthy: bool) -> tuple[dict, dict, list[dict]]:
    """Return (guest cluster API data, Supervisor objects for it, vCenter VMs)."""
    cps = [f"{name}-cp-{s}" for s in ("7k2xq", "m9d4t", "q3w8z")]
    workers = [f"{name}-np1-{s}" for s in ("a1b2c", "d3e4f", "g5h6j")]
    nodes = [node(n, True, "", i) for i, n in enumerate(cps)] + [node(n, False, "np1", 10 + i) for i, n in enumerate(workers)]
    img = f"{REG}/vks"
    pods = [pod("kube-system", f"etcd-{n}", n, f"{img}/etcd:3.5.21", owner=None, labels={"component": "etcd"}) for n in cps]
    for p in pods:
        p["metadata"]["annotations"] = {"kubernetes.io/config.mirror": "x"}
    for comp in ("kube-scheduler", "kube-controller-manager"):
        for n in cps:
            mirror = pod("kube-system", f"{comp}-{n}", n, f"{img}/{comp}:v1.33.4", owner=None, labels={"component": comp}, restarts=1)
            mirror["metadata"]["annotations"] = {"kubernetes.io/config.mirror": "x"}
            pods.append(mirror)
    pods += [pod("kube-system", f"coredns-{i}", workers[i], f"{img}/coredns:v1.12.1") for i in range(2)]
    pods += [pod("shop", f"web-{i}", workers[i % 3], f"{REG}/apps/web:2.8.1", owner="web") for i in range(3)]
    pods.append(pod("kube-system", "node-debug", workers[0], f"{REG}/tools/debug:1.4", owner="node-debug",
                    spec_extra={"hostNetwork": True}))
    pods.append(pod("monitoring", "node-exporter-x7", workers[1], f"{REG}/obs/node-exporter:v1.9.1", owner="node-exporter",
                    spec_extra={"hostPID": True, "volumes": [{"name": "root", "hostPath": {"path": "/"}}]}))
    namespaces = [{"metadata": {"name": n, "labels": lab}} for n, lab in (
        ("default", {}), ("kube-system", {}), ("vmware-system-csi", {}), ("avi-system", {}), ("tkg-system", {}),
        ("shop", {"pod-security.kubernetes.io/enforce": "restricted"}),
        ("monitoring", {"pod-security.kubernetes.io/enforce": "privileged"}))]
    netpols = [{"metadata": {"namespace": n, "name": "default-deny"}, "spec": {"podSelector": {}, "policyTypes": ["Ingress"]}}
               for n in ("shop", "monitoring")]
    deployments = [workload("web", "shop", 3, 3, f"{REG}/apps/web:2.8.1"),
                   workload("coredns", "kube-system", 2, 2, f"{img}/coredns:v1.12.1")]
    pdbs = [{"metadata": {"namespace": "shop", "name": "web"}, "status": {"disruptionsAllowed": 1, "expectedPods": 3}}]
    events: list[dict] = []
    vm_hosts = ["esx01", "esx02", "esx03", "esx01", "esx02", "esx04"]
    if not healthy:
        namespaces.append({"metadata": {"name": "payments", "labels": {"pod-security.kubernetes.io/enforce": "baseline"}}})
        pods += [pod("payments", f"ledger-{i}", workers[i], f"{REG}/apps/ledger:5.0.2", owner="ledger") for i in range(2)]
        pods.append(pod("payments", "migrate-job", workers[2], f"{REG}/apps/ledger:latest", owner=None))
        deployments += [workload("ledger", "payments", 2, 2, f"{REG}/apps/ledger:5.0.2"),
                        workload("reports", "payments", 1, 1, f"{REG}/apps/reports:1.2.0")]
        pdbs.append({"metadata": {"namespace": "payments", "name": "ledger"}, "status": {"disruptionsAllowed": 0, "expectedPods": 2}})
        events.append({"type": "Warning", "reason": "FailedScheduling", "count": 14, "lastTimestamp": ago(hours=3),
                       "message": "0/6 nodes are available: 3 Insufficient memory.",
                       "involvedObject": {"kind": "Pod", "namespace": "payments", "name": "reports-6d5f-abcde"}})
        vm_hosts = ["esx01", "esx02", "esx03", "esx04", "esx04", "esx02"]
    hook = {"metadata": {"name": "cert-manager-webhook"}, "webhooks": [{
        "name": "webhook.cert-manager.io", "failurePolicy": "Fail",
        "clientConfig": {"service": {"namespace": "cert-manager", "name": "cert-manager-webhook"}, "caBundle": CA}}]}
    readyz = "\n".join(f"[+]{c} ok" for c in ("ping", "log", "etcd", "etcd-readiness", "informer-sync",
                                                 "poststarthook/start-apiextensions-controllers", "shutdown")) + "\nreadyz check passed\n"
    metrics = ('# HELP apiserver_requested_deprecated_apis Gauge of deprecated APIs that have been requested\n'
               'apiserver_requested_deprecated_apis{group="flowcontrol.apiserver.k8s.io",removed_release="1.32",'
               'resource="flowschemas",subresource="",version="v1beta3"} 0\n')
    if not healthy:
        metrics += ('apiserver_requested_deprecated_apis{group="admissionregistration.k8s.io",removed_release="1.34",'
                    'resource="validatingadmissionpolicies",subresource="",version="v1beta1"} 1\n')
    pkgs = [{"metadata": {"namespace": "tkg-system", "name": n}, "spec": {"packageRef": {"refName": f"{n}.vsphere.vmware.com"}},
             "status": {"version": v, "conditions": [cond("ReconcileSucceeded")]}}
            for n, v in (("cert-manager", "1.17.2"), ("contour", "1.30.2"), ("fluent-bit", "3.2.4"), ("prometheus", "3.2.1"))]
    api = {
        "server-url": f"https://10.20.{octet}.10:6443",
        "/version": {"gitVersion": "v1.33.4+vmware.1"},
        "/readyz": "ok", "/readyz/etcd": "ok", "/readyz?verbose": readyz, "/metrics": metrics,
        "/api/v1/nodes": {"items": nodes}, "/api/v1/pods": {"items": pods},
        "/api/v1/namespaces/kube-system/pods": {"items": [p for p in pods if p["metadata"]["namespace"] == "kube-system"]},
        "/api/v1/namespaces": {"items": namespaces},
        "/apis/apps/v1/deployments": {"items": deployments},
        "/apis/apps/v1/namespaces/kube-system/deployments": {"items": [
            workload("coredns", "kube-system", 2, 2, f"{img}/coredns:v1.12.1"),
            workload("metrics-server", "kube-system", 1, 1, f"{img}/metrics-server:v0.7.2"),
            workload("antrea-controller", "kube-system", 1, 1, f"{img}/antrea:v2.3.0")]},
        "/apis/apps/v1/namespaces/kube-system/daemonsets": {"items": [
            workload("kube-proxy", "kube-system", 6, 6, f"{img}/kube-proxy:v1.33.4", daemon=True),
            workload("antrea-agent", "kube-system", 6, 6, f"{img}/antrea:v2.3.0", daemon=True)]},
        "/apis/apps/v1/namespaces/vmware-system-csi/deployments": {"items": [
            workload("vsphere-csi-controller", "vmware-system-csi", 2, 2, f"{img}/csi/pvcsi:v3.5.0")]},
        "/apis/apps/v1/namespaces/vmware-system-csi/daemonsets": {"items": [
            workload("vsphere-csi-node", "vmware-system-csi", 6, 6, f"{img}/csi/pvcsi:v3.5.0", daemon=True)]},
        "/apis/apps/v1/namespaces/vmware-system-cloud-provider/deployments": {"items": [
            workload("guest-cluster-cloud-provider", "vmware-system-cloud-provider", 1, 1, f"{img}/cloud-provider:v1.33.0")]},
        "/apis/apps/v1/namespaces/avi-system/statefulsets": {"items": [workload("ako", "avi-system", 1, 1, f"{REG}/avi/ako:1.13.2")]},
        "/apis/coordination.k8s.io/v1/namespaces/kube-system/leases": {"items": [
            {"metadata": {"name": n}, "spec": {"holderIdentity": f"{cps[0]}_abc", "renewTime": ago(seconds=4)}}
            for n in ("kube-scheduler", "kube-controller-manager")]},
        "/apis/metrics.k8s.io/v1beta1/nodes": {"items": [
            {"metadata": {"name": n["metadata"]["name"]}, "usage": {"cpu": "1300m", "memory": "7Gi"}} for n in nodes]},
        "/apis/apiregistration.k8s.io/v1/apiservices/v1beta1.metrics.k8s.io": {"status": {"conditions": [cond("Available")]}},
        "/apis/packaging.carvel.dev/v1alpha1/packageinstalls": {"items": pkgs},
        "/apis/packaging.carvel.dev/v1alpha1/packagerepositories": {"items": [{
            "metadata": {"namespace": "tkg-system", "name": "standard"},
            "spec": {"fetch": {"imgpkgBundle": {"image": f"{REG}/packages/standard/repo:v2025.10.1"}}},
            "status": {"conditions": [cond("ReconcileSucceeded")]}}]},
        "/apis/storage.k8s.io/v1/storageclasses": {"items": [
            {"metadata": {"name": "vsan-default", "annotations": {"storageclass.kubernetes.io/is-default-class": "true"}},
             "provisioner": "csi.vsphere.vmware.com"},
            {"metadata": {"name": "vsan-raid5"}, "provisioner": "csi.vsphere.vmware.com"}]},
        "/api/v1/persistentvolumes": {"items": [{"metadata": {"name": "pvc-1a2b"}, "status": {"phase": "Bound"}}]},
        "/api/v1/persistentvolumeclaims": {"items": [{"metadata": {"namespace": "shop", "name": "data"}, "status": {"phase": "Bound"}}]},
        "/apis/networking.k8s.io/v1/networkpolicies": {"items": netpols},
        "/apis/rbac.authorization.k8s.io/v1/clusterrolebindings": {"items": [
            {"metadata": {"name": "cluster-admin"}, "roleRef": {"name": "cluster-admin"},
             "subjects": [{"kind": "Group", "name": "system:masters"}]},
            {"metadata": {"name": "platform-admins"}, "roleRef": {"name": "cluster-admin"},
             "subjects": [{"kind": "Group", "name": "sso:platform-admins@demo.example"}]},
            {"metadata": {"name": "system:public-info-viewer"}, "roleRef": {"name": "system:public-info-viewer"},
             "subjects": [{"kind": "Group", "name": "system:unauthenticated"}]}]},
        "/apis/rbac.authorization.k8s.io/v1/clusterroles": {"items": [
            {"metadata": {"name": "cluster-admin"}, "rules": [{"verbs": ["*"], "resources": ["*"]}]},
            {"metadata": {"name": "view"}, "rules": [{"verbs": ["get", "list", "watch"], "resources": ["pods"]}]}]},
        "/api/v1/events": {"items": events},
        "/apis/policy/v1/poddisruptionbudgets": {"items": pdbs},
        "/apis/velero.io/v1/backups": {"items": [
            {"metadata": {"name": "daily-20261212"}, "status": {"phase": "Completed", "completionTimestamp": ago(hours=7)}}]},
        "/apis/admissionregistration.k8s.io/v1/validatingwebhookconfigurations": {"items": [hook]},
        "/apis/admissionregistration.k8s.io/v1/mutatingwebhookconfigurations": {"items": []},
        "/api/v1/namespaces/cert-manager/endpoints/cert-manager-webhook": {"subsets": [{"addresses": [{"ip": "192.168.11.7"}]}]},
    }
    capi = "cluster.x-k8s.io/v1beta1"
    sup = {
        f"/apis/{capi}/namespaces/{ns}/clusters/{name}": {
            "metadata": {"name": name, "namespace": ns},
            "spec": {"clusterNetwork": {"pods": {"cidrBlocks": ["192.168.0.0/16"]}, "services": {"cidrBlocks": ["10.96.0.0/12"]}},
                     "topology": {"version": "v1.33.4+vmware.1", "variables": [
                         {"name": "osConfiguration", "value": {"trust": {"additionalTrustedCAs": [{"caCert": {"content": "..."}}]}}}]}},
            "status": {"conditions": [cond()]}},
        f"/apis/controlplane.{capi}/namespaces/{ns}/kubeadmcontrolplanes": {"items": [
            {"metadata": {"name": f"{name}-cp"}, "spec": {"clusterName": name, "replicas": 3, "version": "v1.33.4+vmware.1"},
             "status": {"readyReplicas": 3}}]},
        f"/apis/{capi}/namespaces/{ns}/machinedeployments": {"items": [
            {"metadata": {"name": f"{name}-np1"}, "status": {"readyReplicas": 3},
             "spec": {"clusterName": name, "replicas": 3, "template": {"spec": {"version": "v1.33.4+vmware.1"}}}}]},
        f"/apis/{capi}/namespaces/{ns}/machines": {"items": [
            {"metadata": {"name": n}, "spec": {"clusterName": name, "providerID": f"vsphere://4230-{i}"},
             "status": {"phase": "Running", "nodeRef": {"name": n}}} for i, n in enumerate(cps + workers)]},
        f"/apis/{capi}/namespaces/{ns}/machinehealthchecks": {"items": [
            {"metadata": {"name": f"{name}-np1"}, "spec": {"clusterName": name, "unhealthyConditions": [
                {"type": "Ready", "status": "False", "timeout": "5m"}, {"type": "Ready", "status": "Unknown", "timeout": "5m"}]}}]},
    }
    vms = [{"name": n, "power_state": "poweredOn", "host": f"{h}.demo.example"} for n, h in zip(cps + workers, vm_hosts, strict=False)]
    return api, sup, vms


def tls_ok(days: int = 320, protocol: str = "TLSv1.3", cipher: str = "TLS_AES_256_GCM_SHA384") -> dict:
    return {"verified": True, "verify_error": "", "days_left": days, "not_after": (NOW + timedelta(days=days)).date().isoformat(),
            "subject": "CN=demo", "protocol": protocol, "cipher": cipher, "legacy_accepted": []}


CA = ca_bundle()
c1, s1, v1 = cluster("prod-01", "team-a", 1, healthy=True)
c2, s2, v2 = cluster("prod-02", "team-b", 2, healthy=False)

sup_nodes = [node(f"4230a{i}0supervisor", True, "", 200 + i, "v1.32.6+vmware.1") for i in range(3)]
sup_pods = [pod(ns, name, sup_nodes[i % 3]["metadata"]["name"], f"{REG}/supervisor/{name.rsplit('-', 1)[0]}:1.0", restarts=r)
            for i, (ns, name, r) in enumerate((
                ("kube-system", "coredns-a", 0), ("vmware-system-capw", "capi-controller-manager-a", 1),
                ("vmware-system-capw", "capv-controller-manager-a", 0), ("vmware-system-vmop", "vmware-system-vmop-controller-manager-a", 2),
                ("svc-tkg-domain-c8", "vmware-system-tkg-controller-manager-a", 0), ("vmware-system-ako", "ako-0", 0)))]
supervisor = {
    "server-url": "https://10.20.0.2:6443", "/version": {"gitVersion": "v1.32.6+vmware.1"}, "/readyz": "ok", "/livez": "ok",
    "/api/v1/nodes": {"items": sup_nodes}, "/api/v1/pods": {"items": sup_pods},
    "/apis/run.tanzu.vmware.com/v1alpha3/tanzukubernetesreleases": {"items": [
        {"metadata": {"name": f"v{v}---vmware.1-fips"}, "spec": {"version": f"v{v}+vmware.1"},
         "status": {"conditions": [cond(), cond("Compatible")]}} for v in ("1.32.6", "1.33.4", "1.34.1")]},
    "/apis/admissionregistration.k8s.io/v1/validatingwebhookconfigurations": {"items": [
        {"metadata": {"name": "capi-validating-webhook-configuration"},
         "webhooks": [{"name": "validation.cluster.cluster.x-k8s.io", "clientConfig": {"caBundle": CA}}]}]},
    "/apis/admissionregistration.k8s.io/v1/mutatingwebhookconfigurations": {"items": []},
    **s1, **s2,
}

vcenter = {
    "/api/appliance/system/version": {"version": "9.0.1.0", "build": "24957454"},
    **{f"/api/appliance/health/{p}": "green" for p in ("system", "load", "mem", "storage", "database-storage", "swap")},
    "/api/vcenter/services": {n: {"state": "STARTED", "health": "HEALTHY"} for n in ("vpxd", "wcp", "vsphere-ui")},
    "/api/vcenter/namespace-management/clusters": [
        {"cluster": "domain-c8", "cluster_name": "wld01-cl01", "config_status": "RUNNING", "kubernetes_status": "READY"}],
    "/api/vcenter/namespace-management/clusters/domain-c8": {
        "config_status": "RUNNING", "kubernetes_status": "READY", "network_provider": "NSXT_CONTAINER_PLUGIN",
        "api_server_cluster_endpoint": "10.20.0.2", "messages": []},
    "/api/vcenter/namespace-management/clusters/domain-c8/supervisor-services": [
        {"supervisor_service": s, "config_status": "CONFIGURED", "current_version": v, "desired_version": v}
        for s, v in (("tkg.vsphere.vmware.com", "3.4.0"), ("harbor.tanzu.vmware.com", "2.13.1"), ("velero.vsphere.vmware.com", "1.8.1"))],
    **{f"/api/vcenter/namespaces/instances/{ns}": {
        "config_status": "RUNNING", "storage_specs": [{"policy": "vsan-default"}],
        "vm_service_spec": {"vm_classes": ["best-effort-large", "guaranteed-large"]},
        "access_list": [{"subject": f"{ns}-admins", "role": "OWNER"}]} for ns in ("team-a", "team-b")},
    "/api/appliance/ntp": ["ntp1.demo.example", "ntp2.demo.example"], "/api/appliance/timesync": "NTP",
    "/api/vcenter/datastore": [{"datastore": "datastore-21", "name": "wld01-vsan", "type": "VSAN",
                                "free_space": 42_000_000_000_000, "capacity": 80_000_000_000_000}],
    "/api/appliance/recovery/backup/schedules": {"default": {"enable": True}},
    "/api/appliance/recovery/backup/job/details": {"20261212-010000": {"status": "SUCCEEDED", "end_time": ago(hours=7, minutes=48)}},
    "/api/appliance/local-accounts": ["root"],
    "/api/appliance/local-accounts/root": {"enabled": True, "password_expires_at": (NOW + timedelta(days=79)).strftime(ISO)},
    "/api/appliance/logging/forwarding": [{"hostname": "logs.demo.example", "port": 6514, "protocol": "TLS"}],
    "vim:hosts": [{"name": f"esx0{i}.demo.example", "cluster": "wld01-cl01", "connection_state": "connected", "in_maintenance": False,
                   "overall_status": "green", "alarms": [], "ntp_servers": ["ntp1.demo.example"], "version": "9.0.1", "build": "24957456"}
                  for i in range(1, 5)],
    "vim:clusters": [{"name": "wld01-cl01", "overall_status": "green", "num_hosts": 4, "num_effective_hosts": 4, "ha_enabled": True,
                      "admission_control_enabled": True, "failover_level": 1, "drs_enabled": True, "drs_behavior": "fullyAutomated",
                      "cpu_capacity_mhz": 400000, "cpu_demand_mhz": 180000, "mem_capacity_mb": 2048000, "mem_demand_mb": 1100000}],
    "vim:vms": [{"name": f"SupervisorControlPlaneVM ({i})", "power_state": "poweredOn", "host": f"esx0{i}.demo.example"}
                for i in range(1, 4)] + v1 + v2,
    "vim:licenses": [{"name": "VMware Cloud Foundation 9", "edition": "vcf.cpucore", "expires": "", "evaluation": False}],
}

segments = [{"id": f"seg-{n}", "display_name": f"seg-{n}", "path": f"/infra/segments/seg-{n}"} for n in ("team-a", "team-b", "sup-mgmt")]
nsx = {
    "/api/v1/node/version": {"product_version": "9.0.1.0.24952114"},
    "/api/v1/cluster/status": {
        "mgmt_cluster_status": {"status": "STABLE", "online_nodes": [{"uuid": f"m{i}"} for i in range(3)]},
        "control_cluster_status": {"status": "STABLE"},
        "detailed_cluster_status": {"groups": [{"group_type": t, "group_status": "STABLE"} for t in ("DATASTORE", "MANAGER", "POLICY")]}},
    "/api/v1/transport-nodes/state": {"results": [{"transport_node_id": f"tn-{i}", "state": "success"} for i in range(6)]},
    "/api/v1/transport-zones/transport-node-status": {"results": [
        {"node_uuid": f"tn-{i}", "node_display_name": n, "status": "UP", "tunnel_status": {"status": "UP", "up_count": 5, "down_count": 0}}
        for i, n in enumerate(["esx01", "esx02", "esx03", "esx04", "edge01", "edge02"])]},
    "/api/v1/global-configs/SwitchingGlobalConfig": {"physical_uplink_mtu": 1700, "remote_tunnel_physical_mtu": 1700},
    "/api/v1/edge-clusters": {"results": [{"id": "ec-1", "display_name": "wld01-edge-cluster"}]},
    "/api/v1/edge-clusters/ec-1/status": {"edge_cluster_status": "UP", "member_status": [
        {"transport_node_id": "edge01", "status": "UP"}, {"transport_node_id": "edge02", "status": "UP"}]},
    "/policy/api/v1/infra/tier-0s": {"results": [{"id": "wld01-t0", "path": "/infra/tier-0s/wld01-t0"}]},
    "/policy/api/v1/infra/realized-state/status": {"consolidated_status": {"consolidated_status": "SUCCESS"}},
    "/policy/api/v1/infra/tier-0s/wld01-t0/locale-services": {"results": [{"id": "default"}]},
    "/policy/api/v1/infra/tier-0s/wld01-t0/locale-services/default/bgp/neighbors": {"results": [{"id": "tor-a"}, {"id": "tor-b"}]},
    **{f"/policy/api/v1/infra/tier-0s/wld01-t0/locale-services/default/bgp/neighbors/{n}/status": {"results": [
        {"neighbor_address": a, "connection_state": "ESTABLISHED"}]} for n, a in (("tor-a", "172.16.10.1"), ("tor-b", "172.16.11.1"))},
    "/policy/api/v1/infra/segments": {"results": segments},
    "/api/v1/pools/ip-pools": {"results": [
        {"display_name": "sup-ingress", "pool_usage": {"total_ids": 126, "allocated_ids": 109, "free_ids": 17}},
        {"display_name": "sup-egress", "pool_usage": {"total_ids": 126, "allocated_ids": 31, "free_ids": 95}}]},
    "/policy/api/v1/infra/domains/default/security-policies": {"results": [{"id": "sup-system"}, {"id": "ops-temp"}]},
    "/policy/api/v1/infra/domains/default/security-policies/sup-system/rules": {"results": [
        {"id": "allow-dns", "display_name": "allow-dns", "action": "ALLOW", "source_groups": ["ANY"],
         "destination_groups": ["/infra/domains/default/groups/dns"], "services": ["/infra/services/DNS"]}]},
    "/policy/api/v1/infra/domains/default/security-policies/ops-temp/rules": {"results": [
        {"id": "migration", "display_name": "temporary migration access", "action": "ALLOW", "source_groups": ["ANY"],
         "destination_groups": ["ANY"], "services": ["ANY"]}]},
    "/policy/api/v1/infra/lb-services": {"results": []},
    "/api/v1/alarms": {"results": [{"severity": "MEDIUM", "feature_name": "password_management", "event_type": "password_expiration_approaching",
                                    "summary": "Password for audit user expires in 25 days"}]},
    "/api/v1/trust-management/certificates": {"results": [
        {"display_name": "nsx-api", "used_by": [{"service_types": ["API"]}],
         "details": [{"not_after": int((NOW + timedelta(days=410)).timestamp() * 1000)}]}]},
    "/api/v1/cluster/backups/history": {"cluster_backup_statuses": [
        {"success": True, "end_time": int((NOW - timedelta(hours=5)).timestamp() * 1000)}]},
    "/api/v1/node/services/ntp": {"service_properties": {"servers": ["ntp1.demo.example"]}},
    "/api/v1/licenses": {"results": [{"description": "VCF NSX", "is_eval": False, "is_expired": False}]},
    "/api/v1/node/users": {"results": [{"username": "admin", "password_change_frequency": 90, "last_password_change": 12},
                                       {"username": "audit", "password_change_frequency": 90, "last_password_change": 65}]},
    "/api/v1/node/services/syslog/exporters": {"results": [{"exporter_name": "central", "server": "logs.demo.example"}]},
}

vs = [{"config": {"name": f"vs-{i:02d}"}, "runtime": {"oper_status": {"state": "OPER_UP"}}, "health_score": {"health_score": 100}}
      for i in range(1, 13)]
vs += [{"config": {"name": "ingress-prod"}, "runtime": {"oper_status": {"state": "OPER_UP"}}, "health_score": {"health_score": 41}},
       {"config": {"name": "ako-api"}, "runtime": {"oper_status": {"state": "OPER_DOWN"}}, "health_score": {"health_score": 0}}]
avi = {
    "/api/initial-data": {"version": {"Version": "31.1.2", "build": 9193}},
    "/api/cluster/runtime": {"cluster_state": {"state": "CLUSTER_UP_HA_ACTIVE"}, "node_states": [
        {"name": f"avi0{i}", "state": "CLUSTER_ACTIVE", "role": "CLUSTER_LEADER" if i == 1 else "CLUSTER_FOLLOWER"} for i in (1, 2, 3)]},
    "/api/cloud-inventory": {"results": [{"config": {"name": "nsx-cloud", "vtype": "CLOUD_NSXT"},
                                           "status": {"state": "CLOUD_STATE_PLACEMENT_READY"}}]},
    "/api/serviceenginegroup": {"results": [{"name": "sup-seg", "ha_mode": "HA_MODE_SHARED_PAIR", "max_se": 4, "buffer_se": 1,
                                             "min_scaleout_per_vs": 2}]},
    "/api/serviceengine-inventory": {"results": [
        {"config": {"name": f"se-{i}"}, "runtime": {"oper_status": {"state": "OPER_UP"}, "version": "31.1.2(9193)"}} for i in (1, 2)]},
    "/api/virtualservice-inventory": {"results": vs},
    "/api/pool-inventory": {"results": [
        {"config": {"name": "ingress-prod-pool"}, "runtime": {"num_servers_up": 1, "num_servers_enabled": 3}},
        {"config": {"name": "sup-api-pool"}, "runtime": {"num_servers_up": 3, "num_servers_enabled": 3}}]},
    "/api/networkruntime": {"results": [{"name": "vip-net", "subnet_runtime": [{"total_ip_count": 200, "used_ip_count": 64}]}]},
    "/api/sslkeyandcertificate": {"results": [
        {"name": "System-Default-Portal-Cert", "certificate": {"not_after": (NOW + timedelta(days=500)).strftime("%Y-%m-%d %H:%M:%S")}}]},
    "/api/alert": {"results": [{"level": "ALERT_MEDIUM", "obj_name": "se-2", "summary": "SE CPU above 70%"}]},
    "/api/systemconfiguration": {"ntp_configuration": {"ntp_servers": [{"server": {"addr": "ntp1.demo.example"}}]},
                                 "dns_configuration": {"server_list": [{"addr": "10.10.0.53"}]}},
    "/api/scheduler": {"results": [{"name": "Default-Scheduler", "enabled": True, "scheduler_action": "SCHEDULER_ACTION_BACKUP"}]},
    "/api/alertsyslogconfig": {"results": [{"name": "central"}]},
}

hosts = {"vcenter": "vc01.demo.example", "nsx": "nsx01.demo.example", "avi": "avi01.demo.example", "registry": REG}
probes = {}
for i, (role, host) in enumerate(hosts.items()):
    probes[f"dns:{host}"] = {"addresses": [f"10.10.0.{11 + i}"], "reverse": {f"10.10.0.{11 + i}": host}, "error": ""}
    probes[f"tls:{host}:443"] = tls_ok(21, "TLSv1.2", "ECDHE-RSA-AES256-GCM-SHA384") if role == "nsx" else tls_ok()
    if role != "registry":
        probes[f"http:https://{host}/"] = {"status": 200, "ms": 40, "error": "", "skew_s": 0.4}
for ip in ("10.20.0.2", "10.20.1.10", "10.20.2.10"):
    probes[f"tls:{ip}:6443"] = tls_ok(290)
probes["http:https://apps.demo.example/healthz"] = {"status": 200, "ms": 62, "error": "", "skew_s": 0.2}

fixture = {
    "now": NOW.strftime(ISO), "vcenter": vcenter, "nsx": nsx, "avi": avi, "supervisor": supervisor,
    "clusters": {"prod-01": c1, "prod-02": c2},
    "registry": {"ping": 401, "manifests": ["vks/kube-apiserver@v1.34.1", "vks/etcd@3.6.4", "vks/coredns@v1.12.3",
                                            "vks/antrea@sha256:" + "ab" * 32],
                 "/api/v2.0/robots": [{"name": "robot$vks-pull", "expires_at": int((NOW + timedelta(days=200)).timestamp()), "disable": False}]},
    "prometheus": {"/api/v1/targets": {"data": {"activeTargets": [
        {"labels": {"job": j}, "health": "up", "scrapeUrl": f"http://{j}:9100/metrics"} for j in ("apiserver", "kubelet", "node-exporter")]}},
        "/api/v1/status/flags": {"data": {"storage.tsdb.retention.time": "30d"}}},
    "grafana": {"/api/search": [{"title": t} for t in ("Kubernetes / API server", "Kubernetes / Nodes")]},
    "probes": probes,
}

HEADER = ("# Demo fixture for `vks-validator demo`. GENERATED by tools/make_demo_fixture.py - do not edit by hand.\n"
          "# An invented site with deliberate findings; nothing here describes a real environment.\n")
out = Path(__file__).resolve().parents[1] / "src/vks_validator/data/fixtures/demo.yaml"


class Dumper(yaml.SafeDumper):
    def ignore_aliases(self, data: object) -> bool:
        return True


out.write_text(HEADER + yaml.dump(copy.deepcopy(fixture), Dumper=Dumper, sort_keys=False, width=140), encoding="utf-8")
print(f"wrote {out} ({out.stat().st_size // 1024} KiB)")
