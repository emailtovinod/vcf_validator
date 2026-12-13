"""Command line interface. Exit codes: 0 GO, 10 GO WITH CONDITIONS, 20 NO-GO, 30 validator error."""

from __future__ import annotations

import json
import sys
import tempfile
from collections.abc import Callable
from functools import wraps
from importlib import resources
from pathlib import Path
from typing import Any

import click
import yaml

from . import __version__
from .config import Config, data_text, load_components, load_config, load_profile, load_yaml, parse_config
from .discovery import CAPABILITY_HELP, discover, live_sources
from .engine import RunResult, execute, load_matrix, new_run_id
from .errors import EXIT_ERROR, EXIT_GO, ConfigError, ValidatorError
from .logs import close_logging, event, setup_logging
from .registry import DOMAINS, NOT_IMPLEMENTED, catalogue, implementations
from .report.compare import compare as compare_docs
from .report.compare import load_results
from .report.compare import render as render_compare
from .report.writer import verify_manifest, write_reports
from .runner import select

LOG_FILE = "events.jsonl"


def guarded(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Turn every failure into one clear message and exit code 30; never a traceback for the operator."""

    @wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return fn(*args, **kwargs)
        except ValidatorError as exc:
            event("validator.error", exc.message, 40, error_code=exc.code, hint=exc.hint)
            click.echo(f"ERROR {exc}", err=True)
        except KeyboardInterrupt:
            event("validator.interrupted", "Interrupted by the operator.", 40)
            click.echo("ERROR Interrupted. T0 checks are read-only; nothing needs cleaning up.", err=True)
        except Exception as exc:
            event("validator.crashed", f"{type(exc).__name__}: {exc}", 50, exc_info=exc)
            click.echo(f"ERROR [VKS-E900] Unexpected {type(exc).__name__}: {exc}. "
                       f"Hint: keep {LOG_FILE} and report this defect.", err=True)
        finally:
            close_logging()
        sys.exit(EXIT_ERROR)

    return wrapper


@click.group(context_settings={"help_option_names": ["-h", "--help"]})
@click.version_option(__version__, prog_name="vks-validator")
def main() -> None:
    """Validate VKS clusters on VCF before promotion to production. Read-only by default."""


def _apply_overrides(cfg: Config, profile: str | None, tier: str | None) -> Config:
    raw = cfg.model_dump(mode="json", exclude_none=True)
    if profile:
        raw["profile"] = profile
    if tier:
        raw["run"]["tiers"] = [t.strip().upper() for t in tier.split(",") if t.strip()]
    return parse_config(raw, "config with command line overrides")


def _run(cfg: Config, out: Path, fixture: dict[str, Any] | None, only: list[str], verbosity: int) -> RunResult:
    run_id = new_run_id()
    try:
        out.mkdir(parents=True, exist_ok=True)
        setup_logging(out / LOG_FILE, verbosity, run_id)
    except OSError as exc:
        setup_logging(None, verbosity, run_id)
        raise ConfigError(f"Cannot write to the output folder {out}: {exc.strerror}.",
                          "Mount a writable folder (-v ./out:/out) owned by UID 10001, or pass --user.") from exc
    result = execute(cfg, run_id, fixture, only or None)
    event("report.writing", f"Writing reports to {out}")
    close_logging()
    write_reports(result.to_dict(), out, extra=(LOG_FILE,))
    card = result.scorecard
    click.echo("")
    click.echo(f"Verdict: {card.verdict}   overall score: {card.overall}   "
               + "  ".join(f"{k} {v}" for k, v in card.counts.items() if v))
    for reason in card.reasons:
        click.echo(f"  - {reason}")
    click.echo(f"Reports: {out}/report.html (start here), summary.md, results.json, results.csv, junit.xml, "
               f"{LOG_FILE}, manifest.sha256")
    return result


@main.command()
@click.option("--config", "config_path", required=True, type=click.Path(path_type=Path), help="Validator config (YAML).")
@click.option("--out", default="/out", show_default=True, type=click.Path(path_type=Path), help="Folder for reports and the event log.")
@click.option("--profile", type=click.Choice(["bronze", "silver", "gold", "platinum"]), help="Override the SLO profile.")
@click.option("--tier", help="Override tiers, comma separated (this release implements T0).")
@click.option("--only", multiple=True, help="Run only these check IDs or domain prefixes (repeatable), e.g. --only NSX --only CP-02.")
@click.option("--fixture", type=click.Path(path_type=Path), help="Replay recorded responses instead of connecting (offline test).")
@click.option("-v", "--verbose", is_flag=True, help="Show every API call on the console.")
@click.option("-q", "--quiet", is_flag=True, help="Show warnings and errors only.")
@guarded
def run(config_path: Path, out: Path, profile: str | None, tier: str | None, only: tuple[str, ...],
        fixture: Path | None, verbose: bool, quiet: bool) -> None:
    """Run the validation and write the reports. The exit code carries the verdict."""
    cfg = _apply_overrides(load_config(config_path), profile, tier)
    if "T2" in cfg.run.tiers:
        raise ConfigError("Tier T2 (disruptive tests) is not implemented in this release and will not run.",
                          "Remove T2 from run.tiers / --tier. Nothing was changed.")
    data = load_yaml(fixture, "fixture file") if fixture else None
    result = _run(cfg, out, data, list(only), 1 if verbose else (-1 if quiet else 0))
    sys.exit(result.scorecard.exit_code)


def _demo_config() -> tuple[Config, dict[str, Any]]:
    base = resources.files("vks_validator").joinpath("data", "fixtures")
    raw = yaml.safe_load(data_text("fixtures/demo-config.yaml"))
    raw["policy"] = {"waivers_file": str(base / "demo-policy" / "waivers.yaml"),
                     "allowlists_file": str(base / "demo-policy" / "allowlists.yaml"),
                     "attestations_dir": str(base / "demo-policy" / "attestations")}
    raw["registry"]["required_images_file"] = str(base / "demo-policy" / "required-images.yaml")
    return parse_config(raw, "demo config"), yaml.safe_load(data_text("fixtures/demo.yaml"))


@main.command()
@click.option("--out", default="/out", show_default=True, type=click.Path(path_type=Path))
@click.option("-q", "--quiet", is_flag=True)
@guarded
def demo(out: Path, quiet: bool) -> None:
    """Produce the full report set from bundled sample data. Needs no infrastructure and no network."""
    cfg, fixture = _demo_config()
    _run(cfg, out, fixture, [], -1 if quiet else 0)
    click.echo("Demo data only: the verdict above describes the bundled sample, not your environment.")
    sys.exit(EXIT_GO)


@main.command()
@click.option("--config", "config_path", required=True, type=click.Path(path_type=Path))
@click.option("--profile", type=click.Choice(["bronze", "silver", "gold", "platinum"]))
@click.option("--tier")
@click.option("--only", multiple=True)
@guarded
def plan(config_path: Path, profile: str | None, tier: str | None, only: tuple[str, ...]) -> None:
    """Dry run: list what 'run' would execute. Makes no connection and changes nothing."""
    cfg = _apply_overrides(load_config(config_path), profile, tier)
    load_profile(cfg.profile, cfg.thresholds)
    load_components(cfg.components)
    impl = implementations()
    configured = set(cfg.endpoints()) | ({"supervisor"} if cfg.supervisor else set()) | (
        {"cluster"} if cfg.clusters else set()) | ({"prometheus"} if cfg.observability.prometheus_url else set()) | (
        {"grafana"} if cfg.observability.grafana_url else set()) | (
        {"target_version"} if cfg.lifecycle.target_kubernetes_version else set())
    click.echo(f"Site {cfg.site.name} ({cfg.site.environment}), profile {cfg.profile}, tiers {', '.join(cfg.run.tiers)}")
    click.echo("All selected checks are read-only (tier T0): no object is created, changed or deleted.\n")
    click.echo(f"{'ID':<9}{'TIER':<5}{'SEVERITY':<10}{'TARGETS':<22}{'ACTION':<8}DETAIL")
    counts = {"run": 0, "skip": 0}
    for meta in select(cfg, list(only) or None):
        targets = ", ".join(c.name for c in cfg.clusters) if meta.scope.value == "cluster" and cfg.clusters else "site"
        missing = [c for c in meta.requires if c not in configured]
        if meta.id not in impl:
            action, detail = "skip", meta.skip_reason or NOT_IMPLEMENTED
        elif missing:
            action, detail = "skip", CAPABILITY_HELP.get(missing[0], missing[0])
        else:
            action, detail = "run", meta.title
        counts[action] += 1
        click.echo(f"{meta.id:<9}{meta.tier.value:<5}{meta.severity.value:<10}{targets[:21]:<22}{action:<8}{detail}")
    click.echo(f"\n{counts['run']} check(s) would run, {counts['skip']} would be skipped.")


@main.command("discover")
@click.option("--config", "config_path", required=True, type=click.Path(path_type=Path))
@guarded
def discover_cmd(config_path: Path) -> None:
    """Connect to every configured endpoint and print versions, topology and reachability."""
    cfg = load_config(config_path)
    setup_logging(None, 0)
    sources = live_sources(cfg)
    try:
        found = discover(cfg, sources)
    finally:
        sources.close()
    click.echo(json.dumps({**found.to_dict(), "unusable": sources.broken}, indent=2))
    if sources.broken:
        sys.exit(EXIT_ERROR)


@main.command("list-checks")
@click.option("--domain", help="Limit to one domain prefix, e.g. NSX.")
@click.option("--implemented", is_flag=True, help="Only checks implemented in this release.")
def list_checks(domain: str | None, implemented: bool) -> None:
    """List the check catalogue."""
    impl = implementations()
    click.echo(f"{'ID':<9}{'TIER':<5}{'SEVERITY':<10}{'MODE':<13}{'SCOPE':<9}{'IMPL':<6}TITLE")
    for meta in catalogue().values():
        if (domain and meta.domain != domain.upper()) or (implemented and meta.id not in impl):
            continue
        click.echo(f"{meta.id:<9}{meta.tier.value:<5}{meta.severity.value:<10}{meta.mode.value:<13}{meta.scope.value:<9}"
                   f"{'yes' if meta.id in impl else 'no':<6}{meta.title}")
    click.echo(f"\n{len(impl)} of {len(catalogue())} checks are implemented in this release.")


@main.command()
@click.argument("check_id")
@guarded
def explain(check_id: str) -> None:
    """Show everything the catalogue says about one check."""
    meta = catalogue().get(check_id.upper())
    if meta is None:
        raise ConfigError(f"No check with ID {check_id}.", "Use list-checks to see all IDs.")
    impl = implementations()
    rows = [("ID", meta.id), ("Domain", f"{meta.domain} - {DOMAINS[meta.domain]}"), ("Title", meta.title),
            ("Tier", meta.tier.value), ("Severity", f"{meta.severity.value} (weight {meta.severity.weight})"),
            ("Mode", meta.mode.value), ("Scope", meta.scope.value), ("Requires", ", ".join(meta.requires) or "-"),
            ("Implemented", "yes" if meta.id in impl else f"no - {meta.skip_reason or NOT_IMPLEMENTED}"),
            ("Pass criterion", meta.expected), ("Remediation", meta.remediation or "-"),
            ("Verify by hand", meta.verify or "-"), ("Reference", meta.reference or "-")]
    for key, value in rows:
        click.echo(f"{key + ':':<16}{value}")


@main.command()
@click.argument("results", type=click.Path(path_type=Path))
@click.option("--out", required=True, type=click.Path(path_type=Path))
@guarded
def report(results: Path, out: Path) -> None:
    """Re-create every report file from an existing results.json."""
    for path in write_reports(load_results(results), out):
        click.echo(str(path))


@main.command()
@click.argument("baseline", type=click.Path(path_type=Path))
@click.argument("current", type=click.Path(path_type=Path))
@click.option("--json", "as_json", is_flag=True, help="Machine-readable output.")
@guarded
def compare(baseline: Path, current: Path, as_json: bool) -> None:
    """List regressions and improvements between two results.json files. Exits 10 when there is a regression."""
    diff = compare_docs(load_results(baseline), load_results(current))
    click.echo(json.dumps(diff, indent=2) if as_json else render_compare(diff), nl=as_json)
    sys.exit(10 if diff["regressions"] else 0)


@main.command()
@click.argument("folder", type=click.Path(path_type=Path))
@guarded
def verify(folder: Path) -> None:
    """Check a report folder against its manifest.sha256."""
    problems = verify_manifest(folder)
    for problem in problems:
        click.echo(f"MISMATCH {problem}")
    if problems:
        sys.exit(EXIT_ERROR)
    click.echo("OK: every report file matches manifest.sha256.")


@main.command("self-test")
@guarded
def self_test() -> None:
    """Check that the image is complete: data files load and the demo runs end to end, offline."""
    setup_logging(None, -2)
    steps: list[tuple[str, Callable[[], Any]]] = [
        ("check catalogue", lambda: len(catalogue())),
        ("check implementations", lambda: len(implementations())),
        ("SLO profiles", lambda: [load_profile(p) for p in ("bronze", "silver", "gold", "platinum")] and "4"),
        ("component names", lambda: len(load_components())),
        ("compatibility matrix", lambda: f"as of {load_matrix()['as_of']}, authoritative={load_matrix().get('authoritative')}"),
    ]
    for label, step in steps:
        click.echo(f"ok   {label}: {step()}")
    with tempfile.TemporaryDirectory() as folder:
        cfg, fixture = _demo_config()
        result = execute(cfg, new_run_id(), fixture)
        written = write_reports(result.to_dict(), Path(folder))
        errors = [r.id for r in result.results if r.status == "ERROR"]
        if errors or verify_manifest(Path(folder)):
            raise ConfigError(f"Demo run is not clean: errors in {errors}.", "The image is incomplete; rebuild it.")
        click.echo(f"ok   demo run: {len(result.results)} results, {len(written)} files written and verified")
    click.echo("Self-test passed.")


@main.command()
def version() -> None:
    """Show tool, catalogue and compatibility matrix versions."""
    matrix = load_matrix()
    click.echo(f"vks-validator {__version__}")
    click.echo(f"catalogue: {len(catalogue())} checks, {len(implementations())} implemented")
    click.echo(f"compatibility matrix: as of {matrix.get('as_of')}, "
               + ("authoritative" if matrix.get("authoritative") else "SAMPLE DATA (not authoritative)"))


if __name__ == "__main__":
    main()
