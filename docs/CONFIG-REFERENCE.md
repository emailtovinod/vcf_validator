# Configuration reference

`validator.yaml` is YAML. Unknown keys are rejected with the key name, so a typing mistake cannot
silently disable a check. Start from `examples/validator.yaml`. Paths are paths **inside the
container** (`/config`, `/policy`).

## Top level

| Key | Required | Default | Meaning |
|---|---|---|---|
| `site.name` | yes | | Site name shown in every report |
| `site.environment` | no | `pre-production` | `production`, `pre-production` or `non-production` |
| `site.operator` | no | OS user | Name recorded as the person running the validation |
| `profile` | no | `silver` | SLO tier: `bronze`, `silver`, `gold`, `platinum` |
| `vcenter`, `nsx`, `avi`, `registry` | no | absent | Endpoints (below). An absent section means its checks SKIP |
| `supervisor` | no | absent | Supervisor access (below) |
| `clusters` | no | `[]` | VKS clusters to validate (below); names must be unique |
| `network`, `observability`, `lifecycle`, `addons` | no | | Expected values for specific checks (below) |
| `policy` | no | | Files with human decisions (below) |
| `thresholds` | no | `{}` | Overrides of single SLO profile values |
| `components` | no | `{}` | Overrides of expected object names and CRD paths; see VERIFY.md |
| `run` | no | | Execution limits (below) |
| `scoring.error_blocks_go` | no | `true` | A Critical or Major check that ends in ERROR caps the verdict at GO WITH CONDITIONS |

## Endpoints: `vcenter`, `nsx`, `avi`, `registry`

| Key | Default | Meaning |
|---|---|---|
| `host` | (required) | FQDN. Use the name in the certificate |
| `port` | `443` | |
| `username` | `""` | |
| `password_env` | | Name of the environment variable that holds the password |
| `password_file` | | Alternative: path of a file that holds only the password |
| `ca_bundle` | system trust | PEM file with the issuing CA |
| `verify_tls` | `true` | `false` disables verification; logged as event `tls.verification_disabled` |
| `avi.tenant` | `admin` | |
| `avi.api_version` | reported by the controller | Value of the `X-Avi-Version` header |
| `registry.type` | `harbor` | `generic` for any OCI registry (Harbor-only checks then SKIP) |
| `registry.approved_prefixes` | `[]` | Image references must start with one of these (SEC-07) |
| `registry.required_images_file` | | See policy files |

A key named `password` is rejected on purpose.

## `supervisor` and `clusters[]`

| Key | Default | Meaning |
|---|---|---|
| `supervisor.kubeconfig` | | Kubeconfig with a token or client certificate |
| `supervisor.context` | current-context | |
| `supervisor.in_cluster` | `false` | Use the Pod's ServiceAccount (when run as a Job on the Supervisor) |
| `supervisor.vcenter_cluster` | auto | vCenter cluster ID (`domain-c...`) when there is more than one Supervisor |
| `clusters[].name` | (required) | The Cluster object name |
| `clusters[].namespace` | (required) | The vSphere Namespace that owns it |
| `clusters[].kubeconfig`, `.context` | | As above |
| `clusters[].kubeconfig_from_supervisor` | `false` | Read the `<name>-kubeconfig` Secret through the Supervisor. This is an administrator credential and needs Secret read access; prefer a file with a read-only token |
| `clusters[].in_cluster` | `false` | |
| `clusters[].node_pool_label` | `run.tanzu.vmware.com/node-pool` | Label that names the node pool |
| `clusters[].expected_worker_taints` | `[]` | Taints that are intended, as `key=value:Effect` |

## Expected values

| Key | Used by | Meaning |
|---|---|---|
| `network.infrastructure_cidrs` | NET-02 | Ranges that pod and service CIDRs must not overlap |
| `network.probes[]` (`name`, `url`) | AVI-13 | URLs that must answer through the load balancer |
| `network.proxy` (`http_proxy`, `https_proxy`, `no_proxy`) | NET-10 | Expected cluster proxy settings |
| `observability.prometheus_url` | OBS | Prometheus base URL; absent means those checks SKIP |
| `observability.grafana_url`, `.grafana_token_env`, `.required_dashboards` | OBS-04 | |
| `observability.ca_bundle` | OBS | |
| `lifecycle.target_kubernetes_version` | LCM | The upgrade target; absent means upgrade-readiness checks SKIP |
| `lifecycle.compatibility_matrix_file` | INF-02, CP-06, ADD-05, AVI-02, LCM-05, OPS-05 | Your curated matrix; default is the bundled sample |
| `addons.required_packages` | ADD-04 | Package names that must be installed and reconciled |

