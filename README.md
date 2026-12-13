# vks-validator

Automated, read-only validation of vSphere Kubernetes Service (VKS) clusters on VMware Cloud
Foundation before they are promoted to production. It runs from one container image, needs no
internet access, and ends in a scored verdict: **GO**, **GO WITH CONDITIONS** or **NO-GO**.

It implements the promotion gate of the requirement *"VKS on VCF Automated Cluster Validation,
Parameters and LLM User Story"*: 171 catalogued checks in 20 domains, of which the 110 read-only
(tier T0) checks and attestations are implemented in this release. Functional (T1) and disruptive
(T2) tests are catalogued and reported as SKIP; they never raise or lower the score.

| You need | The tool gives you |
|---|---|
| To run where there is no internet | No call leaves the endpoints you configure. Data files, report template and fonts are inside the image. |
| One thing to ship | A Photon OS 5 image and a signed transfer bundle with checksums, SBOM and scan evidence. |
| To pass security screening | Non-root, read-only root filesystem, no capabilities, no package manager or compiler in the image, a scripted scan gate. |
| A report people can check | One self-contained `report.html`, plus Markdown, JSON, CSV and JUnit. Every finding has a "verify by hand" step. |
| To know what happened | Stable error codes, a JSON-lines event log, secrets redacted everywhere, exit codes that carry the verdict. |

## Five-minute look, no infrastructure needed

```bash
packaging/build.sh
```

```bash
mkdir -p out && chmod 0777 out
```

```bash
docker run --rm --network none --read-only --cap-drop ALL -v "$PWD/out:/out" vks-validator:0.1.0 demo
```

Open `out/report.html`. The demo replays bundled sample data, so its NO-GO verdict describes the
sample, not your site.

## Real use

Follow **[docs/RUNBOOK.md](docs/RUNBOOK.md)** from step 1. It is a numbered procedure: accounts,
build and screening on the connected side, transfer and verification on the air-gapped side,
configuration, dry run, run, reading the report, manual spot-check and sign-off.

Before the first run against a real site, work through **[docs/VERIFY.md](docs/VERIFY.md)**. Nothing
in this repository has been run against a live VCF, NSX or Avi system yet; that document lists
every product-specific assumption and how to confirm it.

## Documents

| Document | Use it when |
|---|---|
| [RUNBOOK.md](docs/RUNBOOK.md) | You run a validation, start to finish |
| [INSTALL-AIRGAP.md](docs/INSTALL-AIRGAP.md) | You build, screen, transfer and load the image |
| [CONFIG-REFERENCE.md](docs/CONFIG-REFERENCE.md) | You write `validator.yaml` and the policy files |
| [REPORT-GUIDE.md](docs/REPORT-GUIDE.md) | You read a report or need the scoring rules |
| [CHECK-CATALOGUE.md](docs/CHECK-CATALOGUE.md) | You want to know what a check does (generated) |
| [TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) | Something failed: by exit code, error code and log event |
| [SECURITY.md](docs/SECURITY.md) | You review the tool for security approval |
| [VERIFY.md](docs/VERIFY.md) | You prepare the first run on a VCF release |
| [ADDING-A-CHECK.md](docs/ADDING-A-CHECK.md) | You extend the tool |

## Commands

| Command | Purpose | Connects to your systems |
|---|---|---|
| `self-test` | Proves the image is complete | no |
| `demo --out DIR` | Full report set from sample data | no |
| `plan --config FILE` | Lists what `run` would do | no |
| `discover --config FILE` | Versions, topology, reachability of each endpoint | yes, read-only |
| `run --config FILE --out DIR` | The validation; exit code is the verdict | yes, read-only |
| `explain ID`, `list-checks` | Catalogue lookup | no |
| `compare OLD NEW` | Regressions between two `results.json` files | no |
| `report results.json --out DIR` | Rebuild reports from a results file | no |
| `verify DIR` | Check a report folder against `manifest.sha256` | no |

Exit codes of `run`: `0` GO, `10` GO WITH CONDITIONS, `20` NO-GO, `30` the validator itself failed.

## Development

```bash
python -m venv .venv && . .venv/bin/activate && pip install -r requirements.lock && pip install -e . pytest pytest-cov ruff mypy types-PyYAML
```

```bash
ruff check src tools tests && mypy && pytest -q -p no:logging --cov=vks_validator
```

Python 3.11 or newer. The image uses the Python that Photon OS 5 ships.
