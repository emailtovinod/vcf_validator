# Runbook: validating a VKS cluster for production promotion

Follow the steps in order. Each step says where it runs, what to type, and what you must see before
you continue. If the result differs, stop and go to [TROUBLESHOOTING.md](TROUBLESHOOTING.md).

| Term | Meaning |
|---|---|
| Connected side | A build host with internet access (or access to your internal mirrors) |
| Air-gapped side | The jump host inside the isolated environment that can reach vCenter, NSX, Avi, the registry and the Kubernetes API servers on TCP 443/6443 |
| `ENGINE` | `docker`, `podman` or `nerdctl`; the commands below show `docker` |

Time needed: about one hour the first time, ten minutes for a repeat run. The run itself takes
one to five minutes for two clusters.

The validation is **read-only**. It creates, changes and deletes nothing in vCenter, NSX, Avi, the
registry or Kubernetes. The only non-GET requests are the session logins and one in-memory
permission question to each API server ([SECURITY.md](SECURITY.md), "What the tool sends").

---

## Step 1. Check the prerequisites

| # | Item | Where | How to check |
|---|---|---|---|
| 1.1 | Container engine | both sides | `docker version` prints a server version |
| 1.2 | `sha256sum`, `tar`, and `cosign` or `openssl` | air-gapped side | `openssl version` |
| 1.3 | Scanners `hadolint`, `syft`, `trivy` and/or `grype`, `dockle`, and `cosign` | connected side | each `--version` |
| 1.4 | Network path from the jump host to every endpoint | air-gapped side | `curl -sk -o /dev/null -w '%{http_code}\n' https://<vcenter>/` prints a number |
| 1.5 | The issuing CA certificate(s) of your endpoints as a PEM file | air-gapped side | `openssl x509 -in site-root-ca.pem -noout -subject` |
| 1.6 | The curated compatibility matrix for your VCF release | air-gapped side | see step 7 |

## Step 2. Create the read-only service accounts

Create one dedicated account per system. Do not reuse an administrator account: the report proves
least privilege only if the account has it (check SEC-12 tests this for Kubernetes).

| System | Account | Role to assign | Note |
|---|---|---|---|
| vCenter | `svc-vks-validator@vsphere.local` | **Read-only**, global permission, propagate to children | Appliance health, backup and local-account APIs may need more; see VERIFY.md item V-1 |
| NSX | `svc-vks-validator` (local or vIDM/LDAP) | **Auditor** | |
| Avi | `svc-vks-validator` | A role with read access to all objects, in the tenant you validate | VERIFY.md item A-1 |
| Registry (Harbor) | robot account | Pull only, on the projects that hold platform images | Reading robot expiry (REG-04) needs more; VERIFY.md item R-1 |
| Supervisor | ServiceAccount or SSO user | `deploy/k8s/rbac-supervisor.yaml`, or namespace "Can view" | VERIFY.md item S-5 |
| Each VKS cluster | ServiceAccount `vks-validator` | `deploy/k8s/rbac-cluster.yaml` | No access to Secrets |
| Grafana (optional) | service account | Viewer | |

For each VKS cluster, as a cluster administrator:

```bash
kubectl apply -f deploy/k8s/rbac-cluster.yaml
```

```bash
kubectl -n vks-validator create token vks-validator --duration=8h
```

Put the token into a kubeconfig file for the validator (step 5.3). A token that expires the same
day is the right choice: the validation is a short, attended activity.

**You must see:** `clusterrole.rbac.authorization.k8s.io/vks-validator-readonly created` and a token.

## Step 3. Build, screen and export the image (connected side)

Full detail and options are in [INSTALL-AIRGAP.md](INSTALL-AIRGAP.md). The short form:

```bash
packaging/build.sh
```

**You must see:** `Self-test passed.` and `Built vks-validator:<version>`.

```bash
packaging/scan.sh
```

**You must see:** the summary table with `Overall: **PASS**`. On `FAIL`, do not continue; rebuild on a
newer base image or newer locked dependencies and scan again. On `INCOMPLETE` a scanner did not run;
install it or get a recorded decision from your security team.

```bash
COSIGN_KEY=/secure/cosign.key packaging/export.sh
```

**You must see:** `Bundle: dist/vks-validator-<version>-bundle.tar` and a public key fingerprint.
Send the fingerprint to the receiving engineer by a different channel than the bundle (for example
read it out on a call).

