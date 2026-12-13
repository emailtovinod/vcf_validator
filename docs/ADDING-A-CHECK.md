# Adding a check

A check is one catalogue entry, one function, one test. There is no central list to edit: modules
under `src/vks_validator/checks/` are discovered automatically.

## 1. Catalogue entry

Add (or find) the entry in `src/vks_validator/data/catalogue.yaml`. Defaults per domain are at the
top of the file; state only what differs.

```yaml
- {id: STO-10, title: Volume snapshot classes, severity: minor,
   expected: "At least one VolumeSnapshotClass exists",
   remediation: "Create a VolumeSnapshotClass for the vSphere CSI driver.",
   verify: "kubectl get volumesnapshotclass."}
```

| Field | Values | Note |
|---|---|---|
| `id` | `<DOMAIN>-<nn>` | The prefix must be an existing domain |
| `tier` | `T0`, `T1`, `T2` | T0 is read-only. Do not label a check T0 if it creates anything |
| `severity` | `critical`, `major`, `minor` | Weights 5, 3, 1. Critical FAIL means NO-GO |
| `mode` | `automated`, `hybrid`, `attestation` | Hybrid: uses a waiver or allowlist decision |
| `scope` | `site`, `cluster` | Cluster checks run once per configured cluster |
| `requires` | `vcenter`, `nsx`, `avi`, `supervisor`, `cluster`, `registry`, `prometheus`, `grafana`, `target_version`, ... | Absent capability means SKIP with a standard explanation |
| `expected`, `remediation`, `verify`, `reference` | text | `verify` is the manual step an engineer can repeat. `reference` is a document title and section, never a guessed URL |

## 2. The function

Put it in the module of its domain (or a new module in the same folder):

```python
from ..model import Outcome, judge
from ..registry import check
from ..runner import Context


@check("STO-10")
def snapshot_classes(ctx: Context) -> Outcome:
    classes = ctx.k8s.items("/apis/snapshot.storage.k8s.io/v1/volumesnapshotclasses")
    problems = [] if classes else ["no VolumeSnapshotClass"]
    notes = [c["metadata"]["name"] for c in classes]
    return judge(problems, f"{len(classes)} VolumeSnapshotClass(es)", "{n} snapshot class finding(s)", notes=notes)
```

What the function gets from `ctx`:

| Member | Gives |
|---|---|
| `ctx.vc`, `ctx.nsx`, `ctx.avi`, `ctx.sup`, `ctx.k8s`, `ctx.registry` | Adapters. Each has `get(path)`, `items(path)`, `text(path)`. Using one that is not configured skips the check |
| `ctx.probes` | `dns(host)`, `tls(host, port, ca)`, `http(url, ca)` |
| `ctx.t("name")` | A threshold from the SLO profile. Never write a limit into the code |
| `ctx.path("key", name=..., namespace=...)`, `ctx.components` | CRD paths and expected names from `data/components.yaml` |
| `ctx.cfg`, `ctx.cl` | The configuration; the current cluster's entry |
| `ctx.policy` | `allowed("list name")`, attestations, waivers |
| `ctx.matrix`, `ctx.discovery`, `ctx.now` | Compatibility matrix, discovered versions, evaluation time |

What it returns, from `vks_validator.model`:

| Helper | Use |
|---|---|
| `judge(problems, ok_text, bad_text, notes=, warnings=)` | The usual case: FAIL when `problems` is not empty (they become the first evidence lines), WARN when only `warnings`, else PASS |
| `passed(...)`, `warn(...)`, `failed(...)`, `info(...)` | Direct results |
| `raise SkipCheck("reason")` | Not applicable here; the reason is shown to the operator |

Rules:

1. Read only. A T0 check calls `get`, `items`, `text` and the probes, nothing else.
2. Do not catch adapter errors to turn them into PASS. Let them propagate: the runner reports ERROR
   with the error code and hint. Catch `NotFound` only when absence is a legitimate answer.
3. Evidence names objects (`namespace/name: what is wrong`). Never put a Secret value in evidence.
4. An API path or object name you could not confirm in vendor documentation goes into
   `data/components.yaml` (so a site can override it) and into `docs/VERIFY.md`.
5. No new third-party dependency without a security review of the image.

## 3. Fixture data and test

Add the API response to `tools/make_demo_fixture.py` (it generates
`src/vks_validator/data/fixtures/demo.yaml`) so the demo and self-test cover the check:

```bash
python tools/make_demo_fixture.py
```

Then test the failing variant by mutating the fixture, in `tests/test_engine.py`:

```python
def test_sto_10_fails_without_snapshot_class(baseline):
    assert status_of(baseline, "STO-10", "prod-01") == "PASS"
    result = demo_run(mutate=lambda f: f["clusters"]["prod-01"].__setitem__(
        "/apis/snapshot.storage.k8s.io/v1/volumesnapshotclasses", {"items": []}))
    assert status_of(result, "STO-10", "prod-01") == "FAIL"
```

## 4. Before you open the pull request

```bash
ruff check src tools tests && mypy && pytest -q -p no:logging
```

```bash
python tools/gen_catalogue_doc.py
```

```bash
vks-validator demo --out /tmp/demo && vks-validator explain STO-10
```

The suite already asserts that the demo has no ERROR result, that every implemented check has
remediation and a manual verification step, and that every implemented check is tier T0.

## Adding a T1 or T2 check later

These tiers are catalogued but not implemented. Before the first one is added, the framework needs
what the requirement specifies for them and this release deliberately leaves out: a dedicated
labelled namespace, guaranteed clean-up, an explicit `--allow-disruptive` style confirmation for T2,
and write permissions in a separate ClusterRole. Do not add a writing check without that.
