"""Core data model: check metadata, outcomes and result records."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import Any

JSON = dict[str, Any]


class Status(StrEnum):
    PASS = "PASS"  # noqa: S105
    WARN = "WARN"
    FAIL = "FAIL"
    SKIP = "SKIP"
    ERROR = "ERROR"
    INFO = "INFO"


class Severity(StrEnum):
    CRITICAL = "critical"
    MAJOR = "major"
    MINOR = "minor"

    @property
    def weight(self) -> int:
        return {"critical": 5, "major": 3, "minor": 1}[self.value]

    @property
    def rank(self) -> int:
        return {"critical": 0, "major": 1, "minor": 2}[self.value]


class Tier(StrEnum):
    T0 = "T0"
    T1 = "T1"
    T2 = "T2"


class Mode(StrEnum):
    AUTOMATED = "automated"
    HYBRID = "hybrid"
    ATTESTATION = "attestation"


class Scope(StrEnum):
    SITE = "site"
    CLUSTER = "cluster"


@dataclass(frozen=True)
class CheckMeta:
    """Static description of one catalogue entry (from data/catalogue.yaml)."""

    id: str
    domain: str
    title: str
    tier: Tier
    severity: Severity
    mode: Mode
    scope: Scope
    expected: str
    requires: tuple[str, ...] = ()
    remediation: str = ""
    reference: str = ""
    verify: str = ""
    skip_reason: str = ""


@dataclass
class Outcome:
    """What a check function returns."""

    status: Status
    observed: str
    evidence: list[str] = field(default_factory=list)
    expected: str | None = None


def passed(observed: str, evidence: list[str] | None = None, expected: str | None = None) -> Outcome:
    return Outcome(Status.PASS, observed, evidence or [], expected)


def warn(observed: str, evidence: list[str] | None = None, expected: str | None = None) -> Outcome:
    return Outcome(Status.WARN, observed, evidence or [], expected)


def failed(observed: str, evidence: list[str] | None = None, expected: str | None = None) -> Outcome:
    return Outcome(Status.FAIL, observed, evidence or [], expected)


def info(observed: str, evidence: list[str] | None = None) -> Outcome:
    return Outcome(Status.INFO, observed, evidence or [])


def judge(
    problems: list[str],
    ok: str,
    bad: str | None = None,
    *,
    warnings: list[str] | None = None,
    notes: list[str] | None = None,
    expected: str | None = None,
) -> Outcome:
    """FAIL when there are problems, WARN when only warnings, otherwise PASS.

    ``bad`` may contain ``{n}``, replaced by the number of problems.
    """
    notes = notes or []
    warnings = warnings or []
    if problems:
        text = (bad or "{n} problem(s) found").format(n=len(problems))
        return failed(text, problems + warnings + notes, expected)
    if warnings:
        return warn(f"{ok}; {len(warnings)} warning(s)", warnings + notes, expected)
    return passed(ok, notes, expected)


@dataclass
class CheckResult:
    """One record per check and target, as specified in the requirement ('Result record')."""

    id: str
    domain: str
    title: str
    tier: str
    severity: str
    mode: str
    scope: str
    target: str
    status: str
    observed: str
    expected: str
    evidence: list[str]
    remediation: str
    reference: str
    verify: str
    duration_ms: int
    error_code: str = ""
    waiver: str = ""

    def to_dict(self) -> JSON:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: JSON) -> CheckResult:
        names = cls.__dataclass_fields__.keys()
        return cls(**{k: data.get(k, "" if k != "evidence" else []) for k in names})

    @property
    def key(self) -> str:
        return f"{self.id}@{self.target}"


def dig(obj: Any, path: str, default: Any = None) -> Any:
    """Safe nested lookup: ``dig(pod, "status.phase")``. List indexes are allowed as numbers."""
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict):
            cur = cur.get(part)
        elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return default
        if cur is None:
            return default
    return cur
