"""Writes every report file from one results document. Output is deterministic and redacted."""

from __future__ import annotations

import csv
import hashlib
import io
import json
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from jinja2 import Environment, PackageLoader, select_autoescape

from ..errors import ConfigError
from ..logs import REDACTOR
from ..model import Severity

FILES = ("results.json", "report.html", "junit.xml", "results.csv", "summary.md")
MANIFEST = "manifest.sha256"
STATUS_ORDER = {"FAIL": 0, "ERROR": 1, "WARN": 2, "PASS": 3, "INFO": 4, "SKIP": 5}


def _problem_sort(result: dict[str, Any]) -> tuple[int, int, str, str]:
    return (STATUS_ORDER[result["status"]], Severity(result["severity"]).rank, result["id"], result["target"])


def render_html(doc: dict[str, Any]) -> str:
    env = Environment(loader=PackageLoader("vks_validator.report", "templates"), autoescape=select_autoescape(["html", "j2"]),
                      trim_blocks=True, lstrip_blocks=True)
    results = doc["results"]
    attention = sorted((r for r in results if r["status"] in ("FAIL", "ERROR", "WARN")), key=_problem_sort)
    skipped = [r for r in results if r["status"] == "SKIP"]
    by_domain: dict[str, list[dict[str, Any]]] = {}
    for r in results:
        by_domain.setdefault(r["domain"], []).append(r)
    return env.get_template("report.html.j2").render(doc=doc, card=doc["scorecard"], run=doc["run"], attention=attention,
                                                     skipped=skipped, by_domain=by_domain,
                                                     verdict_class=doc["scorecard"]["verdict"].lower().replace(" ", "-"))


def render_markdown(doc: dict[str, Any]) -> str:
    card, run = doc["scorecard"], doc["run"]
    counts = card["counts"]
    lines = [
        f"# VKS validation summary: {run['site']}", "",
        f"**Verdict: {card['verdict']}**  |  Overall score: {card['overall_score']}  |  SLO profile: {run['profile']} "
        f"({run['availability_target']})", "",
        f"Run {run['id']} on {run['started']} by {run['operator']}; tiers {', '.join(run['tiers'])}; "
        f"clusters: {', '.join(run['clusters']) or 'none'}.", "",
        "## Why", "", *[f"- {reason}" for reason in card["reasons"]], "",
        "## Counts", "",
        "| PASS | WARN | FAIL | ERROR | SKIP | INFO |", "|---|---|---|---|---|---|",
        f"| {counts['PASS']} | {counts['WARN']} | {counts['FAIL']} | {counts['ERROR']} | {counts['SKIP']} | {counts['INFO']} |", "",
        "## Domain scores", "", "| Domain | Score | Fail | Warn | Error |", "|---|---|---|---|---|",
    ]
    for d in card["domains"]:
        value = "n/a" if d["score"] is None else d["score"]
        lines.append(f"| {d['domain']} {d['name']} | {value} | {d['counts']['FAIL']} | {d['counts']['WARN']} | {d['counts']['ERROR']} |")
    failures = sorted((r for r in doc["results"] if r["status"] in ("FAIL", "ERROR")), key=_problem_sort)
    lines += ["", "## Failed and errored checks", ""]
    if not failures:
        lines.append("None.")
    for r in failures[:25]:
        lines.append(f"- **{r['id']}** ({r['severity']}, {r['target']}) {r['status']}: {r['observed']}")
    if len(failures) > 25:
        lines.append(f"- ... and {len(failures) - 25} more; see report.html.")
    lines += ["", "Details, evidence, remediation and manual verification steps are in report.html.", ""]
    return "\n".join(lines)


def render_csv(doc: dict[str, Any]) -> str:
    columns = ["id", "domain", "title", "target", "tier", "severity", "mode", "status", "observed", "expected",
               "evidence", "remediation", "reference", "verify", "waiver", "error_code", "duration_ms"]
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(columns)
    for r in doc["results"]:
        row = [" | ".join(r[c]) if c == "evidence" else r[c] for c in columns]
        # Guard against spreadsheet formula injection from values read off the platform.
        writer.writerow([f"'{v}" if isinstance(v, str) and v[:1] in "=+-@" else v for v in row])
    return buffer.getvalue()


def render_junit(doc: dict[str, Any]) -> str:
    suites = ET.Element("testsuites", name=f"vks-validator {doc['run']['site']}")
    by_domain: dict[str, list[dict[str, Any]]] = {}
    for r in doc["results"]:
        by_domain.setdefault(r["domain"], []).append(r)
    for domain, results in by_domain.items():
        suite = ET.SubElement(suites, "testsuite", name=domain, tests=str(len(results)),
                              failures=str(sum(r["status"] == "FAIL" for r in results)),
                              errors=str(sum(r["status"] == "ERROR" for r in results)),
                              skipped=str(sum(r["status"] == "SKIP" for r in results)))
        for r in results:
            case = ET.SubElement(suite, "testcase", classname=f"{domain}.{r['target']}", name=f"{r['id']} {r['title']}",
                                 time=f"{r['duration_ms'] / 1000:.3f}")
            body = "\n".join([f"observed: {r['observed']}", f"expected: {r['expected']}", *r["evidence"],
                              f"remediation: {r['remediation']}"])
            if r["status"] == "FAIL":
                ET.SubElement(case, "failure", message=r["observed"], type=r["severity"]).text = body
            elif r["status"] == "ERROR":
                ET.SubElement(case, "error", message=r["observed"], type=r["error_code"] or "error").text = body
            elif r["status"] == "SKIP":
                ET.SubElement(case, "skipped", message=r["observed"])
            elif r["status"] == "WARN":
                ET.SubElement(case, "system-out").text = "WARN\n" + body
    ET.indent(suites)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(suites, encoding="unicode") + "\n"


def write_reports(doc: dict[str, Any], out: Path, extra: tuple[str, ...] = ()) -> list[Path]:
    """Write all report files and the manifest. ``extra`` names files already in ``out`` to include in the manifest."""
    doc = REDACTOR.clean_obj(doc)
    try:
        out.mkdir(parents=True, exist_ok=True)
        contents = {
            "results.json": json.dumps(doc, indent=2, ensure_ascii=False) + "\n",
            "report.html": render_html(doc),
            "junit.xml": render_junit(doc),
            "results.csv": render_csv(doc),
            "summary.md": render_markdown(doc),
        }
        written = []
        for name, text in contents.items():
            path = out / name
            path.write_text(text, encoding="utf-8")
            written.append(path)
        names = sorted([*contents, *[e for e in extra if (out / e).exists()]])
        manifest = "".join(f"{hashlib.sha256((out / n).read_bytes()).hexdigest()}  {n}\n" for n in names)
        (out / MANIFEST).write_text(manifest, encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"Cannot write reports to {out}: {exc.strerror}.",
                          "Mount a writable folder at the output path, owned by UID 10001 (or use --user).") from exc
    return [*written, out / MANIFEST]


def verify_manifest(folder: Path) -> list[str]:
    """Return a list of problems; empty when every file matches its recorded hash."""
    manifest = folder / MANIFEST
    if not manifest.exists():
        raise ConfigError(f"{manifest} does not exist.", "Point at the folder that holds the report files.")
    problems = []
    for line in manifest.read_text(encoding="utf-8").splitlines():
        digest, _, name = line.partition("  ")
        path = folder / name
        if not path.exists():
            problems.append(f"{name}: missing")
        elif hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            problems.append(f"{name}: content differs from the manifest")
    return problems
