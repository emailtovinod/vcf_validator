"""Check execution: selection, capability gating, bounded concurrency, timeouts and waivers."""

from __future__ import annotations

import concurrent.futures as cf
import re
import time
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any

from .adapters.base import KubeSource, Source
from .config import ClusterConfig, Config
from .discovery import CAPABILITY_HELP, Discovery, Sources
from .errors import SkipCheck, ValidatorError
from .logs import event
from .model import CheckMeta, CheckResult, Outcome, Scope, Status
from .policy import Policy
from .registry import NOT_IMPLEMENTED, CheckFn, catalogue, implementations

SITE = "site"


@dataclass
class Context:
    """Everything a check may use. Accessors raise SkipCheck when a system is not configured."""

    cfg: Config
    thresholds: dict[str, Any]
    components: dict[str, Any]
    matrix: dict[str, Any]
    policy: Policy
    sources: Sources
    discovery: Discovery
    target: str = SITE
    cluster: ClusterConfig | None = None

    @property
    def now(self) -> datetime:
        return self.sources.now

    def t(self, name: str) -> Any:
        """Threshold from the SLO profile (with config overrides)."""
        return self.thresholds[name]

    def _need(self, value: Any, capability: str) -> Any:
        if value is None:
            raise SkipCheck(CAPABILITY_HELP[capability])
        return value

    @property
    def vc(self) -> Source:
        return self._need(self.sources.vcenter, "vcenter")  # type: ignore[no-any-return]

    @property
    def nsx(self) -> Source:
        return self._need(self.sources.nsx, "nsx")  # type: ignore[no-any-return]

    @property
    def avi(self) -> Source:
        return self._need(self.sources.avi, "avi")  # type: ignore[no-any-return]

    @property
    def sup(self) -> KubeSource:
        return self._need(self.sources.supervisor, "supervisor")  # type: ignore[no-any-return]

    @property
    def k8s(self) -> KubeSource:
        """API of the VKS cluster this check instance targets."""
        if self.cluster is None:
            raise SkipCheck(CAPABILITY_HELP["cluster"])
        return self.sources.clusters[self.cluster.name]

    @property
    def cl(self) -> ClusterConfig:
        if self.cluster is None:
            raise SkipCheck(CAPABILITY_HELP["cluster"])
        return self.cluster

    @property
    def registry(self) -> Any:
        return self._need(self.sources.registry, "registry")

    @property
    def probes(self) -> Any:
        return self.sources.probes

    def has(self, capability: str) -> bool:
        return capability in self.discovery.capabilities

    def path(self, key: str, /, **fmt: str) -> str:
        """API path of a custom resource from data/components.yaml (overridable in the config)."""
        return str(self.components["api_paths"][key]).format(**fmt)


@dataclass
class Task:
    meta: CheckMeta
    target: str
    ctx: Context
    fn: CheckFn | None
    started: float | None = None
    future: cf.Future[Outcome] | None = field(default=None, repr=False)


def select(cfg: Config, only: list[str] | None = None) -> list[CheckMeta]:
    """Catalogue entries for the configured tiers, filtered by include/exclude patterns (ID or prefix)."""
    def matches(check_id: str, patterns: list[str]) -> bool:
        return any(check_id == p or check_id.startswith(p.rstrip("-") + "-") for p in patterns)

    include = only or cfg.run.include
    chosen = []
    for meta in catalogue().values():
        if meta.tier.value not in cfg.run.tiers:
            continue
        if include and not matches(meta.id, include):
            continue
        if matches(meta.id, cfg.run.exclude):
            continue
        chosen.append(meta)
    return chosen


def _result(meta: CheckMeta, target: str, status: Status, observed: str, evidence: list[str] | None = None,
            expected: str | None = None, duration_ms: int = 0, error_code: str = "") -> CheckResult:
    return CheckResult(
        id=meta.id, domain=meta.domain, title=meta.title, tier=meta.tier.value, severity=meta.severity.value,
        mode=meta.mode.value, scope=meta.scope.value, target=target, status=status.value, observed=observed,
        expected=expected or meta.expected, evidence=evidence or [], remediation=meta.remediation,
        reference=meta.reference, verify=meta.verify, duration_ms=duration_ms, error_code=error_code,
    )


def _gate(task: Task) -> CheckResult | None:
    """Decide without running: not implemented, capability absent, or endpoint unusable."""
    meta, ctx = task.meta, task.ctx
    if task.fn is None:
        return _result(meta, task.target, Status.SKIP, meta.skip_reason or NOT_IMPLEMENTED)
    for capability in meta.requires:
        if not ctx.has(capability):
            return _result(meta, task.target, Status.SKIP, CAPABILITY_HELP.get(capability, f"Requires {capability}."))
    broken = dict(ctx.sources.broken)
    needs = list(meta.requires) + ([f"cluster:{task.target}"] if meta.scope is Scope.CLUSTER else [])
    for capability in needs:
        if capability in broken:
            return _result(meta, task.target, Status.ERROR,
                           f"Could not run: {broken[capability]}", error_code="VKS-E200")
    return None


def _execute(task: Task) -> Outcome:
    task.started = time.monotonic()
    assert task.fn is not None
    return task.fn(task.ctx)


