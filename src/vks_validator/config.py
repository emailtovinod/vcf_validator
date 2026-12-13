"""Configuration schema (pydantic v2) and loading.

Secrets are never written in the YAML file: each credential names an environment variable
(``password_env``) or a mounted file (``password_file``).
"""

from __future__ import annotations

import os
from importlib import resources
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from .errors import ConfigError, SecretError
from .logs import REDACTOR


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Endpoint(_Model):
    host: str
    port: int = 443
    username: str = ""
    password_env: str | None = None
    password_file: Path | None = None
    ca_bundle: Path | None = None
    verify_tls: bool = True

    def secret(self) -> str:
        return read_secret(self.password_env, self.password_file, f"{self.host}")

    @property
    def base_url(self) -> str:
        return f"https://{self.host}" + ("" if self.port == 443 else f":{self.port}")


class AviEndpoint(Endpoint):
    tenant: str = "admin"
    api_version: str | None = None


class RegistryConfig(Endpoint):
    type: Literal["harbor", "generic"] = "harbor"
    approved_prefixes: list[str] = Field(default_factory=list)
    required_images_file: Path | None = None


class SupervisorConfig(_Model):
    kubeconfig: Path | None = None
    context: str | None = None
    in_cluster: bool = False
    vcenter_cluster: str | None = None


class ClusterConfig(_Model):
    name: str
    namespace: str
    kubeconfig: Path | None = None
    context: str | None = None
    kubeconfig_from_supervisor: bool = False
    in_cluster: bool = False
    node_pool_label: str = "run.tanzu.vmware.com/node-pool"
    expected_worker_taints: list[str] = Field(default_factory=list)


class SiteConfig(_Model):
    name: str
    environment: Literal["production", "pre-production", "non-production"] = "pre-production"
    operator: str = ""


class ProxyBaseline(_Model):
    http_proxy: str | None = None
    https_proxy: str | None = None
    no_proxy: list[str] = Field(default_factory=list)


class Probe(_Model):
    name: str
    url: str


class NetworkConfig(_Model):
    infrastructure_cidrs: list[str] = Field(default_factory=list)
    probes: list[Probe] = Field(default_factory=list)
    proxy: ProxyBaseline | None = None


class ObservabilityConfig(_Model):
    prometheus_url: str | None = None
    grafana_url: str | None = None
    grafana_token_env: str | None = None
    ca_bundle: Path | None = None
    required_dashboards: list[str] = Field(default_factory=list)


class LifecycleConfig(_Model):
    target_kubernetes_version: str | None = None
    compatibility_matrix_file: Path | None = None


class AddonsConfig(_Model):
    required_packages: list[str] = Field(default_factory=list)


class PolicyConfig(_Model):
    waivers_file: Path | None = None
    allowlists_file: Path | None = None
    attestations_dir: Path | None = None


class RunConfig(_Model):
    tiers: list[Literal["T0", "T1", "T2"]] = ["T0"]
    concurrency: int = Field(default=8, ge=1, le=32)
    check_timeout_s: float = Field(default=60, gt=0)
    time_budget_s: float = Field(default=900, gt=0)
    http_timeout_s: float = Field(default=15, gt=0)
    retries: int = Field(default=2, ge=0, le=5)
    rate_limit_per_s: float = Field(default=20, gt=0)
    include: list[str] = Field(default_factory=list)
    exclude: list[str] = Field(default_factory=list)


class ScoringConfig(_Model):
    error_blocks_go: bool = True