## `policy`

| Key | File format |
|---|---|
| `waivers_file` | `waivers:` list of `check`, `target` (`site`, a cluster name or `*`), `owner`, `reason`, `expires` (ISO date) |
| `allowlists_file` | Four lists, `cluster_admin_subjects`, `risky_pods`, `privileged_namespaces`, `dfw_any_any_rules`; each entry `value`, `owner`, `expires` |
| `attestations_dir` | One YAML file per record: `check`, `owner`, `date`, `evidence`, `expires` |

A malformed entry stops the run with exit 30 and names the file and field. An expired entry is
ignored and the report says so.

## `run`

| Key | Default | Range | Meaning |
|---|---|---|---|
| `tiers` | `[T0]` | | `T2` is refused. `T1` is accepted but has no implemented check in this release |
| `concurrency` | 8 | 1 to 32 | Checks running at once |
| `check_timeout_s` | 60 | | One check; on expiry the check is ERROR (VKS-E300) |
| `time_budget_s` | 900 | | The whole run; checks not finished in time are ERROR (VKS-E300) |
| `http_timeout_s` | 15 | | One API call |
| `retries` | 2 | 0 to 5 | Retries on timeouts, connection errors and HTTP 5xx |
| `rate_limit_per_s` | 20 | | API calls per second across the run |
| `include`, `exclude` | `[]` | | Check IDs or domain prefixes |

## Thresholds by SLO profile

Values are starting points from the requirement. Override any of them under `thresholds:`.

| Threshold | Bronze 99.0% | Silver 99.5% | Gold 99.9% | Platinum 99.95% |
|---|---|---|---|---|
| Mandatory tiers | T0 | T0, T1 | T0, T1, T2 | T0, T1, T2 |
| `cert_min_days` | 14 | 30 | 45 | 60 |
| `license_min_days` | 30 | 30 | 30 | 30 |
| `password_min_days` | 30 | 30 | 30 | 30 |
| `headroom_min_pct` | 20 | 20 | 25 | 30 |
| `datastore_free_min_pct` | 20 | 20 | 20 | 20 |
| `clock_skew_max_s` | 2 | 2 | 2 | 2 |
| `backup_rpo_hours` | 72 | 24 | 24 | 12 |
| `controller_restart_max` | 5 | 5 | 5 | 5 |
| `pod_restart_max` | 10 | 10 | 10 | 10 |
| `api_p99_max_ms` | 1000 | 1000 | 1000 | 1000 |
| `min_control_plane_nodes` | 1 | 3 | 3 | 3 |
| `node_request_max_pct`, `node_cpu_max_pct`, `node_mem_max_pct` | 80 | 80 | 80 | 80 |
| `worker_share_max_pct` (largest share of workers in one zone or host) | 100 | 50 | 50 | 34 |
| `pod_cidr_free_min_pct` | 25 | 25 | 25 | 25 |
| `nsx_mtu_min` | 1600 | 1600 | 1600 | 1600 |
| `pool_usage_max_pct` | 80 | 80 | 80 | 80 |
| `avi_vs_health_min` | 90 | 90 | 90 | 95 |
| `probe_latency_max_ms` | 500 | 500 | 500 | 500 |
| `event_window_hours` | 24 | 24 | 24 | 24 |
| `psa_min_level` | baseline | baseline | baseline | restricted |
| `matrix_max_age_days` | 180 | 180 | 180 | 180 |
| `prometheus_retention_min_days` | 15 | 15 | 15 | 15 |
| `critical_event_reasons` | FailedMount, FailedAttachVolume, FailedScheduling, NodeNotReady, OOMKilling, FailedCreatePodSandBox, Evicted (all profiles) | | | |

`clock_skew_max_s` is 2, not the "under 1 s" of the requirement: skew is measured from the HTTP
`Date` header, which has one-second resolution. Verify sub-second skew by hand with `chronyc` if
your design needs it.

Domain weights per profile are in `src/vks_validator/data/profiles/<name>.yaml`.

## Compatibility matrix file

```yaml
as_of: "2026-12-01"          # date of your last review against Broadcom data
authoritative: true          # false marks sample data; OPS-05 then fails
releases:                    # a row matches when every discovered version starts with a listed prefix
  - name: vcf-9.0-site-a
    vcenter: ["9.0"]
    esxi: ["9.0"]
    nsx: ["9.0"]
    avi: ["31.1"]
    kubernetes: ["1.33", "1.34"]
kubernetes_addons:           # per Kubernetes minor: accepted image tag prefixes
  "1.33": {csi: ["v3.5"], cloud-provider: ["v1.33"]}
```
