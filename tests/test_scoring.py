"""Scoring and verdict rules from the requirement ('Scoring, SLO mapping and reports')."""

from __future__ import annotations

from vks_validator.model import CheckResult
from vks_validator.scoring import CONDITIONS, GO, NO_GO, score

PROFILE = {"name": "test", "domain_weights": {"INF": 3, "SEC": 1}}


def res(check_id: str, status: str, severity: str = "major") -> CheckResult:
    return CheckResult(
        id=check_id, domain=check_id.split("-")[0], title="t", tier="T0", severity=severity, mode="automated",
        scope="site", target="site", status=status, observed="", expected="", evidence=[], remediation="",
        reference="", verify="", duration_ms=0,
    )


def test_all_pass_is_go_exit_0() -> None:
    card = score([res("INF-01", "PASS", "critical"), res("SEC-01", "PASS")], PROFILE)
    assert (card.verdict, card.overall, card.exit_code) == (GO, 100.0, 0)


def test_domain_score_uses_weights_and_points() -> None:
    # critical PASS (5x1) + major WARN (3x0.5) + minor FAIL (1x0) over 9 = 72.2
    card = score([res("INF-01", "PASS", "critical"), res("INF-02", "WARN", "major"), res("INF-03", "FAIL", "minor")], PROFILE)
    assert card.domains[0].score == 72.2


def test_overall_is_weighted_average_of_domains() -> None:
    card = score([res("INF-01", "PASS"), res("SEC-01", "FAIL", "minor")], PROFILE)
    assert card.overall == 75.0  # (100x3 + 0x1) / 4


def test_skip_and_info_leave_the_denominator() -> None:
    card = score([res("INF-01", "PASS"), res("INF-02", "SKIP", "critical"), res("INF-03", "INFO")], PROFILE)
    assert card.overall == 100.0
    assert card.counts["SKIP"] == 1


def test_domain_with_only_skips_has_no_score_and_no_weight() -> None:
    card = score([res("INF-01", "PASS"), res("SEC-01", "SKIP")], PROFILE)
    assert card.overall == 100.0
    assert [d.score for d in card.domains] == [100.0, None]


def test_critical_fail_is_no_go_exit_20_even_with_high_score() -> None:
    results = [res(f"INF-{i:02d}", "PASS", "critical") for i in range(1, 12)] + [res("INF-12", "FAIL", "critical")]
    card = score(results, PROFILE)
    assert card.overall is not None and card.overall > 90
    assert (card.verdict, card.exit_code) == (NO_GO, 20)
    assert "INF-12" in card.reasons[0]


def test_score_below_70_is_no_go() -> None:
    card = score([res("INF-01", "PASS", "minor"), res("INF-02", "FAIL", "minor"), res("INF-03", "FAIL", "minor")], PROFILE)
    assert card.verdict == NO_GO


def test_major_fail_is_go_with_conditions_exit_10() -> None:
    results = [res(f"INF-{i:02d}", "PASS", "critical") for i in range(1, 12)] + [res("INF-12", "FAIL", "major")]
    card = score(results, PROFILE)
    assert (card.verdict, card.exit_code) == (CONDITIONS, 10)


def test_score_between_70_and_89_is_go_with_conditions() -> None:
    results = [res(f"INF-{i:02d}", "PASS", "minor") for i in range(1, 9)] + [res("INF-10", "FAIL", "minor"), res("INF-11", "FAIL", "minor")]
    card = score(results, PROFILE)
    assert card.overall == 80.0
    assert card.verdict == CONDITIONS


def test_minor_fail_with_high_score_is_still_go() -> None:
    results = [res(f"INF-{i:02d}", "PASS", "critical") for i in range(1, 12)] + [res("INF-12", "FAIL", "minor")]
    assert score(results, PROFILE).verdict == GO


def test_blocking_error_caps_verdict_unless_disabled() -> None:
    results = [res(f"INF-{i:02d}", "PASS", "critical") for i in range(1, 30)] + [res("INF-30", "ERROR", "major")]
    assert score(results, PROFILE).verdict == CONDITIONS
    assert score(results, PROFILE, error_blocks_go=False).verdict == GO


def test_coverage_gap_caps_verdict() -> None:
    card = score([res("INF-01", "PASS")], PROFILE, coverage_gaps=["Profile mandates T1"])
    assert card.verdict == CONDITIONS
    assert "Profile mandates T1" in card.reasons


def test_nothing_scored_is_no_go() -> None:
    assert score([res("INF-01", "SKIP")], PROFILE).verdict == NO_GO