class Config(_Model):
    site: SiteConfig
    profile: Literal["bronze", "silver", "gold", "platinum"] = "silver"
    vcenter: Endpoint | None = None
    nsx: Endpoint | None = None
    avi: AviEndpoint | None = None
    supervisor: SupervisorConfig | None = None
    clusters: list[ClusterConfig] = Field(default_factory=list)
    registry: RegistryConfig | None = None
    network: NetworkConfig = Field(default_factory=NetworkConfig)
    observability: ObservabilityConfig = Field(default_factory=ObservabilityConfig)
    lifecycle: LifecycleConfig = Field(default_factory=LifecycleConfig)
    addons: AddonsConfig = Field(default_factory=AddonsConfig)
    policy: PolicyConfig = Field(default_factory=PolicyConfig)
    thresholds: dict[str, Any] = Field(default_factory=dict)
    components: dict[str, Any] = Field(default_factory=dict)
    run: RunConfig = Field(default_factory=RunConfig)
    scoring: ScoringConfig = Field(default_factory=ScoringConfig)

    @model_validator(mode="after")
    def _unique_clusters(self) -> Config:
        names = [c.name for c in self.clusters]
        if len(names) != len(set(names)):
            raise ValueError("clusters: names must be unique")
        return self

    def endpoints(self) -> dict[str, Endpoint]:
        """All configured infrastructure endpoints, by role."""
        found: dict[str, Endpoint] = {}
        for role in ("vcenter", "nsx", "avi", "registry"):
            value = getattr(self, role)
            if value is not None:
                found[role] = value
        return found


def read_secret(env: str | None, file: Path | None, what: str) -> str:
    """Read one secret and register it for redaction. Empty string when none is configured."""
    value = ""
    if env:
        if env not in os.environ:
            raise SecretError(
                f"Environment variable {env} (credential for {what}) is not set.",
                "Pass it with --env-file creds.env or -e; see examples/creds.env.example.",
            )
        value = os.environ[env]
    elif file:
        try:
            value = Path(file).read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise SecretError(
                f"Cannot read credential file {file} for {what}: {exc.strerror}.",
                "Mount the file read-only and make it readable by UID 10001.",
            ) from exc
    REDACTOR.register(value)
    return value


def load_yaml(path: Path, what: str) -> Any:
    try:
        return yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except OSError as exc:
        raise ConfigError(f"Cannot read {what} {path}: {exc.strerror}.", "Check the path and the volume mount.") from exc
    except yaml.YAMLError as exc:
        raise ConfigError(f"{what} {path} is not valid YAML: {exc}.", "Fix the indentation or quoting shown above.") from exc


def parse_config(raw: Any, source: str = "config") -> Config:
    if not isinstance(raw, dict):
        raise ConfigError(f"{source} must be a YAML mapping.", "Start from examples/validator.yaml.")
    try:
        return Config.model_validate(raw)
    except ValidationError as exc:
        lines = []
        for err in exc.errors():
            where = ".".join(str(p) for p in err["loc"])
            extra = ""
            if err["type"] == "extra_forbidden" and where.endswith("password"):
                extra = " (passwords are not allowed in the file; use password_env or password_file)"
            lines.append(f"{where}: {err['msg']}{extra}")
        raise ConfigError(
            f"{source} is invalid: " + "; ".join(lines),
            "See docs/CONFIG-REFERENCE.md for every key.",
        ) from exc


def load_config(path: Path) -> Config:
    return parse_config(load_yaml(path, "configuration file"), str(path))


def data_text(relative: str) -> str:
    """Read a bundled data file (catalogue, profiles, matrix, fixtures)."""
    return resources.files("vks_validator").joinpath("data", relative).read_text(encoding="utf-8")


def load_profile(name: str, overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    """Load an SLO profile and apply threshold overrides from the config."""
    profile: dict[str, Any] = yaml.safe_load(data_text(f"profiles/{name}.yaml"))
    unknown = set(overrides or {}) - set(profile["thresholds"])
    if unknown:
        raise ConfigError(
            f"Unknown threshold(s) in config: {', '.join(sorted(unknown))}.",
            "Valid names are listed in docs/CONFIG-REFERENCE.md and in the profile files.",
        )
    profile["thresholds"].update(overrides or {})
    return profile


def load_components(overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    """Expected workload names and CRD API paths (data/components.yaml), overridable per site."""
    data: dict[str, Any] = yaml.safe_load(data_text("components.yaml"))
    for key, value in (overrides or {}).items():
        if key not in data:
            raise ConfigError(f"Unknown components key '{key}'.", "See data/components.yaml for valid keys.")
        if isinstance(value, dict) and isinstance(data[key], dict):
            data[key].update(value)
        else:
            data[key] = value
    return data
