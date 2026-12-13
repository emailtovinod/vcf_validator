"""Air-gap and secret-handling guarantees."""

from __future__ import annotations

import socket
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner

from test_cli import write_inputs
from vks_validator.cli import main
from vks_validator.config import parse_config, read_secret
from vks_validator.errors import SecretError
from vks_validator.logs import MASK, REDACTOR, Redactor

PLANTED = "Pl4nted-S3cret-Value!"
JWT = "eyJhbGciOiJSUzI1NiIsImtpZCI6IjEyMyJ9.eyJzdWIiOiJzeXN0ZW06c2VydmljZWFjY291bnQifQ.c2lnbmF0dXJlLXZhbHVl"


def test_demo_runs_with_every_socket_blocked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Acceptance criterion 1: no egress. Any attempt to resolve or connect fails the test."""

    def blocked(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError(f"network use attempted: {args[:2]}")

    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket.socket, "connect_ex", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)
    monkeypatch.setattr(socket, "create_connection", blocked)
    result = CliRunner().invoke(main, ["demo", "--out", str(tmp_path), "-q"], catch_exceptions=False)
    assert result.exit_code == 0, result.output
    assert "ERROR" not in result.output


def test_secrets_never_reach_any_output_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Acceptance criterion 5: a registered credential and secret-looking API content are masked everywhere."""
    monkeypatch.setenv("VCENTER_PASSWORD", PLANTED)
    assert read_secret("VCENTER_PASSWORD", None, "vCenter") == PLANTED

    def plant(fixture: dict[str, Any]) -> None:
        # The endpoint echoes the credential and leaks a token; both would land in evidence unredacted.
        fixture["vcenter"]["/api/appliance/health/system"] = f"red (login as admin failed, pwd {PLANTED})"
        fixture["vcenter"]["/api/appliance/health/load"] = f"orange token={JWT}"
        fixture["nsx"]["/api/v1/cluster/status"]["mgmt_cluster_status"]["status"] = "DEGRADED password: hunter2hunter2"

    config, fixture = write_inputs(tmp_path, mutate=plant)
    out = tmp_path / "out"
    result = CliRunner().invoke(main, ["run", "--config", str(config), "--fixture", str(fixture), "--out", str(out), "-v"])
    assert result.exit_code == 20
    files = sorted(p for p in out.iterdir())
    assert len(files) == 7
    for path in files:
        text = path.read_text()
        for secret in (PLANTED, JWT, "hunter2hunter2"):
            assert secret not in text, f"{secret!r} leaked into {path.name}"
    assert PLANTED not in result.output and JWT not in result.output
    assert MASK in (out / "results.json").read_text()


def test_redactor_patterns() -> None:
    r = Redactor()
    r.register("abcd-very-secret")
    r.register("abc")  # too short to be a credential; must not mask ordinary text
    assert r.clean("value abcd-very-secret here") == f"value {MASK} here"
    assert r.clean("abc stays") == "abc stays"
    assert "s3cr3tvalue" not in r.clean("Authorization: Bearer s3cr3tvalue123")
    assert "p4ss" not in r.clean('password="p4ss word"')
    assert "MIIE" not in r.clean("-----BEGIN RSA PRIVATE KEY-----\nMIIE\n-----END RSA PRIVATE KEY-----")
    assert r.clean_obj({"a": ["token=xyz12345", 5]}) == {"a": [f"token={MASK}", 5]}


def test_passwords_cannot_be_written_in_the_config() -> None:
    with pytest.raises(Exception, match="password_env"):
        parse_config({"site": {"name": "s"}, "nsx": {"host": "n", "username": "u", "password": "x"}})


def test_missing_secret_is_a_clear_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NOPE_PASSWORD", raising=False)
    with pytest.raises(SecretError, match="NOPE_PASSWORD"):
        read_secret("NOPE_PASSWORD", None, "NSX")
    with pytest.raises(SecretError, match="Cannot read"):
        read_secret(None, tmp_path / "missing", "NSX")
    secret_file = tmp_path / "pw"
    secret_file.write_text("from-file-secret\n")
    assert read_secret(None, secret_file, "NSX") == "from-file-secret"
    assert REDACTOR.clean("x from-file-secret y") == f"x {MASK} y"
