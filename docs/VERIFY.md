# Assumptions to verify before first use

**Status: nothing in this tool has been run against a live VCF, NSX or Avi system.** The checks were
developed from the requirement document and product API knowledge, and tested against recorded
sample responses. Product APIs differ between releases, and this document is the complete list of
what must be confirmed on your release before a report is used for a promotion decision.

How to use it: for each item, run the confirmation from the jump host with the validator's own
service account, compare with the "Assumed" column, and record the result. Where your site
differs, set the override shown. An item that cannot be confirmed means the listed checks must be
verified by hand until it is.

If an assumption is wrong, the tool does not pass silently: a wrong path gives ERROR `VKS-E221`
(HTTP 404), a missing permission gives ERROR `VKS-E210`, and a missing object gives a FAIL that
names what was expected.

Shell variables used below: `VC`, `NSX`, `AVI`, `HARBOR` (FQDNs), `KC` (a cluster kubeconfig),
`SKC` (the Supervisor kubeconfig).

## Priority 1: confirm before the first run

| # | Area | Assumed | Used by | Confirm with | Override |
|---|---|---|---|---|---|
| S-1 | Kubernetes release objects on the Supervisor | Served at `/apis/run.tanzu.vmware.com/v1alpha3/tanzukubernetesreleases` | SUP-06, LCM-01 | `kubectl --kubeconfig $SKC api-resources \| grep -i -e kubernetesrelease -e tkr` | `components.api_paths.kubernetes_releases` |
| S-2 | Cluster API version | `cluster.x-k8s.io/v1beta1` and `controlplane.cluster.x-k8s.io/v1beta1` are served | CP-01, CP-06, NODE-02, NODE-09, NET-02, NET-10, REG-02 | `kubectl --kubeconfig $SKC api-versions \| grep cluster.x-k8s.io` | `components.api_paths.cluster`, `.kubeadmcontrolplanes`, `.machinedeployments`, `.machines`, `.machinehealthchecks` |
| S-3 | Supervisor controller namespaces | Patterns `^vmware-system-capw$`, `^vmware-system-vmop$`, `^vmware-system-tkg$`, `^svc-tkg-` | SUP-08 | `kubectl --kubeconfig $SKC get ns` | `components.supervisor_controller_namespaces` |
| S-4 | Supervisor control plane VM names | Start with `SupervisorControlPlaneVM` | SUP-02 | vSphere Client: Hosts and Clusters, the Supervisor resource pool | `components.supervisor_cp_vm_prefix` |
| S-5 | Supervisor RBAC | An administrator can create the ClusterRole in `deploy/k8s/rbac-supervisor.yaml`, or a namespace "Can view" user can read the Cluster API objects | every check that reads the Supervisor (SUP-03, 04, 06, 08, 09, 10; CP-01, CP-06; NODE-02, NODE-09) | `kubectl --kubeconfig $SKC auth can-i list clusters.cluster.x-k8s.io -n <namespace>` | Use an SSO user kubeconfig |
| C-1 | Core add-on names and namespaces on a VKS cluster | CoreDNS, metrics-server, antrea or calico in `kube-system`; `vsphere-csi-controller`, `vsphere-csi-node` in `vmware-system-csi`; `guest-cluster-cloud-provider` in `vmware-system-cloud-provider`; kube-proxy optional | ADD-01, ADD-05, NET-01, NET-04, STO-02 | `kubectl --kubeconfig $KC get deploy,ds -A` | `components.core_addons` |
| C-2 | Cluster topology variable names | Proxy in variable `proxy`, extra CAs in `additionalTrustedCAs` | REG-02, NET-10 | `kubectl --kubeconfig $SKC get cluster <name> -n <ns> -o jsonpath='{.spec.topology.variables[*].name}'` | `components.cluster_variables` |
| C-3 | Node pool label | `run.tanzu.vmware.com/node-pool` | NODE checks that group by pool | `kubectl --kubeconfig $KC get nodes --show-labels` | `clusters[].node_pool_label` |
| C-4 | AKO location | StatefulSet `ako` in `avi-system` | AVI-09 | `kubectl --kubeconfig $KC -n avi-system get sts` | `components.ako` |
| C-5 | System namespaces | Patterns in `components.system_namespaces` (for example `^kube-`, `^vmware-system-`, `^tkg-system$`) mark platform-owned workloads that policy checks leave out | SEC-02, SEC-03, SEC-07, SEC-08, SEC-09 | `kubectl --kubeconfig $KC get ns` | `components.system_namespaces` |
| V-1 | vCenter role | The Read-only role can read `/api/appliance/health/*`, `/api/appliance/recovery/backup/*`, `/api/appliance/local-accounts`, `/api/appliance/ntp`, `/api/appliance/timesync`, `/api/appliance/logging/forwarding` and `/api/vcenter/namespace-management/*` | INF-01, INF-06, INF-10, SEC-11, OBS-05, SUP-01, SUP-05, SUP-07 | Run `discover`, then `run --only INF --only SUP`; look for ERROR `VKS-E210` | Grant the additional privilege vCenter names, or verify those checks by hand |
| A-1 | Avi role | The read-only role can read cluster runtime, system configuration, alerts, scheduler and the inventory APIs in the configured tenant | AVI-01 to AVI-12, INF-06, INF-10 | `run --only AVI`; look for ERROR `VKS-E210` | A custom role with read on all resources |
| R-1 | Harbor robot listing | The account can list `/api/v2.0/robots` | REG-04 | `run --only REG-04` | Accept the ERROR and check robot expiry in the Harbor UI, or use an account with that permission |
| M-1 | Compatibility matrix | The shipped file is sample data | INF-02, CP-06, ADD-05, AVI-02, LCM-05, OPS-05 | Broadcom Product Interoperability Matrix; VKS release notes | `lifecycle.compatibility_matrix_file` (RUNBOOK step 7.2) |

