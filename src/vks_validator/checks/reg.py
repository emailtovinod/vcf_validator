"""REG: private registry reachability, trust, credentials, image completeness, public egress."""

from __future__ import annotations

import json
import re
from pathlib import Path

from ..config import load_yaml
from ..errors import NotFound, SkipCheck, ValidatorError
from ..helpers import days_until, image_registry, images_of, name_of
from ..model import Outcome, judge
from ..registry import check
from ..runner import Context
from .cp import cluster_object


@check("REG-01")
def reachability(ctx: Context) -> Outcome:
    reg = ctx.cfg.registry
    assert reg is not None
    problems: list[str] = []
    notes: list[str] = []
    dns = ctx.probes.dns(reg.host)
    (notes if dns["addresses"] else problems).append(
        f"DNS {reg.host}: " + (", ".join(dns["addresses"]) or f"does not resolve ({dns.get('error', '')})"))
    try:
        status = ctx.registry.ping()
        (notes if status in (200, 401) else problems).append(f"GET /v2/ returned HTTP {status}")
    except ValidatorError as exc:
        problems.append(exc.message)
    notes.append("Reachability from the Supervisor and from cluster nodes is proven by the T1 pull test (REG-03).")
    return judge(problems, f"Registry {reg.host} resolves and answers", "{n} registry reachability finding(s)", notes=notes)


@check("REG-02")
def trust_bundle(ctx: Context) -> Outcome:
    reg = ctx.cfg.registry
    assert reg is not None
    problems: list[str] = []
    notes: list[str] = []
    if not reg.verify_tls:
        problems.append("the validator config disables TLS verification for the registry (verify_tls: false)")
    result = ctx.probes.tls(reg.host, reg.port, reg.ca_bundle)
    if result["verified"]:
        notes.append(f"certificate of {reg.host} verifies against " + (str(reg.ca_bundle) if reg.ca_bundle else "the system trust store"))
    else:
        problems.append(f"certificate of {reg.host} does not verify: {result['verify_error']}")
    marker = ctx.components["cluster_variables"]["trust"]
    for cluster in ctx.cfg.clusters:
        if not ctx.has("supervisor"):
            notes.append("cluster trust configuration not read (no Supervisor access)")
            break
        spec = json.dumps(ctx.sup.get(ctx.path("cluster", namespace=cluster.namespace, name=cluster.name)).get("spec", {}))
        if marker in spec:
            notes.append(f"cluster {cluster.name}: carries '{marker}'")
        elif reg.ca_bundle:
            problems.append(f"cluster {cluster.name}: no '{marker}' in its specification, nodes cannot trust a private CA")
    return judge(problems, "Registry certificate trusted without bypass", "{n} trust finding(s)", notes=notes)


@check("REG-04")
def pull_credentials(ctx: Context) -> Outcome:
    reg = ctx.cfg.registry
    assert reg is not None
    if reg.type != "harbor":
        raise SkipCheck("Robot account expiry is only read from Harbor (registry.type: harbor).")
    minimum = int(ctx.t("cert_min_days"))
    try:
        robots = ctx.registry.items("/api/v2.0/robots")
    except NotFound as exc:
        raise SkipCheck("This registry does not offer the Harbor robots API.") from exc
    problems: list[str] = []
    notes: list[str] = []
    for robot in robots:
        expires = int(robot.get("expires_at", -1))
        if robot.get("disable"):
            continue
        if expires == -1:
            notes.append(f"robot {robot.get('name')}: never expires")
            continue
        left = days_until(expires, ctx.now)
        line = f"robot {robot.get('name')}: expires in {left} days"
        (problems if left is not None and left < minimum else notes).append(line)
    return judge(problems, f"{len(robots)} robot account(s), none expiring", "{n} robot account(s) expiring", notes=notes,
                 expected=f"No robot account expiring within {minimum} days")


def split_ref(reference: str, registry_host: str) -> tuple[str, str]:
    """'host/repo/name@sha256:..' or 'repo/name:tag' -> (repository, tag or digest)."""
    ref = reference.strip()
    if ref.startswith(registry_host + "/"):
        ref = ref[len(registry_host) + 1:]
    if "@" in ref:
        repo, digest = ref.split("@", 1)
        return repo.split(":")[0], digest
    repo, _, tag = ref.rpartition(":")
    return (repo, tag) if repo and "/" not in tag else (ref, "latest")


def missing_images(ctx: Context) -> tuple[list[str], int]:
    reg = ctx.cfg.registry
    assert reg is not None
    if not reg.required_images_file:
        raise SkipCheck("No required-images list is configured (registry.required_images_file).")
    raw = load_yaml(Path(reg.required_images_file), "required-images file")
    refs = raw.get("images", []) if isinstance(raw, dict) else list(raw or [])
    missing = []
    for ref in refs:
        repo, reference = split_ref(str(ref), reg.host)
        if not ctx.registry.manifest_exists(repo, reference):
            missing.append(f"missing: {ref}")
    return missing, len(refs)


@check("REG-05")
def image_completeness(ctx: Context) -> Outcome:
    missing, total = missing_images(ctx)
    return judge(missing, f"All {total} required image(s) present", "{n} of " + str(total) + " required image(s) missing")


@check("REG-06")
def public_egress(ctx: Context) -> Outcome:
    public = set(ctx.components["public_registries"])
    problems: list[str] = []
    for pod in ctx.k8s.items("/api/v1/pods"):
        hits = sorted({image for image in images_of(pod) if image_registry(image) in public})
        if hits:
            problems.append(f"pod {name_of(pod)}: {', '.join(hits)}")
    pattern = re.compile("|".join(re.escape(host) for host in public))
    for event in ctx.k8s.items("/api/v1/events", {"fieldSelector": "type=Warning"}):
        message = str(event.get("message", ""))
        if event.get("reason") in ("Failed", "ErrImagePull", "BackOff") and "pull" in message.lower() and pattern.search(message):
            problems.append(f"event: {message[:140]}")
    return judge(problems, "No reference to or pull from a public registry", "{n} public registry reference(s)")


__all__ = ["cluster_object", "missing_images"]
