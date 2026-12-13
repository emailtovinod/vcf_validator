"""HTTP adapter behaviour against an in-process mock transport (no sockets)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest

from vks_validator.adapters import base
from vks_validator.adapters.base import HttpSource, RateLimiter, as_items
from vks_validator.adapters.kubernetes import from_kubeconfig_text
from vks_validator.errors import AdapterError, AuthError, ConfigError, EndpointError, NotFound
from vks_validator.helpers import cpu_millis, days_until, image_registry, image_tag, mem_bytes, parse_time
from vks_validator.runner import parse_version


def source(handler: Any, retries: int = 2) -> HttpSource:
    src = HttpSource("test", "https://api.invalid", retries=retries, limiter=RateLimiter(10_000))
    src._client = httpx.Client(transport=httpx.MockTransport(handler), base_url="https://api.invalid")
    return src


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(base.time, "sleep", lambda s: None)


def test_get_returns_json_and_caches() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        assert request.method == "GET"
        return httpx.Response(200, json={"results": [{"id": 1}]})

    src = source(handler)
    assert src.items("/things") == [{"id": 1}]
    assert src.get("/things") == {"results": [{"id": 1}]}
    assert calls == ["/things"]


@pytest.mark.parametrize(("status", "error"), [(401, AuthError), (403, AuthError), (404, NotFound), (400, AdapterError)])
def test_http_errors_map_to_typed_errors_with_hints(status: int, error: type[Exception]) -> None:
    src = source(lambda request: httpx.Response(status, text="no"))
    with pytest.raises(error) as info:
        src.get("/x")
    assert "test" in str(info.value) and "VKS-E2" in str(info.value)


def test_server_errors_are_retried_then_succeed() -> None:
    answers = [httpx.Response(503), httpx.Response(502), httpx.Response(200, json={"ok": True})]
    src = source(lambda request: answers.pop(0))
    assert src.get("/flaky") == {"ok": True}
    assert answers == []


def test_retries_are_bounded() -> None:
    count = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        count["n"] += 1
        return httpx.Response(500)

    with pytest.raises(AdapterError, match="HTTP 500"):
        source(handler, retries=1).get("/down")
    assert count["n"] == 2


def test_connect_failures_explain_what_to_check() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("[Errno 111] Connection refused")

    def slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    with pytest.raises(EndpointError, match="port is closed"):
        source(refuse, retries=0).get("/x")
    with pytest.raises(EndpointError, match="http_timeout_s"):
        source(slow, retries=0).get("/x")


def test_non_json_answer_is_an_adapter_error() -> None:
    with pytest.raises(AdapterError, match="did not return JSON"):
        source(lambda request: httpx.Response(200, text="<html>")).get("/x")
    with pytest.raises(AdapterError):
        as_items({"single": "object"})


KUBECONFIG = """
apiVersion: v1
current-context: main
clusters: [{name: c, cluster: {server: "https://10.0.0.1:6443", insecure-skip-tls-verify: true}}]
contexts: [{name: main, context: {cluster: c, user: u}}]
users: [{name: u, user: USER}]
"""


def test_kubeconfig_with_token_is_accepted_and_paginates(tmp_path: Path) -> None:
    src = from_kubeconfig_text("prod", KUBECONFIG.replace("USER", "{token: abcdef123456}"), None, tmp_path, 5, 0, RateLimiter(10_000))
    assert src.base_url == "https://10.0.0.1:6443"
    pages = [{"items": [{"n": 1}], "metadata": {"continue": "next"}}, {"items": [{"n": 2}], "metadata": {}}]
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url.query, "ascii") if isinstance(request.url.query, bytes) else str(request.url.query))
        return httpx.Response(200, json=pages.pop(0))

    src._client = httpx.Client(transport=httpx.MockTransport(handler), base_url=src.base_url)
    assert src.items("/api/v1/pods") == [{"n": 1}, {"n": 2}]
    assert "continue=next" in seen[1]


@pytest.mark.parametrize(
    ("user", "message"),
    [("{exec: {command: kubectl-vsphere}}", "exec or auth-provider"), ("{}", "no token and no client certificate")],
)
def test_kubeconfig_problems_are_explained(tmp_path: Path, user: str, message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        from_kubeconfig_text("prod", KUBECONFIG.replace("USER", user), None, tmp_path, 5, 0, RateLimiter(10_000))
    with pytest.raises(ConfigError, match="incomplete"):
        from_kubeconfig_text("prod", "clusters: []", None, tmp_path, 5, 0, RateLimiter(10_000))


def test_quantity_and_version_helpers() -> None:
    assert cpu_millis("250m") == 250 and cpu_millis("2") == 2000
    assert mem_bytes("1Gi") == 2**30 and mem_bytes("500M") == 500_000_000
    assert parse_version("v1.33.4+vmware.1-fips") == (1, 33, 4)
    assert parse_version("garbage") is None
    assert image_registry("harbor.demo.example/lib/app:1.2") == "harbor.demo.example"
    assert image_tag("harbor.demo.example:8443/lib/app") == "" and image_tag("r.example/app:1.2") == "1.2"
    now = parse_time("2026-12-01T00:00:00Z")
    assert now is not None and days_until("2026-12-31T00:00:00Z", now) == 30