## Priority 2: API paths and response fields per product

The tool calls only the paths below (this list was generated from the source code). Confirm each
against the API reference of your release. The quickest practical test is a run with `-v`, which
shows every path and its HTTP status on the console.

### vCenter (vSphere Automation REST API and pyVmomi)

| Path or object | What is read | Used by |
|---|---|---|
| `POST /api/session` | session token | all vCenter checks |
| `/api/appliance/system/version` | `version`, `build` | discovery, INF-02 |
| `/api/appliance/health/{system,load,mem,storage,database-storage,swap}` | colour string | INF-01 |
| `/api/vcenter/services` | `state`, `health` of `vpxd`, `wcp` | INF-01 |
| `/api/appliance/ntp`, `/api/appliance/timesync` | servers, mode | INF-06 |
| `/api/appliance/recovery/backup/schedules`, `/api/appliance/recovery/backup/job/details` | schedule enabled; last job status and end time. **Field names are the least certain item in this list** | INF-10 |
| `/api/appliance/local-accounts`, `/api/appliance/local-accounts/{name}` | password expiry | SEC-11 |
| `/api/appliance/logging/forwarding` | configured targets | OBS-05 |
| `/api/vcenter/datastore` | capacity, free space | INF-08 |
| `/api/vcenter/namespace-management/clusters` and `/{id}` | `config_status`, `kubernetes_status`, `network_provider`, `api_server_cluster_endpoint`, `messages` | discovery, SUP-01 |
| `/api/vcenter/namespace-management/clusters/{id}/supervisor-services` | service state. **Confirm the path for VCF 9** | SUP-05 |
| `/api/vcenter/namespaces/instances/{namespace}` | `config_status`, `storage_specs`, `vm_service_spec`, `access_list` | SUP-07 |
| pyVmomi `HostSystem` | connection state, maintenance mode, overall status, NTP servers, version | INF-02, INF-03, INF-06 |
| pyVmomi `ClusterComputeResource` | HA and admission control, DRS, capacity and usage | INF-04, INF-05, INF-08, LCM-02 |
| pyVmomi `VirtualMachine` | name, power state, host | SUP-02, CP-05, NODE-02, NODE-07 |
| pyVmomi `LicenseManager` | licence name, expiry | INF-09 |

