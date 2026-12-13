# Check catalogue

Generated from `src/vks_validator/data/catalogue.yaml` by `tools/gen_catalogue_doc.py`. Do not edit by hand.

171 checks in 20 domains; 110 are implemented in this release. A check that is not implemented is reported as SKIP with its reason and never changes the score.

Columns: **Tier** T0 read-only, T1 creates canary objects, T2 disruptive. **Severity** weight: critical 5, major 3, minor 1. **Mode** automated, hybrid (uses a waiver or allowlist decision), attestation (a signed record). **Scope** site (once) or cluster (once per configured cluster).

| Domain | Checks | Implemented |
|---|---|---|
| [INF](#inf-infrastructure-foundation) Infrastructure foundation | 10 | 10 |
| [SUP](#sup-supervisor) Supervisor | 10 | 10 |
| [CP](#cp-vks-cluster-control-plane) VKS cluster control plane | 8 | 8 |
| [NODE](#node-worker-nodes) Worker nodes | 10 | 9 |
| [ADD](#add-add-ons-and-packages) Add-ons and packages | 7 | 7 |
| [REG](#reg-registry-and-image-supply) Registry and image supply | 6 | 5 |
| [NET](#net-pod-and-cluster-networking) Pod and cluster networking | 10 | 4 |
| [NSX](#nsx-nsx) NSX | 12 | 12 |
| [AVI](#avi-avi-load-balancer) Avi load balancer | 13 | 13 |
| [STO](#sto-storage-and-csi) Storage and CSI | 9 | 3 |
| [FUN](#fun-functional-tests) Functional tests | 11 | 0 |
| [RES](#res-resiliency-tests) Resiliency tests | 13 | 0 |
| [SEC](#sec-security-and-compliance) Security and compliance | 12 | 8 |
| [OBS](#obs-observability) Observability | 6 | 4 |
| [LCM](#lcm-lifecycle-and-upgrade-readiness) Lifecycle and upgrade readiness | 8 | 8 |
| [PERF](#perf-performance-baseline) Performance baseline | 7 | 0 |
| [DRF](#drf-drift) Drift | 5 | 0 |
| [SYN](#syn-synthetic-probes) Synthetic probes | 5 | 0 |
| [OPS](#ops-operational-readiness) Operational readiness | 5 | 5 |
| [PHY](#phy-physical-layer) Physical layer | 4 | 4 |

## INF Infrastructure foundation

| ID | Check | Tier | Severity | Mode | Scope | Pass criterion | Status in this release |
|---|---|---|---|---|---|---|---|
| INF-01 | vCenter health | T0 | critical | automated | site | Appliance health green; services vpxd and wcp started and healthy | implemented |
| INF-02 | Version compatibility | T0 | critical | automated | site | vCenter, ESXi, NSX, Avi and Kubernetes builds are all in the bundled compatibility matrix | implemented |
| INF-03 | ESXi host state | T0 | critical | automated | site | All hosts connected, not in maintenance mode, no unacknowledged alarms | implemented |
| INF-04 | HA and DRS | T0 | critical | automated | site | vSphere HA on with admission control tolerating at least 1 host failure; DRS fully automated | implemented |
| INF-05 | Capacity headroom | T0 | major | automated | site | CPU, memory and datastore headroom at least the configured percentage after losing one host (N+1) | implemented |
| INF-06 | Time sync | T0 | major | automated | site | NTP configured on vCenter, ESXi, NSX and Avi; clock difference to the validator below the threshold | implemented |
| INF-07 | DNS and PKI | T0 | critical | automated | site | Forward and reverse DNS resolve for every endpoint; certificates trusted and valid for more than the configured days | implemented |
| INF-08 | vSAN and datastores | T0 | critical | automated | site | Datastores accessible with free space above the threshold; cluster status not red | implemented |
| INF-09 | Licensing | T0 | major | automated | site | No evaluation licence; no licence expiring within the configured days | implemented |
| INF-10 | Backups | T0 | major | automated | site | vCenter, NSX and Avi backups configured, last run successful within the RPO | implemented |

Verify by hand and remediation:

- **INF-01** verify: vCenter Server Management (port 5480) > Summary > Health Status; Services > wcp and vpxd. Remediation: Open the vCenter Server Management interface, resolve the health alert, and restart the affected service.
- **INF-02** verify: Compare each version in the report header with the Broadcom Product Interoperability Matrix for your VCF release. Remediation: Bring the component to a supported build, or update the matrix file if Broadcom has since certified it.
- **INF-03** verify: vSphere Client > Hosts and Clusters > cluster > Hosts tab: State and Status columns; Monitor > Issues and Alarms. Remediation: Reconnect the host or exit maintenance mode; acknowledge or resolve the hardware alarm.
- **INF-04** verify: vSphere Client > cluster > Configure > vSphere Availability and vSphere DRS. Remediation: Enable vSphere HA and admission control with 'host failures cluster tolerates' of 1 or more; set DRS to Fully Automated (required by Supervisor).
- **INF-05** verify: vSphere Client > cluster > Monitor > Utilization; Datastores > Capacity. Recompute demand / (capacity x (N-1)/N). Remediation: Add a host or datastore capacity, or reduce reservations, before placing production workloads.
- **INF-06** verify: vCenter Management > Time; host > Configure > Time Configuration; NSX: get ntp-server associations; Avi > Administration > DNS/NTP. Remediation: Point every component at the same NTP sources and correct the drifting clock.
- **INF-07** verify: nslookup <fqdn> and nslookup <ip>; openssl s_client -connect <fqdn>:443 | openssl x509 -noout -dates. Remediation: Fix the A/PTR record, or renew the certificate and add the issuing CA to the trust bundle.
- **INF-08** verify: vSphere Client > cluster > Monitor > vSAN > Skyline Health, Resyncing Objects and Virtual Objects (policy compliance is not read by this release). Remediation: Free or add capacity; resolve vSAN health findings before provisioning.
- **INF-09** verify: vSphere Client > Administration > Licensing; NSX > System > Licenses; Avi > Administration > Licensing. Remediation: Assign production licence keys before go-live.
- **INF-10** verify: vCenter Management > Backup; NSX > System > Backup and Restore; Avi > Administration > Configuration Backup. Remediation: Configure a file-based backup schedule and investigate the last failed job.

## SUP Supervisor

| ID | Check | Tier | Severity | Mode | Scope | Pass criterion | Status in this release |
|---|---|---|---|---|---|---|---|
| SUP-01 | Supervisor config status | T0 | critical | automated | site | Supervisor config status RUNNING and Kubernetes status READY, no error messages | implemented |
| SUP-02 | Control plane VMs | T0 | critical | automated | site | 3 control plane VMs powered on, each on a different host | implemented |
| SUP-03 | API endpoint | T0 | critical | automated | site | /readyz and /livez answer ok through the control plane VIP; certificate valid for more than the configured days | implemented |
| SUP-04 | Nodes and system pods | T0 | critical | automated | site | All Supervisor nodes Ready; no CrashLoopBackOff or Pending pod in kube-system and vmware-system-* namespaces | implemented |
| SUP-05 | Supervisor Services | T0 | major | automated | site | Every installed Supervisor Service is configured without error and at its desired version | implemented |
| SUP-06 | Content libraries and Kubernetes releases | T0 | major | automated | site | Kubernetes releases are available and ready; the current and target releases are present | implemented |
| SUP-07 | vSphere Namespaces | T0 | major | automated | site | Each configured namespace is RUNNING and has a storage policy, a VM class and an owner or editor | implemented |
| SUP-08 | Cluster API controllers | T0 | critical | automated | site | Cluster API and VM Operator controller pods running, restarts below the threshold | implemented |
| SUP-09 | Certificates | T0 | critical | automated | site | Supervisor API certificate and admission webhook CA certificates valid for more than the configured days | implemented |
| SUP-10 | Zones | T0 | major | automated | site | Control plane nodes spread evenly across the vSphere Zones of the Supervisor | implemented |

Verify by hand and remediation:

- **SUP-01** verify: vSphere Client > Workload Management > Supervisors: Config Status and Host Config Status columns. Remediation: Open the Supervisor in Workload Management and resolve the reported configuration message.
- **SUP-02** verify: vSphere Client > VMs and Templates > Namespaces folder: SupervisorControlPlaneVM (1..3), Summary > Host. Remediation: Power on or redeploy the missing control plane VM; check anti-affinity and host capacity.
- **SUP-03** verify: kubectl get --raw='/readyz?verbose' against the Supervisor; openssl s_client -connect <vip>:6443. Remediation: Check the load balancer virtual service for the Supervisor and the control plane VMs.
- **SUP-04** verify: kubectl get nodes; kubectl get pods -A | grep -Ev 'Running|Completed' on the Supervisor. Remediation: Describe the failing pod and node; resolve the cause before provisioning clusters.
- **SUP-05** verify: vSphere Client > Workload Management > Services > select the Supervisor: Status column. Remediation: Open the service in Workload Management > Services and resolve the reconcile error.
- **SUP-06** verify: kubectl get kubernetesreleases (or tkr) on the Supervisor; vSphere Client > Content Libraries. Remediation: Synchronise the content library or import the missing Kubernetes release image.
- **SUP-07** verify: vSphere Client > Workload Management > Namespaces > namespace > Summary: Storage, VM Service, Permissions tiles. Remediation: Assign the missing storage policy, VM class or permission to the vSphere Namespace.
- **SUP-08** verify: kubectl get pods -A on the Supervisor, filter namespaces vmware-system-capw, vmware-system-vmop and svc-tkg-*. Remediation: Inspect the controller logs; a restart loop blocks every cluster lifecycle operation.
- **SUP-09** verify: openssl s_client against the Supervisor VIP; kubectl get validatingwebhookconfigurations -o yaml and decode caBundle. Remediation: Rotate the Supervisor certificates before they expire.
- **SUP-10** verify: kubectl get nodes -L topology.kubernetes.io/zone on the Supervisor. Remediation: Rebalance or redeploy so that each zone holds a control plane node.

## CP VKS cluster control plane

| ID | Check | Tier | Severity | Mode | Scope | Pass criterion | Status in this release |
|---|---|---|---|---|---|---|---|
| CP-01 | Cluster object status | T0 | critical | automated | cluster | Cluster, KubeadmControlPlane and MachineDeployments Ready; ready replicas equal desired | implemented |
| CP-02 | API server | T0 | critical | automated | cluster | All /readyz checks ok; p99 latency of the readiness call below the threshold | implemented |
| CP-03 | etcd | T0 | critical | automated | cluster | An odd number of etcd members, all Ready; API server reports etcd ok | implemented |
| CP-04 | Scheduler and controller manager | T0 | major | automated | cluster | One current leader each; restarts below the threshold | implemented |
| CP-05 | Control plane layout | T0 | critical | automated | cluster | Control plane node count meets the SLO tier; nodes spread across hosts or zones | implemented |
| CP-06 | Kubernetes version | T0 | major | automated | cluster | Version supported by the matrix; no worker newer than the control plane; skew within one minor | implemented |
| CP-07 | Certificates | T0 | critical | automated | cluster | API server certificate valid for more than the configured days | implemented |
| CP-08 | Authentication and admission | T0 | major | automated | cluster | Anonymous requests are rejected; no role binding for system:anonymous or system:unauthenticated beyond discovery | implemented |

Verify by hand and remediation:

- **CP-01** verify: kubectl get cluster,kcp,md -n <namespace> on the Supervisor; compare READY and REPLICAS. Remediation: kubectl describe the object named in the evidence and resolve the condition message.
- **CP-02** verify: kubectl get --raw='/readyz?verbose'; repeat 20 times and time the calls. Remediation: Check control plane node load, etcd latency and the load balancer path to the API VIP.
- **CP-03** verify: kubectl -n kube-system get pods -l component=etcd; for database size and alarms run etcdctl endpoint status on a control plane node (not read by this release). Remediation: Replace the unhealthy control plane machine so that etcd regains full membership.
- **CP-04** verify: kubectl -n kube-system get lease kube-scheduler kube-controller-manager; kubectl -n kube-system get pods. Remediation: Inspect the restarting pod's logs; frequent leader changes indicate API or etcd latency.
- **CP-05** verify: kubectl get machines -n <namespace> on the Supervisor; vSphere Client > VM > Summary > Host. Remediation: Scale the control plane to 3 nodes and make sure each lands on a different host or zone.
- **CP-06** verify: kubectl get nodes -o wide; kubectl get kcp,md -n <namespace> -o wide on the Supervisor. Remediation: Update the control plane first, then the node pools, to a supported Kubernetes release.
- **CP-07** verify: openssl s_client -connect <api-vip>:6443 | openssl x509 -noout -dates. Kubelet rotation: check rotateCertificates in the kubelet config on a node. Remediation: Trigger a control plane rollout to renew certificates (kubeadm certificates are renewed on rollout).
- **CP-08** verify: curl -k https://<api-vip>:6443/api/v1/namespaces (expect 401 or 403). OIDC and admission plugin flags: inspect kube-apiserver manifest on a control plane node. Remediation: Remove the binding that grants rights to unauthenticated users.

## NODE Worker nodes

| ID | Check | Tier | Severity | Mode | Scope | Pass criterion | Status in this release |
|---|---|---|---|---|---|---|---|
| NODE-01 | Readiness | T0 | critical | automated | cluster | All nodes Ready; no disk, memory, PID or network pressure | implemented |
| NODE-02 | Machine to VM mapping | T0 | major | automated | cluster | Each Machine is Running with a provider ID and a node, and maps to one powered-on VM | implemented |
| NODE-03 | Sizing | T0 | major | automated | cluster | Pod CPU and memory requests below the configured share of allocatable on every node | implemented |
| NODE-04 | OS and runtime | T0 | major | automated | cluster | OS image, kernel and container runtime identical within each node pool | implemented |
| NODE-05 | Kubelet | T0 | major | automated | cluster | Kubelet version and pod capacity identical within each node pool | implemented |
| NODE-06 | Resource use | T0 | major | automated | cluster | CPU and memory use below the configured thresholds on every node | implemented |
| NODE-07 | Spread | T0 | major | automated | cluster | No single zone or ESXi host holds more than the configured share of workers | implemented |
| NODE-08 | Time, DNS, proxy on nodes | T0 | minor | automated | cluster | chrony in sync; resolv.conf and proxy settings per baseline | SKIP: Needs a privileged probe on each node, which the read-only gate does not deploy. Verify by hand. |
| NODE-09 | MachineHealthCheck | T0 | major | automated | cluster | A MachineHealthCheck exists for the cluster's worker machines | implemented |
| NODE-10 | Labels and taints | T0 | minor | automated | cluster | Control plane nodes carry the control-plane NoSchedule taint; worker taints match the configured policy | implemented |

Verify by hand and remediation:

- **NODE-01** verify: kubectl get nodes; kubectl describe node <name> | grep -A8 Conditions. Remediation: kubectl describe node; free resources or replace the machine.
- **NODE-02** verify: kubectl get machines -n <namespace> -o wide on the Supervisor; find each VM in the vSphere Client. Remediation: Delete the stuck Machine so that Cluster API recreates it; investigate orphaned VMs.
- **NODE-03** verify: kubectl describe node <name> | grep -A6 'Allocated resources'. Remediation: Add workers or choose a larger VM class.
- **NODE-04** verify: kubectl get nodes -o wide: OS-IMAGE, KERNEL-VERSION, CONTAINER-RUNTIME columns. Remediation: Roll the node pool so that all machines come from the same Kubernetes release image.
- **NODE-05** verify: kubectl get nodes -o custom-columns=NAME:.metadata.name,KUBELET:.status.nodeInfo.kubeletVersion,PODS:.status.capacity.pods. Remediation: Complete the interrupted rolling update of the node pool.
- **NODE-06** verify: kubectl top nodes. Disk, inode and ephemeral storage: kubectl describe node (pressure conditions) or df on the node. Remediation: Scale out the pool or move workloads.
- **NODE-07** verify: kubectl get nodes -L topology.kubernetes.io/zone; vSphere Client > VM > Summary > Host for each node VM. Remediation: Rebalance with DRS or re-create machines so that a host failure cannot remove most workers.
- **NODE-09** verify: kubectl get machinehealthcheck -n <namespace> on the Supervisor. Remediation: Enable machine health checks for the cluster so that failed workers are replaced automatically.
- **NODE-10** verify: kubectl get nodes -o custom-columns=NAME:.metadata.name,TAINTS:.spec.taints. Remediation: Correct labels and taints in the node pool specification, not on live nodes.

## ADD Add-ons and packages

| ID | Check | Tier | Severity | Mode | Scope | Pass criterion | Status in this release |
|---|---|---|---|---|---|---|---|
| ADD-01 | Core add-ons | T0 | critical | automated | cluster | CoreDNS, kube-proxy, metrics-server, CNI, CSI and cloud provider running; 2 or more replicas where HA applies | implemented |
| ADD-02 | kapp-controller and PackageInstalls | T0 | major | automated | cluster | Every PackageInstall reports ReconcileSucceeded | implemented |
| ADD-03 | Package repository | T0 | major | automated | cluster | Every PackageRepository reconciled, served from the private registry | implemented |
| ADD-04 | Standard packages | T0 | minor | automated | cluster | Every package listed in addons.required_packages is installed and reconciled | implemented |
| ADD-05 | CPI and CSI versions | T0 | major | automated | cluster | Cloud provider and CSI driver images are listed for this Kubernetes release in the compatibility matrix | implemented |
| ADD-06 | Cluster-wide pod health | T0 | major | automated | cluster | No pod Pending, CrashLoopBackOff, OOMKilled or above the restart threshold | implemented |
| ADD-07 | Warning events | T0 | minor | automated | cluster | No critical warning event within the configured window | implemented |

Verify by hand and remediation:

- **ADD-01** verify: kubectl get deploy,ds -A | grep -E 'coredns|kube-proxy|metrics-server|antrea|calico|csi|cloud-provider'. Remediation: Describe the failing workload; check image pulls from the private registry.
- **ADD-02** verify: kubectl get packageinstall -A (pkgi). Remediation: kubectl describe the PackageInstall; fix values or the unreachable image and let it reconcile.
- **ADD-03** verify: kubectl get packagerepository -A -o wide. Remediation: Point the repository at the internal registry copy of the package bundle.
- **ADD-04** verify: kubectl get packageinstall -A; compare with the required list in the config. Remediation: Install the missing package from the internal package repository.
- **ADD-05** verify: kubectl get pods -n vmware-system-csi -o jsonpath='{..image}'; compare with the VKS release notes. Remediation: Use the versions shipped with the Kubernetes release; do not override system add-on images.
- **ADD-06** verify: kubectl get pods -A | grep -Ev 'Running|Completed'. Remediation: kubectl describe pod and kubectl logs --previous for each pod listed.
- **ADD-07** verify: kubectl get events -A --field-selector type=Warning --sort-by=.lastTimestamp. Remediation: Resolve the cause named by each event.

## REG Registry and image supply

| ID | Check | Tier | Severity | Mode | Scope | Pass criterion | Status in this release |
|---|---|---|---|---|---|---|---|
| REG-01 | Registry reachability | T0 | critical | automated | site | Registry resolves in DNS, answers on its port and presents a trusted certificate | implemented |
| REG-02 | Trust bundle | T0 | critical | automated | site | Registry certificate verifies against the configured CA without bypass; clusters carry an additional trusted CA | implemented |
| REG-03 | Pull test | T1 | critical | automated | site | A test image pulls on every node pool within the threshold | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| REG-04 | Pull credentials | T0 | major | automated | site | No Harbor robot account expired or expiring within the configured days | implemented |
| REG-05 | Image completeness | T0 | critical | automated | site | Every image in the required-images list exists in the registry by digest or tag | implemented |
| REG-06 | Public egress | T0 | major | automated | cluster | No pod references a public registry and no pull from a public registry was attempted | implemented |

Verify by hand and remediation:

- **REG-01** verify: curl --cacert <ca> https://<registry>/v2/ (expect 200 or 401). From a node: crictl pull <registry>/<image>. Remediation: Fix DNS, firewall or the registry certificate chain.
- **REG-02** verify: kubectl get cluster <name> -n <ns> -o yaml | grep -i -A3 trust; openssl verify -CAfile <ca> <registry-cert>. Remediation: Add the registry CA to the cluster trust configuration and roll the nodes; never use insecure registries.
- **REG-04** verify: Harbor > Administration > Robot Accounts: Expiration column. Remediation: Renew the robot account and update the image pull secrets that use it.
- **REG-05** verify: crane digest <registry>/<repo>@<digest> or curl -I https://<registry>/v2/<repo>/manifests/<digest>. Remediation: Copy the missing image across the air gap (imgpkg copy) before any rollout.
- **REG-06** verify: kubectl get pods -A -o jsonpath='{..image}' | tr ' ' '\n' | sort -u; kubectl get events -A | grep -i pull. Remediation: Relocate the image to the private registry and correct the workload's image reference.

## NET Pod and cluster networking

| ID | Check | Tier | Severity | Mode | Scope | Pass criterion | Status in this release |
|---|---|---|---|---|---|---|---|
| NET-01 | CNI health | T0 | critical | automated | cluster | CNI agent ready on every node and CNI controller available | implemented |
| NET-02 | CIDR plan | T0 | major | automated | cluster | Pod and Service CIDRs do not overlap infrastructure networks; pod CIDR at least the configured share free | implemented |
| NET-03 | Pod to pod | T1 | critical | automated | cluster | Cross-node and cross-zone connectivity succeeds; latency under baseline | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| NET-04 | DNS | T0 | critical | automated | cluster | CoreDNS available with 2 or more ready replicas and restarts below the threshold | implemented |
| NET-05 | Service types | T1 | critical | automated | cluster | ClusterIP, NodePort and LoadBalancer services reachable | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| NET-06 | Ingress | T1 | major | automated | cluster | Ingress controller answers HTTP 200 through the VIP with a valid certificate | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| NET-07 | NetworkPolicy | T1 | major | automated | cluster | Default deny blocks and an allow rule permits, as expected | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| NET-08 | Egress | T1 | major | automated | cluster | Approved endpoints reachable; SNAT source IP matches the design | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| NET-09 | MTU | T1 | major | automated | cluster | No fragmentation across the overlay | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| NET-10 | Proxy and NO_PROXY | T0 | minor | automated | cluster | Cluster proxy settings match the baseline in network.proxy | implemented |

Verify by hand and remediation:

- **NET-01** verify: kubectl -n kube-system get ds,deploy | grep -E 'antrea|calico'. Remediation: Describe the failing agent pod; check the node's overlay connectivity and MTU.
- **NET-02** verify: kubectl get cluster <name> -n <ns> -o jsonpath='{.spec.clusterNetwork}'; compare with the IP plan. Remediation: CIDRs cannot be changed in place; rebuild the cluster with non-overlapping ranges.
- **NET-04** verify: kubectl -n kube-system get deploy coredns. Lookup latency is measured by the T1 tests: kubectl run -it dnsutils -- nslookup kubernetes.default. Remediation: Scale CoreDNS to at least 2 replicas and inspect its logs for upstream errors.
- **NET-10** verify: kubectl get cluster <name> -n <ns> -o yaml | grep -i -A8 proxy. Remediation: Correct the proxy variable in the cluster specification; nodes are rolled automatically.

## NSX NSX

| ID | Check | Tier | Severity | Mode | Scope | Pass criterion | Status in this release |
|---|---|---|---|---|---|---|---|
| NSX-01 | Manager cluster | T0 | critical | automated | site | Management and control cluster STABLE with 3 nodes online | implemented |
| NSX-02 | Transport nodes | T0 | critical | automated | site | All host and edge transport nodes: configuration state success, status UP | implemented |
| NSX-03 | Tunnels | T0 | critical | automated | site | All TEP tunnels up | implemented |
| NSX-04 | MTU | T0 | major | automated | site | Global physical uplink MTU at least the configured minimum (1600) | implemented |
| NSX-05 | Edge cluster | T0 | critical | automated | site | Every edge cluster and each member UP | implemented |
| NSX-06 | Gateways and routing | T0 | critical | automated | site | Tier-0 gateways realized; every BGP neighbour ESTABLISHED | implemented |
| NSX-07 | Supervisor network objects | T0 | major | automated | site | All segments realized without error | implemented |
| NSX-08 | IP pools and blocks | T0 | major | automated | site | Every IP pool below the configured utilisation | implemented |
| NSX-09 | Distributed firewall | T0 | major | hybrid | site | No allow rule from any to any on any service outside the approved list | implemented |
| NSX-10 | NSX load balancer | T0 | minor | automated | site | NSX load balancer services realized (only if used instead of Avi) | implemented |
| NSX-11 | Alarms | T0 | major | automated | site | No open alarm of severity CRITICAL or HIGH | implemented |
| NSX-12 | Certificates and backup | T0 | major | automated | site | No certificate expiring within the configured days; last backup successful within the RPO | implemented |

Verify by hand and remediation:

- **NSX-01** verify: NSX > System > Appliances; or GET /api/v1/cluster/status. Remediation: Restore the missing manager node; do not operate production on a degraded manager cluster.
- **NSX-02** verify: NSX > System > Fabric > Hosts and Edge Transport Nodes: Configuration State and Node Status. Remediation: Resolve the configuration error on the transport node (NSX > System > Fabric > Nodes).
- **NSX-03** verify: NSX > System > Fabric > Hosts > node > Tunnels. Remediation: Check TEP VLAN, MTU and BFD between the hosts named in the evidence.
- **NSX-04** verify: NSX > System > Fabric > Settings > Global Fabric Settings; vmkping -S vxlan -d -s 1572 <remote TEP> on a host. Remediation: Raise the MTU end to end on the transport VLAN, then in NSX global configuration.
- **NSX-05** verify: NSX > System > Fabric > Nodes > Edge Clusters. CPU and memory: Edge Transport Nodes > node > Monitor (not read by this release). Remediation: Restore the failed edge node; a single edge leaves north-south traffic without failover.
- **NSX-06** verify: NSX > Networking > Tier-0 Gateways > gateway > BGP > BGP Neighbors: Status. Remediation: Check the BGP peer, VLAN and firewall towards the top-of-rack switches.
- **NSX-07** verify: NSX > Networking > Segments: Status column. Remediation: Open the segment's realization error and resolve it.
- **NSX-08** verify: NSX > Networking > IP Address Pools: Usage. Remediation: Extend the ingress or egress range before it is exhausted.
- **NSX-09** verify: NSX > Security > Distributed Firewall: review rules with Any source, destination and service. Remediation: Tighten the rule, or record an approved exception in the allowlist (dfw_any_any_rules) with owner and expiry.
- **NSX-10** verify: NSX > Networking > Load Balancing: Status of each load balancer and virtual server. Remediation: Plan migration to Avi; the NSX load balancer entitlement in VCF 9 ends on 30 May 2027.
- **NSX-11** verify: NSX > Home > Alarms, filter Status = Open. Remediation: Follow the recommended action of each alarm.
- **NSX-12** verify: NSX > System > Certificates; NSX > System > Backup and Restore. Remediation: Replace the expiring certificate; fix the backup target.

## AVI Avi load balancer

| ID | Check | Tier | Severity | Mode | Scope | Pass criterion | Status in this release |
|---|---|---|---|---|---|---|---|
| AVI-01 | Controller cluster | T0 | critical | automated | site | Three controller nodes active, cluster up with HA | implemented |
| AVI-02 | Version compatibility | T0 | major | automated | site | Avi version is listed in the compatibility matrix for this VCF release | implemented |
| AVI-03 | Cloud connector | T0 | critical | automated | site | Every cloud in state PLACEMENT_READY | implemented |
| AVI-04 | Service Engine groups | T0 | major | automated | site | Each Service Engine group provides HA (not N+0 with a single Service Engine) | implemented |
| AVI-05 | Service Engines | T0 | critical | automated | site | All Service Engines operational and at one software version | implemented |
| AVI-06 | Virtual Services | T0 | critical | automated | site | All Virtual Services operational up with a health score at or above the threshold | implemented |
| AVI-07 | Pools | T0 | major | automated | site | All enabled pool members up | implemented |
| AVI-08 | VIP network | T0 | major | automated | site | Every VIP network subnet below the configured IP utilisation | implemented |
| AVI-09 | AKO | T0 | major | automated | cluster | AKO pod running and ready in the cluster | implemented |
| AVI-10 | Certificates | T0 | major | automated | site | No controller or Virtual Service certificate expiring within the configured days | implemented |
| AVI-11 | Alerts and events | T0 | major | automated | site | No open alert of level HIGH | implemented |
| AVI-12 | Operations hygiene | T0 | minor | automated | site | NTP, DNS and a configuration backup schedule are present | implemented |
| AVI-13 | Data path | T0 | critical | automated | site | Every configured probe URL answers below HTTP 500 within the latency threshold | implemented |

Verify by hand and remediation:

- **AVI-01** verify: Avi > Administration > Controller > Nodes; or GET /api/cluster/runtime. Remediation: Restore the missing controller node.
- **AVI-02** verify: Avi > Administration > Controller > Software; compare with the Product Interoperability Matrix. Remediation: Upgrade Avi to a build that Broadcom lists as interoperable with your NSX and vCenter.
- **AVI-03** verify: Avi > Infrastructure > Clouds: status icon green. Remediation: Open the cloud status and resolve the vCenter or NSX connection error.
- **AVI-04** verify: Avi > Infrastructure > Cloud Resources > Service Engine Group > edit: High Availability Mode. Remediation: Set an elastic or legacy HA mode with at least 2 Service Engines or a buffer Service Engine.
- **AVI-05** verify: Avi > Infrastructure > Cloud Resources > Service Engine: Health and Version. Remediation: Investigate the down Service Engine; finish the interrupted upgrade.
- **AVI-06** verify: Avi > Applications > Virtual Services: Health column. Remediation: Check Service Engine capacity and pool member health.
- **AVI-07** verify: Avi > Applications > Pools: Servers up / total. Remediation: Check the health monitor result of each down server.
- **AVI-08** verify: Avi > Infrastructure > Cloud Resources > Networks: IP address pool usage. Remediation: Add a static IP range to the VIP network.
- **AVI-09** verify: kubectl -n avi-system get statefulset ako; kubectl -n avi-system get configmap avi-k8s-config -o yaml. Remediation: kubectl -n avi-system logs ako-0; check the controller address, cloud and Service Engine group in its configuration.
- **AVI-10** verify: Avi > Templates > Security > SSL/TLS Certificates: Valid Until. Remediation: Replace the certificate named in the evidence.
- **AVI-11** verify: Avi > Operations > Alerts. Remediation: Resolve the condition behind each alert.
- **AVI-12** verify: Avi > Administration > DNS/NTP; Administration > Configuration Backup; Operations > Notifications > Syslog. Remediation: Configure the missing setting under Administration.
- **AVI-13** verify: curl -sk -o /dev/null -w '%{http_code} %{time_total}' <probe url> from the jump host. Remediation: Trace the VIP: Virtual Service, Service Engine placement, pool members.

## STO Storage and CSI

| ID | Check | Tier | Severity | Mode | Scope | Pass criterion | Status in this release |
|---|---|---|---|---|---|---|---|
| STO-01 | Storage policies | T0 | critical | automated | cluster | At least one StorageClass and exactly one default | implemented |
| STO-02 | CSI components | T0 | critical | automated | cluster | CSI controller available and CSI node pods ready on every node | implemented |
| STO-03 | Dynamic provisioning | T1 | critical | automated | cluster | RWO PVC bound in under 30 s; data intact | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| STO-04 | RWX volumes | T1 | minor | automated | cluster | vSAN File Services volume works, if licensed | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| STO-05 | Volume expansion | T1 | minor | automated | cluster | Online expansion of a test PVC works | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| STO-06 | Snapshots | T1 | minor | automated | cluster | VolumeSnapshotClass present; snapshot and restore work | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| STO-07 | Reattach | T2 | major | automated | cluster | After a node drain the volume follows the pod within the threshold | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| STO-08 | Orphans and quota | T0 | major | automated | cluster | No PersistentVolume Released or Failed; no PVC Pending or Lost | implemented |
| STO-09 | Latency | T1 | minor | automated | cluster | Short fio run within baseline | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |

Verify by hand and remediation:

- **STO-01** verify: kubectl get storageclass. Remediation: Assign a storage policy to the vSphere Namespace and set the default class in the cluster specification.
- **STO-02** verify: kubectl -n vmware-system-csi get deploy,ds. Remediation: Describe the failing CSI pod; check its image pull and Supervisor connectivity.
- **STO-08** verify: kubectl get pv | grep -Ev 'Bound'; kubectl get pvc -A | grep -Ev Bound. Stale CNS volumes: vSphere Client > cluster > Monitor > Cloud Native Storage > Container Volumes. Remediation: Delete the orphaned volume after confirming its data is not needed.

## FUN Functional tests

| ID | Check | Tier | Severity | Mode | Scope | Pass criterion | Status in this release |
|---|---|---|---|---|---|---|---|
| FUN-01 | Deploy, roll out, roll back a 3-replica app | T1 | critical | automated | cluster | Ready in under 60 s; rollback works | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| FUN-02 | Topology spread | T1 | major | automated | cluster | At least 2 hosts or zones used | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| FUN-03 | Service type LoadBalancer | T1 | critical | automated | cluster | VIP in under 120 s; HTTP 200; VIP freed | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| FUN-04 | Ingress with TLS | T1 | major | automated | cluster | Valid certificate; correct routing | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| FUN-05 | HPA scale-out | T1 | minor | automated | cluster | Replicas increase under load | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| FUN-06 | PodDisruptionBudget and drain | T1 | major | automated | cluster | No PDB violation | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| FUN-07 | Quota and LimitRange | T1 | minor | automated | cluster | Over-quota request rejected | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| FUN-08 | RBAC and SSO | T1 | major | hybrid | cluster | Matches expected matrix | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| FUN-09 | Pod Security | T1 | major | automated | cluster | Privileged pod rejected in restricted namespace | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| FUN-10 | Registry round trip | T1 | critical | automated | cluster | Pull succeeds | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| FUN-11 | Scale worker pool by one, then back | T1 | major | automated | cluster | Node Ready in under 10 min; clean removal | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |

Verify by hand and remediation:


## RES Resiliency tests

| ID | Check | Tier | Severity | Mode | Scope | Pass criterion | Status in this release |
|---|---|---|---|---|---|---|---|
| RES-01 | Power off one worker VM | T2 | critical | automated | cluster | Recovery within configured RTO | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| RES-02 | Power off one control plane VM | T2 | critical | automated | cluster | No API downtime beyond threshold | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| RES-03 | Stop one etcd member | T2 | critical | automated | cluster | Healthy 3 of 3 after recovery | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| RES-04 | Host maintenance mode with evacuation | T2 | critical | hybrid | cluster | No lost pods; HA restart time recorded | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| RES-05 | Sequential drain of all workers | T2 | critical | automated | cluster | Zero failed requests | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| RES-06 | Disable one Avi Service Engine | T2 | critical | hybrid | cluster | Failover under threshold | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| RES-07 | Avi controller leader failover | T2 | critical | hybrid | cluster | No Virtual Service downtime | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| RES-08 | NSX Edge node maintenance mode | T2 | critical | hybrid | cluster | Packet loss under threshold | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| RES-09 | Stop one NSX Manager node | T2 | critical | hybrid | cluster | API reachable; no data path impact | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| RES-10 | vSAN host maintenance (ensure accessibility) | T2 | critical | hybrid | cluster | No I/O errors | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| RES-11 | Delete CoreDNS pods during a DNS probe | T2 | critical | automated | cluster | Failures under threshold | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| RES-12 | Supervisor control plane VM loss | T2 | critical | hybrid | cluster | No guest cluster impact | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| RES-13 | Backup and restore of the canary namespace | T2 | critical | automated | cluster | Restore succeeds; RPO and RTO recorded | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |

Verify by hand and remediation:


## SEC Security and compliance

| ID | Check | Tier | Severity | Mode | Scope | Pass criterion | Status in this release |
|---|---|---|---|---|---|---|---|
| SEC-01 | CIS Kubernetes benchmark | T1 | major | hybrid | cluster | No failures against baseline | SKIP: Needs the kube-bench companion image running on the nodes; not part of the read-only gate in this release. |
| SEC-02 | Pod Security Admission | T0 | major | automated | cluster | Every non-system namespace enforces at least the configured Pod Security level | implemented |
| SEC-03 | RBAC review | T0 | critical | hybrid | cluster | No cluster-admin binding outside the approved list; no binding for anonymous or unauthenticated users | implemented |
| SEC-04 | Secrets encryption at rest | T0 | major | automated | cluster | etcd encryption configuration enabled | SKIP: The encryption configuration is a file on the control plane nodes and is not visible through the API. Verify by hand. |
| SEC-05 | Audit logging | T1 | major | automated | cluster | API audit enabled and forwarded; a test event arrives | SKIP: Needs a test event traced to the log platform; not part of the read-only gate in this release. |
| SEC-06 | TLS posture | T0 | major | automated | site | Every endpoint negotiates TLS 1.2 or higher with a strong cipher and refuses TLS 1.0 and 1.1 | implemented |
| SEC-07 | Image policy | T0 | major | automated | cluster | Every running image comes from an approved registry and carries a tag other than latest, or a digest | implemented |
| SEC-08 | Risky pods | T0 | major | hybrid | cluster | No privileged, hostNetwork, hostPID or hostPath pod outside system namespaces and the approved list | implemented |
| SEC-09 | Segmentation | T0 | major | automated | cluster | Every non-system namespace has a default-deny ingress NetworkPolicy | implemented |
| SEC-10 | Vulnerability scan | T0 | major | hybrid | cluster | No critical findings beyond policy | SKIP: Read the scan results in Harbor; a bundled scanner is deliberately not shipped in the core image. |
| SEC-11 | Accounts and credentials | T0 | major | hybrid | site | No enabled local appliance account with a password expiring within the configured days | implemented |
| SEC-12 | Least privilege | T0 | major | hybrid | cluster | The validator's own identity cannot create, change or delete workloads | implemented |

Verify by hand and remediation:

- **SEC-02** verify: kubectl get ns -L pod-security.kubernetes.io/enforce. Remediation: Label the namespace pod-security.kubernetes.io/enforce=<level>, or record it in the allowlist (privileged_namespaces).
- **SEC-03** verify: kubectl get clusterrolebindings -o wide | grep cluster-admin. Remediation: Remove the binding, or record the subject in the allowlist (cluster_admin_subjects) with owner and expiry.
- **SEC-06** verify: openssl s_client -tls1_1 -connect <host>:443 (must fail); nmap --script ssl-enum-ciphers -p 443 <host>. Remediation: Disable legacy protocols and weak ciphers on the endpoint.
- **SEC-07** verify: kubectl get pods -A -o jsonpath='{..image}' | tr ' ' '\n' | sort -u. Remediation: Relocate the image to the approved registry and pin it by tag or digest.
- **SEC-08** verify: kubectl get pods -A -o json | jq for securityContext.privileged, hostNetwork, hostPID, volumes[].hostPath. Remediation: Remove the privilege, or record the workload in the allowlist (risky_pods) with owner and expiry.
- **SEC-09** verify: kubectl get networkpolicy -A. Remediation: Add a NetworkPolicy with an empty podSelector and policyTypes [Ingress] to the namespace.
- **SEC-11** verify: vCenter Management > Administration > Local accounts; NSX: get user <name> password-expiration. Default passwords are not tested by this tool. Remediation: Rotate the password and record the new expiry.
- **SEC-12** verify: kubectl auth can-i --list --as=<validator identity>. Remediation: Bind the validator to the read-only ClusterRole in deploy/k8s; use Auditor and Read-only roles on NSX, Avi and vCenter.

## OBS Observability

| ID | Check | Tier | Severity | Mode | Scope | Pass criterion | Status in this release |
|---|---|---|---|---|---|---|---|
| OBS-01 | Metrics pipeline | T0 | major | automated | cluster | Metrics API available; all Prometheus targets up when Prometheus is configured | implemented |
| OBS-02 | Log forwarding | T1 | major | hybrid | cluster | Marker log line arrives within 2 min | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| OBS-03 | Alert routing | T1 | major | hybrid | cluster | Test alert delivered | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| OBS-04 | Dashboards | T0 | minor | hybrid | site | Every dashboard in observability.required_dashboards exists | implemented |
| OBS-05 | Infrastructure monitoring | T0 | major | hybrid | site | vCenter and NSX forward their logs to a remote collector | implemented |
| OBS-06 | Retention and capacity | T0 | minor | hybrid | site | Prometheus retention at least the configured number of days | implemented |

Verify by hand and remediation:

- **OBS-01** verify: kubectl top nodes; Prometheus > Status > Targets. Remediation: Fix metrics-server or the scrape target that is down.
- **OBS-04** verify: Grafana > Dashboards: search for each required title. Remediation: Import the missing dashboard.
- **OBS-05** verify: vCenter Management > Syslog; NSX: get logging-servers. Alert definitions in VCF Operations: review by hand. Remediation: Configure syslog forwarding to the central log platform (VCF Operations for Logs or equivalent).
- **OBS-06** verify: Prometheus > Status > Command-Line Flags: storage.tsdb.retention.time. Remediation: Raise retention or add storage to the metrics store.

## LCM Lifecycle and upgrade readiness

| ID | Check | Tier | Severity | Mode | Scope | Pass criterion | Status in this release |
|---|---|---|---|---|---|---|---|
| LCM-01 | Upgrade path | T0 | major | automated | cluster | Target is at most one minor version ahead and its Kubernetes release is available on the Supervisor | implemented |
| LCM-02 | Rolling update headroom | T0 | major | automated | cluster | The vSphere cluster has free memory for one surge node of the largest size in use | implemented |
| LCM-03 | Drain blockers | T0 | major | automated | cluster | No PodDisruptionBudget with zero allowed disruptions; no bare pod | implemented |
| LCM-04 | Deprecated APIs | T0 | major | automated | cluster | No API in use that is removed in the target version | implemented |
| LCM-05 | Add-on compatibility | T0 | major | automated | cluster | The target Kubernetes version is listed in the compatibility matrix | implemented |
| LCM-06 | Target images present | T0 | critical | automated | site | Same as REG-05, for the images of the target release | implemented |
| LCM-07 | Recent backup | T0 | major | automated | cluster | A completed Velero backup exists within the RPO | implemented |
| LCM-08 | Admission webhooks | T0 | critical | automated | cluster | No webhook with failurePolicy Fail whose backing service has no ready endpoint | implemented |

Verify by hand and remediation:

- **LCM-01** verify: kubectl get kubernetesreleases on the Supervisor; compare with the cluster's current version. Remediation: Upgrade one minor version at a time; import the target Kubernetes release first.
- **LCM-02** verify: vSphere Client > cluster > Monitor > Utilization; compare free memory with the VM class of the node pool. IP headroom: see NSX-08 / AVI-08. Remediation: Free capacity or add a host before starting the rolling update.
- **LCM-03** verify: kubectl get pdb -A (ALLOWED DISRUPTIONS column); kubectl get pods -A -o json | jq for missing ownerReferences. Remediation: Raise replicas or relax the PDB; give bare pods a controller.
- **LCM-04** verify: kubectl get --raw /metrics | grep apiserver_requested_deprecated_apis. Remediation: Migrate the manifests to the replacement API version before upgrading.
- **LCM-05** verify: VKS release notes and the Product Interoperability Matrix for the target release. Remediation: Choose a target release that Broadcom lists for your Supervisor version.
- **LCM-06** verify: See REG-05. Remediation: Copy the target release images across the air gap first.
- **LCM-07** verify: velero backup get; or kubectl -n velero get backups. Remediation: Run a backup and confirm it completes before the change.
- **LCM-08** verify: kubectl get validatingwebhookconfigurations,mutatingwebhookconfigurations; kubectl get endpoints for each service. Remediation: Restore the webhook's backend or set failurePolicy Ignore; a dead webhook blocks node replacement.

## PERF Performance baseline

| ID | Check | Tier | Severity | Mode | Scope | Pass criterion | Status in this release |
|---|---|---|---|---|---|---|---|
| PERF-01 | API server latency | T1 | minor | automated | cluster | p50 and p99 recorded for create, list, delete of 100 objects | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| PERF-02 | Pod startup time | T1 | minor | automated | cluster | p95 recorded for 50 pods with a cached image | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| PERF-03 | Network throughput and latency | T1 | minor | automated | cluster | iperf3 same node, cross node, cross zone, through the load balancer | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| PERF-04 | Storage IOPS and latency | T1 | minor | automated | cluster | Short fio run per storage class | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| PERF-05 | Load balancer capacity | T1 | minor | automated | cluster | Connection rate and throughput to a VIP | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| PERF-06 | etcd latency | T0 | minor | automated | cluster | WAL fsync and commit p99 from etcd metrics | SKIP: etcd metrics are only reachable from the control plane nodes; not collected by this release. |
| PERF-07 | Scale sanity | T0 | minor | automated | cluster | Pods per node and object counts against configured limits | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |

Verify by hand and remediation:


## DRF Drift

| ID | Check | Tier | Severity | Mode | Scope | Pass criterion | Status in this release |
|---|---|---|---|---|---|---|---|
| DRF-01 | Cluster spec matches its Git source | T0 | major | automated | cluster | No difference | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| DRF-02 | Add-on and package versions match the approved baseline | T0 | major | automated | cluster | No difference | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| DRF-03 | Supervisor, NSX and Avi configuration matches the Day 0 snapshot | T0 | major | automated | site | No difference | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| DRF-04 | Unmanaged changes | T0 | major | automated | cluster | No object edited outside the pipeline | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| DRF-05 | Score regression against the last accepted run | T0 | major | automated | cluster | No regression (use the compare command) | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |

Verify by hand and remediation:


## SYN Synthetic probes

| ID | Check | Tier | Severity | Mode | Scope | Pass criterion | Status in this release |
|---|---|---|---|---|---|---|---|
| SYN-01 | Synthetic API probe: create and delete a ConfigMap | T1 | major | automated | cluster | Succeeds | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| SYN-02 | Synthetic DNS probe | T1 | major | automated | cluster | In-cluster and external names resolve | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| SYN-03 | Synthetic HTTP probe through the load balancer VIP | T1 | major | automated | cluster | HTTP 200 | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| SYN-04 | Synthetic storage probe | T1 | major | automated | cluster | Write and read on a canary PVC | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |
| SYN-05 | Synthetic registry probe | T1 | major | automated | cluster | Pull a small image by digest | SKIP: Not implemented in this release; run this test by hand if your SLO tier requires it. |

Verify by hand and remediation:


## OPS Operational readiness

| ID | Check | Tier | Severity | Mode | Scope | Pass criterion | Status in this release |
|---|---|---|---|---|---|---|---|
| OPS-01 | Runbooks exist for the top failure scenarios | T0 | major | attestation | site | Current attestation record | implemented |
| OPS-02 | On-call rota and escalation path defined | T0 | major | attestation | site | Current attestation record | implemented |
| OPS-03 | Change coordination agreed between underlay and platform teams | T0 | major | attestation | site | Current attestation record | implemented |
| OPS-04 | Backup restore drill completed within policy period | T0 | major | attestation | site | Current attestation record | implemented |
| OPS-05 | Compatibility file within allowed age | T0 | major | automated | site | Bundled compatibility matrix is authoritative and younger than the configured age | implemented |

Verify by hand and remediation:

- **OPS-01** verify: Open the evidence link in the attestation record and confirm the runbooks are current. Remediation: Write or review the runbooks, then record an attestation file with owner, date, evidence and expiry.
- **OPS-02** verify: Open the evidence link and confirm the rota covers the go-live date. Remediation: Define the rota and record an attestation.
- **OPS-03** verify: Open the evidence link and confirm both teams signed. Remediation: Agree the process and record an attestation.
- **OPS-04** verify: Open the evidence link: date and result of the last drill. Remediation: Run a restore drill for vCenter, NSX and Avi and record the result.
- **OPS-05** verify: vks-validator version shows the matrix date; compare with the date of your last review of the interoperability matrix. Remediation: Curate data/compat/matrix.yaml from the Broadcom Product Interoperability Matrix and release notes, set authoritative true and the as_of date, and rebuild the image.

## PHY Physical layer

| ID | Check | Tier | Severity | Mode | Scope | Pass criterion | Status in this release |
|---|---|---|---|---|---|---|---|
| PHY-01 | Redundant power and uplinks per host | T0 | major | attestation | site | Current attestation record | implemented |
| PHY-02 | Top-of-rack switch failure tested | T0 | major | attestation | site | Current attestation record | implemented |
| PHY-03 | Upstream BGP peers and firewall rules match the design | T0 | major | attestation | site | Current attestation record | implemented |
| PHY-04 | Physical MTU end to end | T0 | major | attestation | site | Current attestation record (NSX-04 covers the NSX side) | implemented |

Verify by hand and remediation:

- **PHY-01** verify: Open the evidence link: cabling and power audit. Remediation: Verify on site and record an attestation.
- **PHY-02** verify: Open the evidence link: test record. Remediation: Run the switch failure test in a maintenance window and record the result.
- **PHY-03** verify: Open the evidence link: design review. Remediation: Review with the network team and record an attestation.
- **PHY-04** verify: Open the evidence link; see also NSX-04. Remediation: Have the network team confirm switch MTU and record an attestation.
