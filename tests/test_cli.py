"""Command line behaviour: exit codes, reports, compare, manifest, refusal of disruptive tiers."""

from __future__ import annotations

import copy
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import pytest
import yaml
from click.testing import CliRunner

from vks_validator.cli import _demo_config, main


def write_inputs(folder: Path, mutate: Any = None, configure: Any = None) -> tuple[Path, Path]:
    cfg, fixture = _demo_config()
    fixture = copy.deepcopy(fixture)
    raw = cfg.model_dump(mode="json", exclude_none=True)
    if mutate:
        mutate(fixture)
    if configure:
        configure(raw)
    config_path, fixture_path = folder / "validator.yaml", folder / "fixture.yaml"
    config_path.write_text(yaml.safe_dump(raw))
    fixture_path.write_text(yaml.safe_dump(fixture))
    return config_path, fixture_path


def invoke(*args: str) -> Any:
    return CliRunner().invoke(main, list(args), catch_exceptions=False)


def make_green(fixture: dict[str, Any]) -> None:
    """Not used to hide findings: builds the 'all green' variant by keeping only the clean cluster."""
    fixture["clusters"].pop("prod-02")


@pytest.fixture(scope="module")
def demo_out(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("demo")
    result = invoke("demo", "--out", str(out), "-q")
    assert result.exit_code == 0, result.output
    return out


def test_demo_writes_every_report_file(demo_out: Path) -> None:
    names = {p.name for p in demo_out.iterdir()}
    assert names == {"report.html", "summary.md", "results.json", "results.csv", "junit.xml", "events.jsonl", "manifest.sha256"}


def test_html_report_is_one_self_contained_file(demo_out: Path) -> None:
    html = demo_out.joinpath("report.html").read_text()
    assert "NO-GO" in html
    assert not re.search(r"""(src|href)\s*=\s*["']?(https?:)?//""", html), "the report must not load external assets"
    assert "<script" not in html.lower()
    assert "@import" not in html and "url(" not in html
    for needle in ("Verify by hand", "AVI-06", "sign-off", "demo-site-a"):
        assert needle in html


def test_results_json_matches_the_result_record(demo_out: Path) -> None:
    doc = json.loads(demo_out.joinpath("results.json").read_text())
    assert doc["schema_version"] == 1
    assert doc["scorecard"]["verdict"] == "NO-GO"
    record = doc["results"][0]
    for key in ("id", "domain", "title", "tier", "severity", "mode", "scope", "target", "status", "observed",
                "expected", "evidence", "remediation", "reference", "verify", "duration_ms"):
        assert key in record


def test_junit_and_csv_agree_with_json(demo_out: Path) -> None:
    doc = json.loads(demo_out.joinpath("results.json").read_text())
    root = ET.parse(demo_out / "junit.xml").getroot()
    cases = root.findall(".//testcase")
    assert len(cases) == len(doc["results"])
    assert len(root.findall(".//failure")) == doc["scorecard"]["counts"]["FAIL"]
    assert len(root.findall(".//skipped")) == doc["scorecard"]["counts"]["SKIP"]
    rows = demo_out.joinpath("results.csv").read_text().strip().splitlines()
    assert len(rows) == len(doc["results"]) + 1


def test_event_log_is_json_lines_with_run_id_and_named_events(demo_out: Path) -> None:
    events = [json.loads(line) for line in demo_out.joinpath("events.jsonl").read_text().splitlines()]
    names = {e["event"] for e in events}
    assert {"run.started", "discovery.finished", "check.finished", "run.finished", "report.writing"} <= names
    assert len({e["run_id"] for e in events}) == 1
    finished = [e for e in events if e["event"] == "check.finished"]
    assert all("check_id" in e and "duration_ms" in e and "status" in e for e in finished)


def test_manifest_verifies_and_detects_tampering(demo_out: Path, tmp_path: Path) -> None:
    assert invoke("verify", str(demo_out)).exit_code == 0
    copy_dir = tmp_path / "copy"
    copy_dir.mkdir()
    for path in demo_out.iterdir():
        (copy_dir / path.name).write_bytes(path.read_bytes())
    with (copy_dir / "results.csv").open("a") as handle:
        handle.write("tampered\n")
    result = invoke("verify", str(copy_dir))
    assert result.exit_code == 30
    assert "results.csv" in result.output


def test_run_exit_code_20_on_critical_fail(tmp_path: Path) -> None:
    config, fixture = write_inputs(tmp_path)
    result = invoke("run", "--config", str(config), "--fixture", str(fixture), "--out", str(tmp_path / "out"), "-q")
    assert result.exit_code == 20
    assert "NO-GO" in result.output


def test_run_exit_code_10_when_only_conditions_remain(tmp_path: Path) -> None:
    config, fixture = write_inputs(tmp_path)
    result = invoke("run", "--config", str(config), "--fixture", str(fixture), "--out", str(tmp_path / "out"), "-q", "--only", "SUP")
    assert result.exit_code == 0, result.output
    result = invoke("run", "--config", str(config), "--fixture", str(fixture), "--out", str(tmp_path / "out2"), "-q", "--only", "NSX")
    assert result.exit_code == 10, result.output


def test_t2_is_refused_before_anything_runs(tmp_path: Path) -> None:
    config, fixture = write_inputs(tmp_path)
    out = tmp_path / "out"
    result = invoke("run", "--config", str(config), "--fixture", str(fixture), "--out", str(out), "--tier", "T0,T2")
    assert result.exit_code == 30
    assert "T2" in result.output and "VKS-E100" in result.output
    assert not out.exists()


def test_invalid_config_gives_code_hint_and_no_traceback(tmp_path: Path) -> None:
    bad = tmp_path / "bad.yaml"
    bad.write_text("site: {name: x}\nvcenter: {host: vc, username: u, password: plaintext}\n")
    result = invoke("plan", "--config", str(bad))
    assert result.exit_code == 30
    assert "VKS-E100" in result.output and "password_env" in result.output
    assert "Traceback" not in result.output
    assert "plaintext" not in result.output
    assert invoke("plan", "--config", str(tmp_path / "missing.yaml")).exit_code == 30


def test_unexpected_exception_is_reported_as_e900(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config, fixture = write_inputs(tmp_path)

    def boom(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("disk on fire")

    monkeypatch.setattr("vks_validator.cli.execute", boom)
    result = invoke("run", "--config", str(config), "--fixture", str(fixture), "--out", str(tmp_path / "out"))
    assert result.exit_code == 30
    assert "VKS-E900" in result.output and "disk on fire" in result.output
    log = (tmp_path / "out" / "events.jsonl").read_text()
    assert "validator.crashed" in log


def test_plan_lists_actions_without_connecting(tmp_path: Path) -> None:
    config, _ = write_inputs(tmp_path)
    result = invoke("plan", "--config", str(config))
    assert result.exit_code == 0
    assert re.search(r"\d+ check\(s\) would run, \d+ would be skipped", result.output)
    assert "read-only" in result.output


def test_compare_lists_regressions_and_exits_10(tmp_path: Path) -> None:
    config, fixture = write_inputs(tmp_path)
    invoke("run", "--config", str(config), "--fixture", str(fixture), "--out", str(tmp_path / "a"), "-q")
    worse = tmp_path / "worse"
    worse.mkdir()
    config2, fixture2 = write_inputs(worse, mutate=lambda f: f["vcenter"].__setitem__("/api/appliance/health/system", "red"))
    invoke("run", "--config", str(config2), "--fixture", str(fixture2), "--out", str(tmp_path / "b"), "-q")
    result = invoke("compare", str(tmp_path / "a" / "results.json"), str(tmp_path / "b" / "results.json"), "--json")
    assert result.exit_code == 10
    diff = json.loads(result.output)
    assert [(e["check"], e["from"], e["to"]) for e in diff["regressions"]] == [("INF-01", "PASS", "FAIL")]
    back = invoke("compare", str(tmp_path / "b" / "results.json"), str(tmp_path / "a" / "results.json"))
    assert back.exit_code == 0
    assert "Improvements (1)" in back.output
    assert invoke("compare", str(config), str(config)).exit_code == 30


def test_report_command_rebuilds_from_results_json(demo_out: Path, tmp_path: Path) -> None:
    result = invoke("report", str(demo_out / "results.json"), "--out", str(tmp_path / "again"))
    assert result.exit_code == 0
    assert (tmp_path / "again" / "report.html").read_text() == (demo_out / "report.html").read_text()


def test_informational_commands() -> None:
    listing = invoke("list-checks", "--domain", "nsx")
    assert "NSX-01" in listing.output and "INF-01" not in listing.output
    explained = invoke("explain", "avi-06")
    assert "Verify by hand" in explained.output and "weight 5" in explained.output
    assert invoke("explain", "XX-1").exit_code == 30
    assert "171 checks" in invoke("version").output
    assert "Self-test passed." in invoke("self-test").output