vSAN health detail is **not** read (it needs the separate vSAN management API). INF-08 checks
datastore capacity only. Verify vSAN health and resync state by hand: vSphere Client, cluster,
Monitor, vSAN, Skyline Health.

### NSX (Manager API and Policy API)

| Path | What is read | Used by |
|---|---|---|
| `/api/v1/node/version` | `product_version` | discovery, INF-02 |
| `/api/v1/cluster/status` | `mgmt_cluster_status.status`, `control_cluster_status.status`, node list | NSX-01 |
| `/api/v1/transport-nodes/state` | state per node | NSX-02 |
| `/api/v1/transport-zones/transport-node-status` | node and tunnel status. **Confirm the path** | NSX-02, NSX-03 |
| `/api/v1/global-configs/SwitchingGlobalConfig` | `physical_uplink_mtu`, `remote_tunnel_physical_mtu` | NSX-04 |
| `/api/v1/edge-clusters`, `/api/v1/edge-clusters/{id}/status` | `edge_cluster_status`, `member_status`. **Confirm the status path** | NSX-05 |
| `/policy/api/v1/infra/tier-0s`, `.../locale-services`, `.../bgp/neighbors`, `.../neighbors/{id}/status` | HA mode; BGP connection state | NSX-06 |
| `/policy/api/v1/infra/realized-state/status` | `consolidated_status` | NSX-06, NSX-07, NSX-10 |
| `/policy/api/v1/infra/segments` | segments of the Supervisor | NSX-07 |
| `/api/v1/pools/ip-pools` | pool usage | NSX-08 |
| `/policy/api/v1/infra/domains/default/security-policies`, `.../rules` | any-any allow rules | NSX-09 |
| `/policy/api/v1/infra/lb-services` | presence of NSX load balancers | NSX-10 |
| `/api/v1/alarms` | open alarms by severity | NSX-11 |
| `/api/v1/trust-management/certificates` | expiry | NSX-12 |
| `/api/v1/cluster/backups/history` | last backup time and success | NSX-12, INF-10 |
| `/api/v1/licenses` | expiry | INF-09 |
| `/api/v1/node/users` | password expiry | SEC-11 |
| `/api/v1/node/services/ntp` | servers | INF-06 |
| `/api/v1/node/services/syslog/exporters` | exporters | OBS-05 |

NSX is moving Manager API (`/api/v1/...`) functions to the Policy API. If a Manager API path
returns 404 on your release, the Policy equivalent must be added to the adapter.

NSX-10 note: the requirement states that the NSX load balancer entitlement in VCF 9 ends on
30 May 2027. The check reports that date from the requirement; confirm it with your Broadcom
account team.

### Avi Load Balancer

| Path | What is read | Used by |
|---|---|---|
| `POST /login`, `/api/initial-data` | session; controller version | all Avi checks, AVI-02 |
| `/api/cluster/runtime` | `cluster_state.state`, `node_states` | AVI-01 |
| `/api/cloud-inventory` | cloud state | AVI-03 |
| `/api/serviceenginegroup` | HA mode, limits | AVI-04 |
| `/api/serviceengine-inventory` | operational status | AVI-05 |
| `/api/virtualservice-inventory` | operational status, health score | AVI-06 |
| `/api/pool-inventory` | servers up and total | AVI-07 |
| `/api/networkruntime` | free addresses per subnet. **Confirm the path and fields** | AVI-08 |
| `/api/sslkeyandcertificate` | expiry | AVI-10 |
| `/api/alert` | open alerts by level. **Confirm the fields** | AVI-11 |
| `/api/systemconfiguration` | NTP, DNS | AVI-12, INF-06 |
| `/api/scheduler` | backup scheduler enabled, last run | AVI-12, INF-10 |
| `/api/alertsyslogconfig` | syslog targets | AVI-12 |

