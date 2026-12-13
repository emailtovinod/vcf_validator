"""One validation run from configuration to scored results."""

from __future__ import annotations

import getpass
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from . import __version__
from .config import Config, data_text, load_components, load_profile, load_yaml
from .discovery import Discovery, discover, fixture_sources, live_sources
from .errors import ConfigError
from .logs import event
from .model import CheckResult
from .policy import load_policy
from .runner import Context, coverage_gaps, run_checks, select
from .scoring import Scorecard, score

SCHEMA_VERSION = 1


@dataclass
class RunResult:
    meta: dict[str, Any]
    discovery: Discovery
    results: list[CheckResult]
    scorecard: Scorecard
    gaps: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION, **self.meta, "discovery": self.discovery.to_dict(),
            "scorecard": self.scorecard.to_dict(), "coverage_gaps": self.gaps,
            "results": [r.to_dict() for r in self.results],
        }


def load_matrix(path: Path | None = None) -> dict[str, Any]:
    """The compatibility matrix: the site's curated file when configured, else the bundled sample."""
    matrix = load_yaml(path, "compatibility matrix") if path else yaml.safe_load(data_text("compat/matrix.yaml"))
    if not isinstance(matrix, dict) or "as_of" not in matrix or not isinstance(matrix.get("releases"), list):
        raise ConfigError(f"Compatibility matrix {path or '(bundled)'} needs 'as_of' and a 'releases' list.",
                          "Copy the format of the bundled matrix; see docs/CONFIG-REFERENCE.md.")
    return matrix


def new_run_id() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:6]


def execute(cfg: Config, run_id: str, fixture: dict[str, Any] | None = None, only: list[str] | None = None) -> RunResult:
    started_clock = time.monotonic()
    profile = load_profile(cfg.profile, cfg.thresholds)
    components = load_components(cfg.components)
    matrix = load_matrix(cfg.lifecycle.compatibility_matrix_file)
    sources = fixture_sources(cfg, fixture) if fixture is not None else live_sources(cfg)
    started = datetime.now(UTC)
    try:
        policy = load_policy(cfg.policy, sources.now.date())
        event("run.started", f"Run {run_id}: site {cfg.site.name}, profile {cfg.profile}, tiers {','.join(cfg.run.tiers)}",
              site=cfg.site.name, profile=cfg.profile, tiers=cfg.run.tiers, mode="fixture" if fixture is not None else "live")
        found = discover(cfg, sources)
        event("discovery.finished", "Discovered: " + ", ".join(f"{k} {v}" for k, v in sorted(found.versions.items())),
              capabilities=sorted(found.capabilities), topology=found.topology)
        for note in found.notes:
            event("discovery.note", note, 30)
        metas = select(cfg, only)
        context = Context(cfg=cfg, thresholds=profile["thresholds"], components=components, matrix=matrix,
                          policy=policy, sources=sources, discovery=found)
        results = run_checks(metas, context)
    finally:
        sources.close()
    gaps = coverage_gaps(profile, cfg, results) if not only else []
    card = score(results, profile, error_blocks_go=cfg.scoring.error_blocks_go, coverage_gaps=gaps)
    finished = datetime.now(UTC)
    try:
        operator = cfg.site.operator or getpass.getuser()
    except (KeyError, OSError):
        operator = "unknown"
    meta = {
        "tool": {"name": "vks-validator", "version": __version__, "matrix_as_of": str(matrix.get("as_of")),
                 "matrix_authoritative": bool(matrix.get("authoritative"))},
        "run": {
            "id": run_id, "mode": "fixture" if fixture is not None else "live",
            "started": started.isoformat(timespec="seconds"), "finished": finished.isoformat(timespec="seconds"),
            "duration_s": round(time.monotonic() - started_clock, 1), "evaluated_at": sources.now.isoformat(timespec="seconds"),
            "operator": operator, "site": cfg.site.name, "environment": cfg.site.environment, "profile": cfg.profile,
            "availability_target": profile.get("availability_target", ""), "tiers": list(cfg.run.tiers),
            "clusters": [c.name for c in cfg.clusters], "only": only or [],
        },
    }
    event("run.finished", f"Verdict {card.verdict}, overall score {card.overall}", verdict=card.verdict,
          score=card.overall, counts=card.counts, exit_code=card.exit_code)
    return RunResult(meta, found, results, card, gaps)