## Step 4. Transfer, verify and load (air-gapped side)

Move `vks-validator-<version>-bundle.tar` and its `.sha256` file through your approved transfer
process. Then, on the jump host:

```bash
sha256sum -c vks-validator-0.1.0-bundle.tar.sha256
```

```bash
tar -xf vks-validator-0.1.0-bundle.tar && cd vks-validator-0.1.0-bundle
```

```bash
./verify-and-load.sh
```

**You must see**, in this order: `ok: <n> files match.`, `ok: signature verified`, the screening
table, `Loaded image`, `Self-test passed.`, `Ready.` Compare the printed public key fingerprint
with the one you received separately. If they differ, stop: do not use the image.

To also publish the image to your internal registry, add `PUSH_TO=harbor.site.example/platform`
in front of the command.

## Step 5. Prepare the configuration

Work in a new folder on the jump host, for example `~/vks-validation`.

5.1 Create the folders and copy the samples from the bundle:

```bash
mkdir -p config/ca policy/attestations out && cp examples/validator.yaml config/ && cp examples/creds.env.example creds.env && cp -r examples/policy/. policy/ && chmod 600 creds.env
```

5.2 Copy your CA file to `config/ca/site-root-ca.pem`.

5.3 Create one kubeconfig per cluster and one for the Supervisor in `config/`. The image cannot
run login plugins, so the file must carry a token or a client certificate. Template:

```yaml
apiVersion: v1
kind: Config
current-context: main
clusters:
  - name: c
    cluster:
      server: https://<api-server-vip>:6443
      certificate-authority-data: <base64 of the cluster CA>
contexts:
  - {name: main, context: {cluster: c, user: u}}
users:
  - {name: u, user: {token: <token from step 2>}}
```

5.4 Edit `config/validator.yaml`. Every key is commented in the file and described in
[CONFIG-REFERENCE.md](CONFIG-REFERENCE.md). Delete the sections for products you do not have
(for example `avi:`); their checks then report SKIP.

5.5 Fill in `creds.env`. Passwords go only here (or in files referenced by `password_file`),
never in `validator.yaml`; the tool rejects a config that contains a `password:` key.

5.6 Make the output folder writable for the container user (UID 10001):

```bash
sudo chown 10001:10001 out
```

If you cannot use `sudo`, add `--user "$(id -u):$(id -g)"` to every `docker run` below instead.

## Step 6. Record the human decisions

Some checks need a decision that only a person can make. The tool never guesses these; it reads
them from files in `policy/`, each with an owner and an expiry date.

| File | What to record | Checks |
|---|---|---|
| `policy/attestations/*.yaml` | One file per attested item: runbooks, on-call, change coordination, restore drill, power and uplink redundancy, switch failure test, upstream design match, physical MTU | OPS-01..04, PHY-01..04 |
| `policy/allowlists.yaml` | Approved cluster-admin subjects, privileged namespaces, risky pods, any-any firewall rules | SEC-02, SEC-03, SEC-08, NSX-09 |
| `policy/waivers.yaml` | A time-limited acceptance of one specific finding | any |
| `policy/required-images.yaml` | Images that must be in the registry before the next rollout | REG-05, LCM-06 |

A missing or expired attestation fails its check. A waived failure is shown as WARN with the
waiver text, so it stays visible. Start with empty waivers; add one only after you have seen the
finding and someone accountable has accepted it.

## Step 7. First use on this VCF release: confirm assumptions and the compatibility matrix

7.1 Work through [VERIFY.md](VERIFY.md). It lists every product-specific API path, object name
and role assumption, with the command that confirms each one. Record deviations under
`components:` in `validator.yaml`.

7.2 The image ships a **sample** compatibility matrix. With it, OPS-05 fails by design and the
version checks say their result is not authoritative. Fill `policy/compatibility-matrix.yaml` from
the Broadcom Product Interoperability Matrix and the VKS release notes for your release, set
`authoritative: true` and `as_of` to today's date, and set
`lifecycle.compatibility_matrix_file: /policy/compatibility-matrix.yaml`.

## Step 8. Dry run

Define the common part of the command once per shell session:

```bash
RUN="docker run --rm --read-only --cap-drop ALL --security-opt no-new-privileges --tmpfs /tmp:rw,noexec,nosuid,size=16m --env-file creds.env -v $PWD/config:/config:ro -v $PWD/policy:/policy:ro -v $PWD/out:/out vks-validator:0.1.0"
```