Licence state of the Avi controller is not read in this release; verify it in the Avi UI.

### Kubernetes (Supervisor and VKS clusters)

Standard, stable APIs: `/version`, `/readyz`, `/readyz?verbose`, `/readyz/etcd`, `/livez`,
`/metrics`, core `v1`, `apps/v1`, `networking.k8s.io/v1`, `policy/v1`, `storage.k8s.io/v1`,
`rbac.authorization.k8s.io/v1`, `admissionregistration.k8s.io/v1`, `apiregistration.k8s.io/v1`,
`coordination.k8s.io/v1`, `metrics.k8s.io/v1beta1`, `authorization.k8s.io/v1`.

| Assumption | Used by | Confirm with |
|---|---|---|
| `/readyz?verbose` and `/readyz/etcd` are readable by the validator's role | CP-02, CP-03 | `kubectl --kubeconfig $KC get --raw /readyz/etcd` |
| `/metrics` of the API server is readable and carries `apiserver_requested_deprecated_apis` | LCM-04 | `kubectl --kubeconfig $KC get --raw /metrics \| grep -c deprecated_apis` |
| etcd member detail (database size, defragmentation, leader changes) is **not** reachable through the API server; CP-03 reports etcd health and pod state only | CP-03, PERF-06 | by hand on a control plane node |
| Packages are Carvel `packaging.carvel.dev/v1alpha1` PackageInstall and PackageRepository | ADD-02, ADD-03, ADD-04 | `kubectl --kubeconfig $KC api-resources \| grep carvel` |
| Backups are Velero `velero.io/v1` Backup objects | LCM-07 | `kubectl --kubeconfig $KC get backups.velero.io -A` |
| API server flags, audit policy and encryption at rest are files on control plane nodes and not visible through the API | CP-08 (partly), SEC-04 | by hand; SEC-04 is reported as SKIP with this reason |

### Registry and observability

| Path | Used by |
|---|---|
| `/v2/`, `/v2/{repository}/manifests/{reference}` (OCI distribution API, with the token flow) | REG-01, REG-05, LCM-06 |
| Harbor `/api/v2.0/robots` | REG-04 |
| Prometheus `/api/v1/targets` | OBS-01 |
| Prometheus `/api/v1/status/flags` | OBS-06 |
| Grafana `/api/search` | OBS-04 |

## Priority 3: behaviour to be aware of

| Topic | Behaviour |
|---|---|
| Clock skew | Measured from the HTTP `Date` header of each endpoint against the validator host's clock; one-second resolution, threshold 2 s. The validator host itself must be time-synchronised |
| TLS posture | Legacy protocol test (TLS 1.0/1.1) depends on what the Python/OpenSSL build in the image still offers; when it cannot test, the evidence says so |
| Certificate chains | Lifetime is read from the leaf certificate the endpoint presents |
| Large clusters | Lists are paginated (500 per page). Above roughly 5,000 pods raise `run.check_timeout_s` |
| Checks needing node access | NODE-08, SEC-04, PERF-06, PERF-07 and others are SKIP with the reason; the manual step is in CHECK-CATALOGUE.md |

## Record of verification

| Item | Release verified on | Result (as assumed / override set / verify by hand) | By | Date |
|---|---|---|---|---|
| S-1 | | | | |
| S-2 | | | | |
| S-3 | | | | |
| S-4 | | | | |
| S-5 | | | | |
| C-1 | | | | |
| C-2 | | | | |
| C-3 | | | | |
| C-4 | | | | |
| C-5 | | | | |
| V-1 | | | | |
| A-1 | | | | |
| R-1 | | | | |
| M-1 | | | | |
