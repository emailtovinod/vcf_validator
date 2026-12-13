"""Trend mode: compare two results.json files and list regressions and improvements."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..errors import ConfigError

RANK = {"PASS": 0, "INFO": 0, "SKIP": 0, "WARN": 1, "ERROR": 2, "FAIL": 3}


def load_results(path: Path) -> dict[str, Any]:
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as exc:
        raise ConfigError(f"Cannot read {path}: {exc.strerror}.") from exc
    except ValueError as exc:
        raise ConfigError(f"{path} is not valid JSON.", "Give the results.json written by a run.") from exc
    if not isinstance(doc, dict) or "results" not in doc or "scorecard" not in doc:
        raise ConfigError(f"{path} is not a vks-validator results file.")
    return doc


def compare(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    before = {f"{r['id']}@{r['target']}": r for r in old["results"]}
    after = {f"{r['id']}@{r['target']}": r for r in new["results"]}
    regressions, improvements = [], []
    for key in sorted(set(before) & set(after)):
        a, b = before[key], after[key]
        if a["status"] == b["status"]:
            continue
        entry = {"check": b["id"], "target": b["target"], "severity": b["severity"], "from": a["status"],
                 "to": b["status"], "observed": b["observed"]}
        if RANK[b["status"]] > RANK[a["status"]]:
            regressions.append(entry)
        elif RANK[b["status"]] < RANK[a["status"]]:
            improvements.append(entry)
    old_domains = {d["domain"]: d["score"] for d in old["scorecard"]["domains"]}
    domains = [{"domain": d["domain"], "from": old_domains.get(d["domain"]), "to": d["score"]}
               for d in new["scorecard"]["domains"] if old_domains.get(d["domain"]) != d["score"]]
    return {
        "old": {"run": old["run"]["id"], "verdict": old["scorecard"]["verdict"], "score": old["scorecard"]["overall_score"]},
        "new": {"run": new["run"]["id"], "verdict": new["scorecard"]["verdict"], "score": new["scorecard"]["overall_score"]},
        "regressions": regressions, "improvements": improvements, "domain_changes": domains,
        "added": sorted(set(after) - set(before)), "removed": sorted(set(before) - set(after)),
    }


def render(diff: dict[str, Any]) -> str:
    old, new = diff["old"], diff["new"]
    lines = [f"Baseline  {old['run']}: {old['verdict']}, score {old['score']}",
             f"Current   {new['run']}: {new['verdict']}, score {new['score']}", ""]
    for title, key in (("Regressions", "regressions"), ("Improvements", "improvements")):
        lines.append(f"{title} ({len(diff[key])})")
        lines += [f"  {e['check']:<8} {e['target']:<16} {e['severity']:<8} {e['from']} -> {e['to']}: {e['observed']}" for e in diff[key]]
        lines.append("")
    if diff["domain_changes"]:
        lines.append("Domain score changes")
        lines += [f"  {d['domain']:<5} {d['from']} -> {d['to']}" for d in diff["domain_changes"]]
        lines.append("")
    for title, key in (("Checks only in the current run", "added"), ("Checks only in the baseline", "removed")):
        if diff[key]:
            lines.append(f"{title}: {', '.join(diff[key])}")
    return "\n".join(lines).rstrip() + "\n"
