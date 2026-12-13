"""End-to-end runs on the recorded fixture: catalogue, gating, policy, mutated failing variants."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import pytest

from conftest import demo_run, status_of
from vks_validator import registry
from vks_validator.config import PolicyConfig, load_profile
from vks_validator.engine import RunResult
from vks_validator.errors import ConfigError
from vks_validator.model import passed
from vks_validator.policy import load_policy
from vks_validator.registry import catalogue, implementations


def test_catalogue_has_all_171_checks_in_20_domains() -> None:
    cat = catalogue()
    assert len(cat) == 171
    assert {m.domain for m in cat.values()} == set(registry.DOMAINS)
    for meta in cat.values():
        assert meta.title and meta.expected, meta.id
        assert meta.reference, f"{meta.id} lacks a reference"
        if meta.id in implementations():
            assert meta.remediation and meta.verify, f"{meta.id} lacks remediation or a manual verification step"
        assert "http://" not in meta.reference and "https://" not in meta.reference, f"{meta.id}: no guessed URLs"


def test_every_implementation_is_catalogued_and_read_only_tier() -> None:
    impl = implementations()
    assert len(impl) >= 100
    for check_id in impl:
        assert catalogue()[check_id].tier.value == "T0", f"{check_id} is implemented but is not a read-only T0 check"


def test_all_four_profiles_load_with_the_same_threshold_names() -> None:
    names = [set(load_profile(p)["thresholds"]) for p in ("bronze", "silver", "gold", "platinum")]
    assert all(n == names[0] for n in names)
    with pytest.raises(ConfigError):
        load_profile("silver", {"no_such_threshold": 1})


def test_demo_has_no_error_and_expected_verdict(baseline: RunResult) -> None:
    assert [r.id for r in baseline.results if r.status == "ERROR"] == []
    assert baseline.scorecard.verdict == "NO-GO"
    assert baseline.scorecard.exit_code == 20
    assert {"AVI-06", "INF-07"} <= {r.id for r in baseline.results if r.status == "FAIL" and r.severity == "critical"}


def test_every_result_can_be_verified_by_hand(baseline: RunResult) -> None:
    for r in baseline.results:
        assert r.observed and r.expected, f"{r.id}@{r.target}"
        if r.status != "SKIP":
            assert r.verify, f"{r.id}@{r.target} has no manual verification step"
        if r.status in ("FAIL", "WARN"):
            assert r.remediation and r.evidence, f"{r.id}@{r.target} gives the operator nothing to act on"


def test_cluster_checks_run_once_per_cluster(baseline: RunResult) -> None:
    assert {r.target for r in baseline.results if r.id == "CP-01"} == {"prod-01", "prod-02"}
    assert {r.target for r in baseline.results if r.id == "INF-01"} == {"site"}


def test_unimplemented_checks_skip_and_do_not_score(baseline: RunResult) -> None:
    assert status_of(baseline, "PERF-06", "prod-01") == "SKIP"
    assert "PERF" not in {d.domain for d in baseline.scorecard.domains if d.score is not None}


def test_profile_mandated_tier_not_run_is_a_coverage_gap(baseline: RunResult) -> None:
    assert any("T1" in gap for gap in baseline.gaps)
    assert not demo_run(configure=lambda c: c.__setitem__("profile", "bronze")).gaps


def test_nsx_and_avi_absent_skip_without_score_impact() -> None:
    def drop(raw: dict[str, Any]) -> None:
        raw.pop("nsx")
        raw.pop("avi")

    result = demo_run(mutate=lambda f: (f.pop("nsx"), f.pop("avi")), configure=drop)
    for r in result.results:
        if r.domain in ("NSX", "AVI"):
            assert r.status == "SKIP", f"{r.id} should skip when the product is not configured"
            assert "configured" in r.observed
    scored = {d.domain for d in result.scorecard.domains if d.score is not None}
    assert not scored & {"NSX", "AVI"}
    assert result.scorecard.counts["ERROR"] == 0


@pytest.mark.parametrize(
    ("check_id", "target", "mutate"),
    [
        ("INF-01", "site", lambda f: f["vcenter"].__setitem__("/api/appliance/health/system", "red")),
        ("NSX-01", "site", lambda f: f["nsx"]["/api/v1/cluster/status"]["mgmt_cluster_status"].__setitem__("status", "DEGRADED")),
        ("AVI-01", "site", lambda f: f["avi"]["/api/cluster/runtime"]["cluster_state"].__setitem__("state", "CLUSTER_DOWN")),
        ("CP-08", "prod-01", lambda f: f["clusters"]["prod-01"].__setitem__("anonymous:/api/v1/namespaces", 200)),
        ("CP-03", "prod-01", lambda f: f["clusters"]["prod-01"].__setitem__("/readyz/etcd", "etcd failed")),
    ],
)
def test_mutated_fixture_turns_one_check_from_pass_to_fail(baseline: RunResult, check_id: str, target: str, mutate: Any) -> None:
    assert status_of(baseline, check_id, target) == "PASS"
    result = demo_run(mutate=mutate)
    assert status_of(result, check_id, target) == "FAIL"
    before = {(r.id, r.target): r.status for r in baseline.results}
    changed = {(r.id, r.target) for r in result.results if before[(r.id, r.target)] != r.status}
    assert changed == {(check_id, target)}, "a single fault must not spill into other checks"


def test_unreadable_data_is_error_with_code_not_pass_and_not_crash() -> None:
    result = demo_run(mutate=lambda f: f["vcenter"].pop("/api/appliance/health/system"))
    found = next(r for r in result.results if r.id == "INF-01")
    assert found.status == "ERROR"
    assert found.error_code == "VKS-E221"
    assert result.scorecard.counts["ERROR"] == 1


def test_check_that_raises_unexpectedly_becomes_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(ctx: Any) -> Any:
        raise RuntimeError("boom")

    monkeypatch.setitem(implementations(), "INF-01", boom)
    result = demo_run(only=["INF"])
    found = next(r for r in result.results if r.id == "INF-01")
    assert (found.status, found.error_code) == ("ERROR", "VKS-E900")
    assert "boom" in found.observed
    assert len(result.results) > 5, "the other checks still ran"


def test_active_waiver_downgrades_fail_to_warn_and_expired_waiver_does_not(baseline: RunResult) -> None:
    waived = next(r for r in baseline.results if r.id == "NSX-09")
    assert waived.status == "WARN"
    assert "netsec@demo.example" in waived.waiver
    assert status_of(baseline, "SEC-07", "prod-02") == "FAIL"


def test_attestation_missing_or_expired_fails(baseline: RunResult) -> None:
    assert status_of(baseline, "OPS-01") == "PASS"
    assert status_of(baseline, "OPS-04") == "FAIL"
    assert status_of(baseline, "PHY-02") == "FAIL"


def test_policy_files_are_validated(tmp_path: Path) -> None:
    bad = tmp_path / "waivers.yaml"
    bad.write_text("waivers:\n  - check: NSX-09\n    owner: a\n    reason: b\n    expires: not-a-date\n")
    with pytest.raises(ConfigError, match="not a date"):
        load_policy(PolicyConfig(waivers_file=bad), date(2026, 12, 1))
    bad.write_text("waivers:\n  - check: NSX-09\n    reason: no owner\n    expires: 2027-01-01\n")
    with pytest.raises(ConfigError, match="owner"):
        load_policy(PolicyConfig(waivers_file=bad), date(2026, 12, 1))


def test_only_and_exclude_filters() -> None:
    result = demo_run(only=["NSX", "CP-02"])
    assert {r.id.split("-")[0] for r in result.results} == {"NSX", "CP"}
    assert {r.id for r in result.results if r.domain == "CP"} == {"CP-02"}
    assert result.gaps == []
    result = demo_run(configure=lambda c: c["run"].__setitem__("exclude", ["NSX"]))
    assert not [r for r in result.results if r.domain == "NSX"]


def test_a_new_check_is_one_file_and_no_central_list(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Acceptance criterion 8: FUN-01 is catalogued but not implemented; dropping one module in implements it."""
    from vks_validator import checks

    assert "FUN-01" not in implementations()
    (tmp_path / "fun_extra.py").write_text(
        "from vks_validator.model import passed\n"
        "from vks_validator.registry import check\n\n"
        "@check('FUN-01')\n"
        "def fun_01(ctx):\n"
        "    return passed('added by a test')\n"
    )
    monkeypatch.setattr(checks, "__path__", [*checks.__path__, str(tmp_path)])
    try:
        assert "FUN-01" in implementations()
        result = demo_run(configure=lambda c: c["run"].__setitem__("tiers", ["T0", "T1"]), only=["FUN-01"])
        assert {r.status for r in result.results} == {"PASS"}
    finally:
        registry._IMPLEMENTATIONS.pop("FUN-01", None)
    assert passed("x").status == "PASS"


def test_check_decorator_rejects_unknown_ids() -> None:
    with pytest.raises(ConfigError):
        registry.check("NOPE-99")(lambda ctx: passed("x"))


def test_site_can_supply_its_own_compatibility_matrix(tmp_path: Path, baseline: RunResult) -> None:
    assert status_of(baseline, "OPS-05") == "FAIL", "the bundled sample matrix must never pass"
    matrix = tmp_path / "matrix.yaml"
    matrix.write_text(
        'as_of: "2026-12-01"\nauthoritative: true\n'
        'releases:\n  - {name: site, vcenter: ["9.0"], esxi: ["9.0"], nsx: ["9.0"], avi: ["31.1"], kubernetes: ["1.33", "1.34"]}\n'
        'kubernetes_addons: {}\n'
    )
    result = demo_run(configure=lambda c: c["lifecycle"].__setitem__("compatibility_matrix_file", str(matrix)))
    assert status_of(result, "OPS-05") == "PASS"
    assert result.meta["tool"]["matrix_authoritative"] is True
    matrix.write_text("releases: nope\n")
    with pytest.raises(ConfigError, match="as_of"):
        demo_run(configure=lambda c: c["lifecycle"].__setitem__("compatibility_matrix_file", str(matrix)))