8.1 The plan. Makes no connection:

```bash
$RUN plan --config /config/validator.yaml
```

**You must see:** a table and a last line such as `110 check(s) would run, 10 would be skipped.`
Read the skipped lines; each says why. An unexpected skip usually means a missing config section.

8.2 Reachability and discovery. Connects read-only:

```bash
$RUN discover --config /config/validator.yaml
```

**You must see:** JSON with the versions of vCenter, NSX, Avi, the Supervisor and each cluster, and
`"unusable": {}`. Anything listed under `unusable` has an error code and a hint; fix it now.

## Step 9. Run the validation

```bash
$RUN run --config /config/validator.yaml --out /out/$(date -u +%Y%m%dT%H%MZ)
```

```bash
echo "exit code: $?"
```

Run the second command immediately after the first. **You must see** a verdict line and one of
these exit codes:

| Exit code | Verdict | Meaning | What you do |
|---|---|---|---|
| 0 | GO | Score 90 or more, no Critical or Major failure | Step 10, then sign-off |
| 10 | GO WITH CONDITIONS | A Major failure, a score of 70 to 89, a check that could not run, or a coverage gap | Step 10; agree owners and dates for each condition |
| 20 | NO-GO | A Critical failure or a score below 70 | Step 10; fix, then run again (step 12) |
| 30 | (none) | The validator could not complete | TROUBLESHOOTING.md; this says nothing about the cluster |

Useful options: `--only NSX --only CP-02` (a domain or single checks), `--profile gold`,
`-v` (every API call on the console), `-q` (findings only).

## Step 10. Read the report

Open `out/<timestamp>/report.html` in any browser; it is one file and loads nothing from the
network. [REPORT-GUIDE.md](REPORT-GUIDE.md) explains every section. Read in this order:

1. **Verdict and "Why".** The reasons are complete: every rule that affected the verdict is listed.
2. **Notes under the verdict.** "Sample compatibility data" or "Replay run" mean the result is not valid for sign-off.
3. **Section 3, Needs attention.** Every FAIL, ERROR and WARN, most severe first, with evidence and remediation.
4. **Section 4, Not covered.** What this run did not test. For Silver and above, the functional (T1) and resiliency (T2) tests must be covered by hand until a later release automates them.
5. **Section 2, Domain scorecard.** Where the weak areas are.

## Step 11. Spot-check by hand and sign off

The report is evidence for a decision, so a person confirms it reflects reality:

11.1 Confirm the report set is intact:

```bash
cd out/<timestamp> && sha256sum -c manifest.sha256
```

11.2 For **every FAIL** and at least **one PASS per domain**, perform the "Verify by hand" step
shown with the check (a UI path or a command) and confirm you observe the same thing.

11.3 Fill in the table in section 6 of the printed report (role, name, checks spot-checked,
agreement, date, signature). Usual signatories: platform engineer, network/NSX engineer, security,
service owner.

11.4 If a spot-check disagrees with the report, the report is wrong for that check. Do not sign.
Keep `events.jsonl` and raise it as a defect.

## Step 12. Fix, re-run and compare

After remediation, run step 9 again into a new folder, then list what changed:

```bash
$RUN compare /out/<old>/results.json /out/<new>/results.json
```

**You must see** your fixed checks under `Improvements` and `Regressions (0)`. The command exits 10
when anything regressed, which makes it usable in a pipeline.

## Step 13. Archive

Keep the whole `out/<timestamp>` folder with the signed report: `report.html`, `summary.md`,
`results.json`, `results.csv`, `junit.xml`, `events.jsonl`, `manifest.sha256`. The files contain
host names, object names and versions, but no credentials. Then delete `creds.env` and revoke the
tokens from step 2.

## Step 14. Keep it current

| When | Do |
|---|---|
| Monthly, and on any Critical CVE announcement | Rebuild and rescan (step 3), ship the new bundle |
| On every VCF, NSX, Avi or VKS upgrade | Repeat step 7 (VERIFY.md and the matrix), then validate again |
| Before `matrix_max_age_days` (180) passes | Refresh `as_of` in the matrix after reviewing it |
| Before any attestation or waiver expires | Renew it or let it lapse on purpose |
