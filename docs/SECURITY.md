# Security

For reviewers who approve the tool, and for operators who run it.

## What the tool does to your systems

It reads. It does not create, change or delete any object in vCenter, NSX, Avi, the registry or
Kubernetes. All product access is in `src/vks_validator/adapters/`; the complete list of requests
that are not a plain GET is:

| Request | Why | Effect |
|---|---|---|
| vCenter `POST /api/session`, `DELETE /api/session` | Log in and log out | A session that ends with the run |
| vCenter pyVmomi login and logout | Host, cluster, VM and licence properties not offered by the REST API | A session that ends with the run |
| Avi `POST /login` | Log in | A session |
| Registry token request | Standard OCI token flow, when the registry asks for it | A short-lived pull token |
| Kubernetes `POST selfsubjectaccessreviews` | SEC-12 asks the API server whether the validator's own account could delete or create objects | Answered in memory; Kubernetes does not store this object |
| One anonymous `GET /api/v1/namespaces` per cluster | CP-08 proves anonymous access is rejected | Expected answer: 401 or 403 |
| TLS handshakes and one HTTP GET per endpoint and probe URL | Certificate lifetime, protocol version, clock skew, data path | None |

Tier T2 (disruptive) is refused at start-up. Tier T1 has no implemented check in this release.

Load on the management planes is bounded: `run.rate_limit_per_s` (default 20 calls per second in
total), `run.concurrency` (default 8), per-call and per-check timeouts, and a cache so the same JSON
resource is fetched once per run.

## Network behaviour

The tool connects only to hosts named in the configuration. It makes no update check, no telemetry
call, no DNS lookup of anything else, and ignores proxy environment variables. A unit test runs the
complete demo with every socket function replaced by one that fails. The HTML report references no
external resource.

## Credentials

| Rule | How it is enforced |
|---|---|
| No password in the config file | A `password` key is rejected by the schema |
| Secrets come from the environment or from files | `password_env`, `password_file`, kubeconfig files |
| Secrets never reach an output | Every loaded secret is registered with a redactor that masks it in console output, `events.jsonl` and all report files. Patterns for bearer tokens, JWTs, private keys and `password=`-style pairs are masked too. A test plants secrets in API responses and searches every output file |
| Secrets are not written to disk | One exception: a kubeconfig client certificate and key are written to the in-memory `/tmp` with mode 0600 for the moment the TLS library loads them, then removed |
| Least privilege | Read-only roles per system (RUNBOOK step 2). The Kubernetes ClusterRole grants no access to Secrets. SEC-12 fails when the validator's own account can delete or create workloads |
| TLS is verified | Against the CA you provide. `verify_tls: false` is possible, is logged as a warning event, and should not be used for a sign-off run |

`clusters[].kubeconfig_from_supervisor: true` reads the cluster's administrator kubeconfig Secret.
It is off by default and needs Secret read access on the Supervisor namespace; prefer a kubeconfig
file with a read-only token.

## The image

| Control | State |
|---|---|
| Base | VMware Photon OS 5, pinned by digest |
| Runtime stage | `FROM scratch` plus a filesystem with only the packages Python needs |
| User | UID/GID 10001, `/sbin/nologin`, no home directory |
| Root filesystem | Works read-only; writes only to the mounted `/out` and a small in-memory `/tmp` |
| Capabilities | None needed; run with `--cap-drop ALL` and `no-new-privileges` |
| setuid/setgid files | None (removed at build, checked by Dockle) |
| Package manager, pip, compiler, network tools | Not present |
| Shell | bash and coreutils are present as dependencies of the Photon python3 package; the validator never starts a subprocess |
| Python dependencies | 7 direct, pinned with hashes; installed with the index disabled |
| Kubernetes | Job manifest meets the restricted Pod Security Standard: non-root, read-only root, all capabilities dropped, seccomp RuntimeDefault, no privilege escalation |

Recommended run flags (used throughout the runbook):

```bash
docker run --rm --read-only --cap-drop ALL --security-opt no-new-privileges --tmpfs /tmp:rw,noexec,nosuid,size=16m ...
```

## Supply chain

| Evidence in the bundle | Produced by |
|---|---|
| `evidence/sbom.cdx.json`, `sbom.spdx.json` | syft |
| `evidence/grype.json`, `trivy-vuln.json` | CVE scans; the gate fails on Critical or High |
| `evidence/dockle.json` | CIS Docker image benchmark |
| `evidence/trivy-secret-*.json` | Secret scan of image and source |
| `evidence/hadolint.txt` | Containerfile lint |
| `evidence/licenses.csv` | Licence inventory |
| `evidence/tool-versions.txt`, `base-image.txt` | Scanner versions, image ID, base digest |
| `SHA256SUMS`, `SHA256SUMS.sig`, `cosign.pub` | Integrity and origin of the whole bundle; verifiable offline |

## What the reports contain

Host names, IP addresses, object names, versions, certificate subjects and expiry dates, and
finding details. No credentials. Treat the output folder as internal operational data.

## Limits you should know

- A clean CVE scan describes the scan date. Rebuild and rescan on your patch cadence.
- The bundle signature proves origin only if the public key reached you by a trusted, separate path.
- The tool reports what the APIs return. A compromised management plane can lie to it; the manual
  spot-check in the runbook exists for this reason.
- The Photon packages in the image keep their own licences (see `licenses.csv`), including GPL
  components such as bash and glibc. Check your redistribution obligations.

## Reporting a problem

Report a suspected vulnerability privately to the repository owner, with the tool version
(`vks-validator version`) and, if possible, the redacted `events.jsonl`.
