"""Shared HTTP plumbing: TLS trust, rate limiting, retries, error mapping and per-run caching."""

from __future__ import annotations

import ssl
import threading
import time
from pathlib import Path
from typing import Any, Protocol

import httpx

from ..errors import AdapterError, AuthError, EndpointError, NotFound
from ..logs import event
from ..model import JSON


class Source(Protocol):
    """Read access to one system. ``get`` returns decoded JSON, ``items`` a full (paged) collection."""

    name: str
    base_url: str

    def get(self, path: str, params: dict[str, Any] | None = None) -> Any: ...
    def items(self, path: str, params: dict[str, Any] | None = None) -> list[JSON]: ...
    def text(self, path: str) -> str: ...


class KubeSource(Source, Protocol):
    def anonymous_status(self, path: str) -> int: ...
    def can_i(self, verb: str, resource: str, group: str = "") -> bool: ...


class RateLimiter:
    """Spaces requests so the validator cannot overload the systems it is checking."""

    def __init__(self, per_second: float) -> None:
        self._interval = 1.0 / per_second
        self._lock = threading.Lock()
        self._next = 0.0

    def wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            delay = self._next - now
            self._next = max(now, self._next) + self._interval
        if delay > 0:
            time.sleep(delay)


def tls_context(ca_bundle: Path | None, verify: bool) -> ssl.SSLContext | bool:
    if not verify:
        return False
    if ca_bundle is None:
        return True
    try:
        return ssl.create_default_context(cafile=str(ca_bundle))
    except (OSError, ssl.SSLError) as exc:
        raise EndpointError(
            f"Cannot load CA bundle {ca_bundle}: {exc}.",
            "The file must contain PEM certificates and be readable by UID 10001.",
        ) from exc


def _connect_hint(exc: Exception, name: str) -> str:
    text = str(exc)
    if "CERTIFICATE_VERIFY_FAILED" in text:
        return f"The {name} certificate is not trusted. Set ca_bundle to the issuing CA (PEM) in the config."
    if "Name or service not known" in text or "nodename nor servname" in text or "getaddrinfo" in text:
        return f"The {name} host name does not resolve. Check DNS on the jump host or use --add-host."
    if "refused" in text:
        return f"The {name} port is closed. Check host, port and firewall rules from the jump host."
    return f"Check network reachability of {name} from where the validator runs."


class HttpSource:
    """JSON over HTTPS with GET only (plus the documented session logins)."""

    def __init__(
        self,
        name: str,
        base_url: str,
        *,
        verify: ssl.SSLContext | bool = True,
        timeout: float = 15,
        retries: int = 2,
        limiter: RateLimiter | None = None,
        headers: dict[str, str] | None = None,
        auth: tuple[str, str] | None = None,
        cert: tuple[str, str] | None = None,
    ) -> None:
        self.name = name
        self.base_url = base_url.rstrip("/")
        self._retries = retries
        self._limiter = limiter or RateLimiter(50)
        self._client = httpx.Client(
            base_url=self.base_url, verify=verify, timeout=timeout, headers=headers or {}, auth=auth,
            cert=cert, trust_env=False, follow_redirects=False,
        )
        self._cache: dict[tuple[str, str], Any] = {}
        self._lock = threading.Lock()
        if verify is False:
            event("tls.verification_disabled", f"TLS verification is disabled for {name}.", 30, system=name)

    def close(self) -> None:
        self._client.close()

    def request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        attempt = 0
        while True:
            self._limiter.wait()
            started = time.monotonic()
            try:
                response = self._client.request(method, path, **kwargs)
            except httpx.TimeoutException as exc:
                error: Exception = EndpointError(
                    f"{self.name}: no answer from {self.base_url}{path} within the timeout.",
                    "Raise run.http_timeout_s or check the load on the endpoint.",
                )
                error.__cause__ = exc
            except httpx.HTTPError as exc:
                error = EndpointError(f"{self.name}: cannot connect to {self.base_url}: {exc}.", _connect_hint(exc, self.name))
                error.__cause__ = exc
            else:
                ms = int((time.monotonic() - started) * 1000)
                event("api.call", f"{method} {path} -> {response.status_code}", 10,
                      system=self.name, method=method, path=path, status=response.status_code, duration_ms=ms)
                if response.status_code < 500:
                    return response
                error = AdapterError(
                    f"{self.name}: {method} {path} returned HTTP {response.status_code}.",
                    "The endpoint reported an internal error; check its own health and logs.",
                )
            if attempt >= self._retries:
                raise error
            attempt += 1
            event("api.retry", f"{self.name}: retry {attempt} for {method} {path}", 30, system=self.name, path=path)
            time.sleep(0.5 * attempt)

    def _checked(self, response: httpx.Response, path: str) -> httpx.Response:
        code = response.status_code
        if code in (401, 403):
            raise AuthError(
                f"{self.name}: access to {path} was denied (HTTP {code}).",
                "Check the credential and that the account has the read-only role listed in docs/RUNBOOK.md.",
            )
        if code == 404:
            raise NotFound(
                f"{self.name}: {path} does not exist (HTTP 404).",
                "The API path may differ in this product version; see docs/VERIFY.md.",
            )
        if code >= 400:
            raise AdapterError(f"{self.name}: GET {path} returned HTTP {code}: {response.text[:200]}")
        return response

    def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        key = (path, repr(sorted((params or {}).items())))
        with self._lock:
            if key in self._cache:
                return self._cache[key]
        response = self._checked(self.request("GET", path, params=params), path)
        try:
            data = response.json()
        except ValueError as exc:
            raise AdapterError(f"{self.name}: {path} did not return JSON.", "See docs/VERIFY.md for this API path.") from exc
        with self._lock:
            self._cache[key] = data
        return data

    def text(self, path: str) -> str:
        return self._checked(self.request("GET", path), path).text

    def items(self, path: str, params: dict[str, Any] | None = None) -> list[JSON]:
        return as_items(self.get(path, params))


def as_items(data: Any) -> list[JSON]:
    """Normalise the collection shapes used by Kubernetes, NSX, Avi and vCenter."""
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in ("items", "results", "value"):
            if isinstance(data.get(key), list):
                return list(data[key])
    raise AdapterError("Expected a collection but received a single object.", "See docs/VERIFY.md for this API path.")