def _finish(task: Task, policy: Policy) -> CheckResult:
    """Turn a finished future into a result record; a crash in a check becomes ERROR, never a crash of the run."""
    meta = task.meta
    assert task.future is not None
    ms = int((time.monotonic() - (task.started or time.monotonic())) * 1000)
    try:
        outcome = task.future.result(timeout=0)
        result = _result(meta, task.target, outcome.status, outcome.observed, outcome.evidence, outcome.expected, ms)
    except SkipCheck as skip:
        result = _result(meta, task.target, Status.SKIP, skip.reason, duration_ms=ms)
    except ValidatorError as exc:
        result = _result(meta, task.target, Status.ERROR, f"Could not run: {exc.message}",
                         [f"Hint: {exc.hint}"] if exc.hint else [], duration_ms=ms, error_code=exc.code)
    except Exception as exc:
        result = _result(meta, task.target, Status.ERROR,
                         f"Could not run: unexpected {type(exc).__name__}: {exc}",
                         ["Hint: this is a defect in the check; report it with events.jsonl."],
                         duration_ms=ms, error_code="VKS-E900")
        event("check.crashed", f"{type(exc).__name__}: {exc}", 40, check_id=meta.id, target=task.target, exc_info=exc)
    return _apply_waiver(result, policy)


def _apply_waiver(result: CheckResult, policy: Policy) -> CheckResult:
    if result.status != Status.FAIL.value:
        return result
    waiver = policy.waiver_for(result.id, result.target)
    if waiver is not None:
        text = f"Waived by {waiver.owner} until {waiver.expires}: {waiver.reason}"
        return replace(result, status=Status.WARN.value, waiver=text, evidence=[*result.evidence, text])
    expired = [f"Waiver by {w.owner} expired {w.expires} and no longer applies." for w in policy.expired_waivers(result.id)]
    return replace(result, evidence=[*result.evidence, *expired]) if expired else result


def build_tasks(metas: list[CheckMeta], base: Context) -> list[Task]:
    impl = implementations()
    tasks = []
    for meta in metas:
        if meta.scope is Scope.CLUSTER and base.cfg.clusters:
            for cluster in base.cfg.clusters:
                tasks.append(Task(meta, cluster.name, replace(base, target=cluster.name, cluster=cluster), impl.get(meta.id)))
        else:
            tasks.append(Task(meta, SITE, base, impl.get(meta.id)))
    return tasks


def _log_result(result: CheckResult) -> None:
    level = {"FAIL": 30, "ERROR": 40, "WARN": 30}.get(result.status, 20 if result.status == "PASS" else 10)
    event("check.finished", f"{result.status:<5} {result.observed}", level, check_id=result.id, target=result.target,
          status=result.status, severity=result.severity, duration_ms=result.duration_ms, error_code=result.error_code)


def run_checks(metas: list[CheckMeta], base: Context) -> list[CheckResult]:
    """Run the selected checks and return results in catalogue order, then by target."""
    cfg = base.cfg.run
    tasks = build_tasks(metas, base)
    results: dict[tuple[str, str], CheckResult] = {}
    runnable: list[Task] = []
    for task in tasks:
        gated = _gate(task)
        if gated is not None:
            results[(task.meta.id, task.target)] = gated
            _log_result(gated)
        else:
            runnable.append(task)

    deadline = time.monotonic() + cfg.time_budget_s
    pool = cf.ThreadPoolExecutor(max_workers=cfg.concurrency, thread_name_prefix="check")
    try:
        for task in runnable:
            task.future = pool.submit(_execute, task)
        pending = list(runnable)
        while pending:
            cf.wait([t.future for t in pending if t.future], timeout=0.1, return_when=cf.FIRST_COMPLETED)
            now = time.monotonic()
            still: list[Task] = []
            for task in pending:
                assert task.future is not None
                key = (task.meta.id, task.target)
                if task.future.done():
                    results[key] = _finish(task, base.policy)
                elif now > deadline:
                    task.future.cancel()
                    results[key] = _result(task.meta, task.target, Status.ERROR,
                                           f"Could not run: the run time budget of {cfg.time_budget_s:g} s was used up.",
                                           ["Hint: raise run.time_budget_s or narrow the run with --only."],
                                           error_code="VKS-E300")
                elif task.started is not None and now - task.started > cfg.check_timeout_s:
                    results[key] = _result(task.meta, task.target, Status.ERROR,
                                           f"Could not run: no result within {cfg.check_timeout_s:g} s.",
                                           ["Hint: raise run.check_timeout_s or check the endpoint's response time."],
                                           duration_ms=int(cfg.check_timeout_s * 1000), error_code="VKS-E300")
                else:
                    still.append(task)
                    continue
                _log_result(results[key])
            pending = still
    finally:
        pool.shutdown(wait=False, cancel_futures=True)

    order = {cid: i for i, cid in enumerate(catalogue())}
    return sorted(results.values(), key=lambda r: (order[r.id], r.target))


def coverage_gaps(profile: dict[str, Any], cfg: Config, results: list[CheckResult]) -> list[str]:
    """Tiers the SLO profile mandates that produced no executed check in this run."""
    gaps = []
    for tier in profile.get("mandatory_tiers", []):
        executed = [r for r in results if r.tier == tier and r.status not in (Status.SKIP.value,)]
        if not executed:
            why = "was not selected" if tier not in cfg.run.tiers else "has no implemented check in this release"
            gaps.append(f"Profile '{profile['name']}' mandates tier {tier}, which {why}; cover it by hand before go-live.")
    return gaps


_VERSION = re.compile(r"v?(\d+)\.(\d+)(?:\.(\d+))?")


def parse_version(text: str) -> tuple[int, int, int] | None:
    match = _VERSION.search(text or "")
    return (int(match.group(1)), int(match.group(2)), int(match.group(3) or 0)) if match else None
