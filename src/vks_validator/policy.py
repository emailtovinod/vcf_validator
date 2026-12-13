"""Human decisions recorded as data: waivers, allowlists and attestations.

Every entry has an owner and an expiry date. An expired or missing entry never helps a check pass.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date as Date
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import PolicyConfig, load_yaml
from .errors import ConfigError


def _as_date(value: Any, what: str) -> Date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, Date):
        return value
    try:
        return Date.fromisoformat(str(value))
    except ValueError as exc:
        raise ConfigError(f"{what}: '{value}' is not a date.", "Use ISO format, for example 2027-06-30.") from exc


def _require(entry: Any, keys: tuple[str, ...], what: str) -> dict[str, Any]:
    if not isinstance(entry, dict):
        raise ConfigError(f"{what}: entry must be a mapping.", "See the examples/ folder.")
    missing = [k for k in keys if not entry.get(k)]
    if missing:
        raise ConfigError(f"{what}: missing field(s) {', '.join(missing)}.", "Every entry needs an owner and an expiry.")
    return entry


@dataclass(frozen=True)
class Waiver:
    check: str
    owner: str
    reason: str
    expires: Date
    target: str = "*"

    def applies(self, check_id: str, target: str, today: Date) -> bool:
        return self.check == check_id and self.target in ("*", target) and self.expires >= today


@dataclass(frozen=True)
class Attestation:
    check: str
    owner: str
    date: Date
    evidence: str
    expires: Date
    source: str


@dataclass
class Policy:
    today: Date
    waivers: list[Waiver] = field(default_factory=list)
    allowlists: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    attestations: dict[str, Attestation] = field(default_factory=dict)

    def waiver_for(self, check_id: str, target: str) -> Waiver | None:
        return next((w for w in self.waivers if w.applies(check_id, target, self.today)), None)

    def expired_waivers(self, check_id: str) -> list[Waiver]:
        return [w for w in self.waivers if w.check == check_id and w.expires < self.today]

    def allowed(self, name: str) -> tuple[set[str], list[str]]:
        """Return (values currently allowed, notes about expired entries) for one allowlist."""
        values: set[str] = set()
        notes: list[str] = []
        for entry in self.allowlists.get(name, []):
            if entry["expires"] >= self.today:
                values.add(str(entry["value"]))
            else:
                notes.append(f"allowlist entry '{entry['value']}' expired {entry['expires']} (owner {entry['owner']})")
        return values, notes


def load_policy(cfg: PolicyConfig, today: Date | None = None) -> Policy:
    policy = Policy(today=today or Date.today())
    if cfg.waivers_file:
        raw = load_yaml(cfg.waivers_file, "waivers file") or {}
        for entry in raw.get("waivers", []):
            e = _require(entry, ("check", "owner", "reason", "expires"), f"{cfg.waivers_file}")
            policy.waivers.append(
                Waiver(str(e["check"]), str(e["owner"]), str(e["reason"]),
                       _as_date(e["expires"], "waiver expires"), str(e.get("target", "*")))
            )
    if cfg.allowlists_file:
        raw = load_yaml(cfg.allowlists_file, "allowlists file") or {}
        for name, entries in raw.items():
            policy.allowlists[name] = []
            for entry in entries or []:
                e = _require(entry, ("value", "owner", "expires"), f"{cfg.allowlists_file}:{name}")
                policy.allowlists[name].append({**e, "expires": _as_date(e["expires"], "allowlist expires")})
    if cfg.attestations_dir:
        folder = Path(cfg.attestations_dir)
        if not folder.is_dir():
            raise ConfigError(f"Attestations folder {folder} does not exist.", "Mount it or remove policy.attestations_dir.")
        for path in sorted(folder.glob("*.y*ml")):
            e = _require(load_yaml(path, "attestation"), ("check", "owner", "date", "evidence", "expires"), str(path))
            policy.attestations[str(e["check"])] = Attestation(
                str(e["check"]), str(e["owner"]), _as_date(e["date"], "attestation date"),
                str(e["evidence"]), _as_date(e["expires"], "attestation expires"), path.name,
            )
    return policy
