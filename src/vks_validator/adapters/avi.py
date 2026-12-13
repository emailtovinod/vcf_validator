"""Avi (NSX Advanced Load Balancer) Controller REST API (read-only role)."""

from __future__ import annotations

from typing import Any

from ..config import AviEndpoint
from ..errors import AuthError
from ..model import JSON
from .base import HttpSource, RateLimiter, tls_context


class AviSource(HttpSource):
    def __init__(self, cfg: AviEndpoint, timeout: float, retries: int, limiter: RateLimiter) -> None:
        super().__init__("avi", cfg.base_url, verify=tls_context(cfg.ca_bundle, cfg.verify_tls),
                         timeout=timeout, retries=retries, limiter=limiter)
        self._cfg = cfg
        self._logged_in = False

    def _login(self) -> None:
        """Session login. The API version header is taken from the controller unless set in the config."""
        version = self._cfg.api_version
        if not version:
            initial = self._checked(self.request("GET", "/api/initial-data"), "/api/initial-data").json()
            version = str(initial.get("version", {}).get("Version", ""))
        response = self.request("POST", "/login", json={"username": self._cfg.username, "password": self._cfg.secret()})
        if response.status_code != 200:
            raise AuthError(f"avi: login failed (HTTP {response.status_code}).",
                            "Check the Avi account and that it has a read-only role in the tenant.")
        self._client.headers.update({"X-Avi-Version": version, "X-Avi-Tenant": self._cfg.tenant,
                                     "Referer": self.base_url})
        self._logged_in = True

    def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        with self._lock:
            if not self._logged_in and path != "/api/initial-data":
                self._login()
        return super().get(path, params)

    def items(self, path: str, params: dict[str, Any] | None = None) -> list[JSON]:
        collected: list[JSON] = []
        page = 1
        while True:
            data = self.get(path, {"page_size": 200, **(params or {}), "page": page})
            collected.extend(data.get("results", []))
            if not data.get("next"):
                return collected
            page += 1
