# Troubleshooting

Start with the exit code, then the error code, then the event log.

## By exit code

| Exit code | Meaning | Go to |
|---|---|---|
| 0, 10, 20 | The validator worked; the number is the verdict | REPORT-GUIDE.md |
| 30 | The validator could not complete. The line starting with `ERROR [VKS-E...]` names the cause and gives a hint | Error codes below |
| 125, 126, 127 | The container engine could not start the container | "Container does not start" below |
| 137 | The container was killed, usually out of memory | Raise the memory limit to 512 MiB |

A single check that cannot run does **not** produce exit 30. It is reported as status ERROR inside
a normal report, with its own error code.

## By error code

| Code | Meaning | Usual cause | Fix |
|---|---|---|---|
| VKS-E100 | Configuration problem | Unknown or mistyped key; missing file; `T2` requested; malformed policy entry; exec-plugin kubeconfig | The message names the key or file. Compare with `examples/validator.yaml` and CONFIG-REFERENCE.md |
| VKS-E110 | A credential is missing | Environment variable not passed; credential file not mounted or not readable by UID 10001 | Add `--env-file creds.env`; check the variable name matches `password_env` |
| VKS-E200 | Endpoint not reachable | DNS, routing, firewall, wrong port, untrusted certificate, timeout | Read the hint: it distinguishes "does not resolve", "port is closed", "certificate is not trusted", "no answer within the timeout". Test from the jump host with `curl -v https://<host>/` |
| VKS-E210 | Access denied (HTTP 401 or 403) | Wrong password; account locked; role missing or not propagated | Log in to the product UI with the same account; assign the role from RUNBOOK step 2 |
| VKS-E220 | The endpoint answered with an unexpected error or format | HTTP 5xx after retries; HTTP 4xx other than 401/403/404; not JSON | Check the product's own health; if the product is healthy, see VERIFY.md for that API |
| VKS-E221 | The API path or object does not exist (HTTP 404) | API differs in this product version; object name differs; feature not installed | VERIFY.md lists the path and how to confirm it; override names under `components:` |
| VKS-E300 | Timeout | A check exceeded `run.check_timeout_s`, or the run exceeded `run.time_budget_s` | Raise the value, or narrow the run with `--only` |
| VKS-E900 | Unexpected internal error | A defect in the tool, or data in a shape the check did not expect | Keep `events.jsonl` (it holds the exception) and report it. Other checks are not affected |

## By symptom

| Symptom | Cause | Fix |
|---|---|---|
| `Cannot write to the output folder /out` | The host folder is not writable for UID 10001 | `sudo chown 10001:10001 out`, or add `--user "$(id -u):$(id -g)"` |
| `Environment variable ... is not set` | `--env-file` missing, or a line in `creds.env` is empty | Fill the value; no quotes, no spaces around `=` |
| `certificate is not trusted` | `ca_bundle` missing, wrong, or lacks an intermediate CA | Put the full issuing chain in the PEM file. Show the server chain with `openssl s_client -connect <host>:443 -showcerts` |
| `host name does not resolve` | The container has no DNS for the management domain | Add `--dns <server>` or `--add-host <fqdn>:<ip>` to `docker run` |
| `uses an exec or auth-provider plugin` | The kubeconfig calls `kubectl-vsphere` or similar | Build a token kubeconfig (RUNBOOK step 5.3) |
| Every NSX or Avi check is SKIP | The `nsx:` or `avi:` section is absent | Intended when the product is not used; otherwise add the section |
| Every check of one system is ERROR with the same text | The pre-flight call to that system failed | Fix that one connection; `discover` shows it under `unusable` |
| A whole domain is SKIP "requires ..." | A prerequisite is not configured (for example `observability.prometheus_url`, `lifecycle.target_kubernetes_version`) | Configure it, or accept the skip |
| OPS-05 fails | The compatibility matrix is the shipped sample, or older than `matrix_max_age_days` | RUNBOOK step 7.2 |
| OPS-0x or PHY-0x fails with "No attestation record found" | No file in `policy/attestations/` has that `check:` | RUNBOOK step 6 |
| Verdict is GO WITH CONDITIONS although nothing failed | A coverage gap (the profile mandates T1/T2) or a check ended in ERROR | Read "Why" in the report; REPORT-GUIDE.md "Two safety rules" |
| A check reports something you know is wrong | Product-specific assumption does not hold on your release | VERIFY.md; then `explain <ID>` and the "verify by hand" step |
| `verify-and-load.sh`: `A file does not match SHA256SUMS` | Transfer damage or modification | Transfer again; if it repeats, treat as a security event |
| `verify-and-load.sh`: `Signature verification failed` | Wrong public key, or the bundle was changed after signing | Check you use the key of the build team; do not load the image |

## Container does not start

| Message | Fix |
|---|---|
| `permission denied` on a mounted file | SELinux: add `:Z` to the volume (`-v "$PWD/config:/config:ro,Z"`); or file mode: make it readable for UID 10001 |
| `read-only file system` for a path other than `/out` or `/tmp` | You pointed `--out` somewhere else; mount a writable volume there |
| `exec format error` | The image was built for another CPU architecture; build on the same architecture as the jump host |

## Using the event log

`events.jsonl` has one JSON object per line. Every line carries `ts`, `level`, `event`, `message`
and `run_id`; most carry more fields.

| Event | When | Useful fields |
|---|---|---|
| `run.started` | Start | `site`, `profile`, `tiers`, `mode` |
| `preflight.ok`, `preflight.failed` | First contact with each system | `system`, `error_code` |
| `discovery.finished`, `discovery.note` | After discovery | `capabilities`, `topology` |
| `api.call` | Every request (DEBUG; on the console with `-v`) | `system`, `method`, `path`, `status`, `duration_ms` |
| `api.retry` | A request is retried | `system`, `path` |
| `tls.verification_disabled` | `verify_tls: false` is in effect | `system` |
| `check.finished` | Every check and target | `check_id`, `target`, `status`, `duration_ms`, `error_code` |
| `check.crashed` | A check raised an unexpected exception | `check_id`, `exception` |
| `report.writing` | Before the files are written | |
| `run.finished` | End | `verdict`, `score`, `counts`, `exit_code` |
| `validator.error`, `validator.crashed`, `validator.interrupted` | The run stopped with exit 30 | `error_code`, `hint`, `exception` |

Examples:

```bash
grep '"event": "check.finished"' events.jsonl | grep -v '"status": "PASS"'
```

```bash
grep '"event": "api.call"' events.jsonl | grep -i '"system": "nsx"' | grep -v '"status": 200'
```

```bash
python3 -c 'import json,sys; [print(e["duration_ms"], e["check_id"], e["target"]) for e in map(json.loads, open(sys.argv[1])) if e["event"]=="check.finished"]' events.jsonl | sort -n | tail
```

## Asking for help

Send: the command you ran, the console output, `events.jsonl`, and the output of
`vks-validator version`. All of them are redacted by the tool, but read them once before sending.
