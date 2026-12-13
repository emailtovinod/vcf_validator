"""Scoring and verdict, as specified in 'Scoring, SLO mapping and reports'.

Points: PASS 1, WARN 0.5, FAIL 0, ERROR 0. SKIP and INFO are left out of the denominator.
Domain score = 100 x sum(weight x points) / sum(weight). Overall = weighted average of domain
scores using the SLO profile's domain weights.

Two deliberate additions, both documented in docs/REPORT-GUIDE.md:
* a Critical or Major ERROR caps the verdict at GO WITH CONDITIONS (scoring.error_blocks_go);
* a tier the SLO profile mandates but that was not executed caps it the same way.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .errors import EXIT_CONDITIONS, EXIT_GO, EXIT_NO_GO
from .model import CheckResult, Severity, Status
from .registry import DOMAINS

POINTS = {Status.PASS.value: 1.0, Status.WARN.value: 0.5, Status.FAIL.value: 0.0, Status.ERROR.value: 0.0}
GO, CONDITIONS, NO_GO = "GO", "GO WITH CONDITIONS", "NO-GO"
EXIT_CODES = {GO: EXIT_GO, CONDITIONS: EXIT_CONDITIONS, NO_GO: EXIT_NO_GO}


@dataclass
class DomainScore:
    domain: str
    name: str
    score: float | None
    weight: float
    counts: dict[str, int]


@dataclass
class Scorecard:
    verdict: str
    overall: float | None
    domains: list[DomainScore]
    counts: dict[str, int]
    reasons: list[str] = field(default_factory=list)

    @property
    def exit_code(self) -> int:
        return EXIT_CODES[self.verdict]

    def to_dict(self) -> dict[str, Any]:
        return {
            "verdict": self.verdict, "overall_score": self.overall, "counts": self.counts,
            "reasons": self.reasons,
            "domains": [
                {"domain": d.domain, "name": d.name, "score": d.score, "weight": d.weight, "counts": d.counts}
                for d in self.domains
            ],
        }


def _count(results: list[CheckResult]) -> dict[str, int]:
    counts = {s.value: 0 for s in Status}
    for r in results:
        counts[r.status] += 1
    return counts


def score(
    results: list[CheckResult],
    profile: dict[str, Any],
    *,
    error_blocks_go: bool = True,
    coverage_gaps: list[str] | None = None,
) -> Scorecard:
    weights: dict[str, float] = profile.get("domain_weights", {})
    domains: list[DomainScore] = []
    total = 0.0
    total_weight = 0.0
    for prefix, name in DOMAINS.items():
        mine = [r for r in results if r.domain == prefix]
        if not mine:
            continue
        scored = [r for r in mine if r.status in POINTS]
        denominator = sum(Severity(r.severity).weight for r in scored)
        value = None
        weight = float(weights.get(prefix, 1.0))
        if denominator:
            value = round(100 * sum(Severity(r.severity).weight * POINTS[r.status] for r in scored) / denominator, 1)
            total += value * weight
            total_weight += weight
        domains.append(DomainScore(prefix, name, value, weight, _count(mine)))
    overall = round(total / total_weight, 1) if total_weight else None

    def has(status: Status, severities: tuple[Severity, ...]) -> list[CheckResult]:
        wanted = {s.value for s in severities}
        return [r for r in results if r.status == status.value and r.severity in wanted]

    reasons: list[str] = []
    critical_fail = has(Status.FAIL, (Severity.CRITICAL,))
    major_fail = has(Status.FAIL, (Severity.MAJOR,))
    blocking_errors = has(Status.ERROR, (Severity.CRITICAL, Severity.MAJOR)) if error_blocks_go else []

    if overall is None:
        verdict = NO_GO
        reasons.append("No check produced a score.")
    elif critical_fail or overall < 70:
        verdict = NO_GO
        if critical_fail:
            reasons.append(f"{len(critical_fail)} Critical check(s) failed: " + ", ".join(sorted({r.id for r in critical_fail})))
        if overall < 70:
            reasons.append(f"Overall score {overall} is below 70.")
        if major_fail:
            reasons.append(f"{len(major_fail)} Major check(s) failed: " + ", ".join(sorted({r.id for r in major_fail})))
        reasons.extend(coverage_gaps or [])
    else:
        verdict = GO
        if major_fail:
            verdict = CONDITIONS
            reasons.append(f"{len(major_fail)} Major check(s) failed: " + ", ".join(sorted({r.id for r in major_fail})))
        if overall < 90:
            verdict = CONDITIONS
            reasons.append(f"Overall score {overall} is below 90.")
        if blocking_errors:
            verdict = CONDITIONS
            reasons.append(
                f"{len(blocking_errors)} Critical or Major check(s) could not run (ERROR): "
                + ", ".join(sorted({r.id for r in blocking_errors}))
            )
        if coverage_gaps:
            verdict = CONDITIONS
            reasons.extend(coverage_gaps)
        if verdict == GO:
            reasons.append(f"Overall score {overall}; no Critical or Major failure.")
    return Scorecard(verdict, overall, domains, _count(results), reasons)
