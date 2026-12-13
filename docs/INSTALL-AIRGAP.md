# Build, screen, transfer and load

This is the detail behind runbook steps 3 and 4.

## What gets built

| Property | Value |
|---|---|
| Base | VMware Photon OS 5, pinned by digest at build time (recorded in the image labels and in `evidence/base-image.txt`) |
| Build | Two stages. The runtime stage starts `FROM scratch` and receives a root filesystem that holds only the Photon packages Python needs, plus the validator |
| In the image | Python, the validator, its 7 direct Python dependencies (19 packages with their dependencies), the documents and examples |
| Not in the image | Package manager (tdnf, rpm), pip, compiler, curl/wget, kubectl, any scanner or load tool, any credential |
| Also present | bash and coreutils, because the Photon `python3` package depends on them. Nothing in the validator invokes a shell |
| User | UID/GID 10001, no shell, no home directory |
| Size | about 80 MB compressed |
| Python dependencies | Pinned with hashes in `requirements.lock`; downloaded as binary wheels, then installed with the package index switched off |

## Connected side

### 1. Tools

| Tool | Used for | Required |
|---|---|---|
| docker (with BuildKit) or podman | build, save | yes |
| hadolint | Containerfile lint | yes |
| syft | SBOM (CycloneDX and SPDX) | yes |
| trivy | CVE scan, secret scan | yes, or grype for CVEs (secret scan needs trivy) |
| grype | CVE scan | optional second opinion |
| dockle | CIS image benchmark | yes |
| cosign | signature | yes, unless you make a lab bundle with `--unsigned` |

### 2. Build

```bash
packaging/build.sh
```

| Variable | Default | Purpose |
|---|---|---|
| `IMAGE` | `vks-validator` | Image name, for example `registry.example/platform/vks-validator` |
| `ENGINE` | `docker` | `podman` also works |
| `BASE_TAG` | `photon:5.0` | Use your internal mirror of the Photon image here |
| `BUILD_CA` | unset | PEM bundle of a TLS-inspecting proxy; mounted as a build secret, not stored in the image |
| `PIP_INDEX_URL` | `https://pypi.org/simple` | Your internal Python package mirror |
| `HTTPS_PROXY` etc. | from the shell | Passed to the build steps only |

The build needs to reach the Photon package repository (`packages.broadcom.com`) and a Python
package index (`pypi.org`, or your mirror through `PIP_INDEX_URL`).
It ends by running `self-test` inside the new image with no network and a read-only filesystem.

### 3. Screen

```bash
packaging/scan.sh
```

| Gate | Tool | Fails when |
|---|---|---|
| hadolint | hadolint | Any finding at warning level or above |
| sbom | syft | The SBOM cannot be produced |
| vulns | grype, trivy | Any Critical or High CVE; or the scanner did not recognise the operating system (an empty result would then be meaningless) |
| dockle | dockle | Any finding at WARN or FATAL |
| secrets | trivy | A secret is found in the image or the source tree |
| licences | from the SBOM | never; it writes `licenses.csv` for your legal review |

Result: `build/evidence/SCAN-SUMMARY.md` and the raw outputs. Exit code 0 means every gate passed;
1 means a gate failed; 3 means a gate could not run (for example a scanner database could not be
downloaded). `ALLOW_NOT_RUN=1` accepts the third case; the summary then says `INCOMPLETE`, never PASS.

| Variable | Default | Purpose |
|---|---|---|
| `FAIL_ON` | `high` | grype threshold |
| `TRIVY_SEVERITY` | `CRITICAL,HIGH` | trivy threshold |
| `IGNORE_UNFIXED` | `0` | `1` ignores CVEs that have no fixed package yet; record who decided |

A clean scan is true on the day of the scan. Rebuild and rescan monthly and whenever a Critical CVE
is announced for Photon OS, Python or one of the Python packages.

If a CVE cannot be fixed by rebuilding (no fixed package yet), the decision to ship belongs to your
security team. Record it; do not edit the evidence.

### 4. Sign and export

Create a signing key pair once and keep the private key in your secrets vault:

```bash
cosign generate-key-pair
```

```bash
COSIGN_KEY=/secure/cosign.key packaging/export.sh
```

`export.sh` refuses to run when the scan evidence is missing, belongs to a different image build,
or is not PASS. It writes `dist/vks-validator-<version>-bundle.tar` and its `.sha256`.

| In the bundle | Purpose |
|---|---|
| `vks-validator-<version>.tar` | The image archive |
| `SHA256SUMS`, `SHA256SUMS.sig` | Checksums of every file, and an ECDSA P-256 signature over them |
| `cosign.pub` | The public key that matches the signature |
| `BUNDLE-INFO.txt` | Image ID, version, source revision, screening result |
| `evidence/` | SBOMs, scanner outputs, tool versions, summary |
| `docs/`, `examples/` | This documentation and the sample configuration |
| `verify-and-load.sh` | The script for the air-gapped side |

The signature is made without a transparency log, so it can be verified with no network.
Tell the receiving site the public key fingerprint through a separate channel.

## Air-gapped side

```bash
sha256sum -c vks-validator-0.1.0-bundle.tar.sha256
```

```bash
tar -xf vks-validator-0.1.0-bundle.tar && cd vks-validator-0.1.0-bundle
```

```bash
PUBKEY=/trusted/cosign.pub ./verify-and-load.sh
```

| Step | What it proves | Stops when |
|---|---|---|
| 1 Checksums | No file was damaged, added or removed | Any mismatch, or a file not listed in `SHA256SUMS` |
| 2 Signature | `SHA256SUMS` was signed by the holder of the key | Verification fails; or the bundle is unsigned and `ALLOW_UNSIGNED=1` is not set |
| 3 Evidence | Shows the screening table | (warns when the result is not PASS) |
| 4 Load | The image is in the local engine; optional push with `PUSH_TO=` | Load or push fails |
| 5 Self-test | The image is complete and runs hardened | Self-test fails |

`PUBKEY` should be the key file you already trust. Without it, the script uses the key from inside
the bundle and prints its fingerprint for you to compare. cosign is used when present; otherwise
openssl verifies the same signature:

```bash
base64 -d SHA256SUMS.sig > sig.bin && openssl dgst -sha256 -verify cosign.pub -signature sig.bin SHA256SUMS
```

## Running in a cluster instead of on a jump host

`deploy/k8s/job.yaml` runs the same image as a Job that meets the restricted Pod Security Standard;
`deploy/k8s/networkpolicy.yaml` limits its egress to the endpoints you list. The comments at the
top of the Job file give the three `kubectl create` commands for its config, policy and credentials.
