"""NSX Manager and Policy API (read-only, Auditor role)."""

from __future__ import annotations

from typing import Any

from ..config import Endpoint
from ..model import JSON
from .base import HttpSource, RateLimiter, tls_context


class NsxSource(HttpSource):
    def __init__(self, cfg: Endpoint, timeout: float, retries: int, limiter: RateLimiter) -> None:
        super().__init__(
            "nsx", cfg.base_url, verify=tls_context(cfg.ca_bundle, cfg.verify_tls), timeout=timeout,
            retries=retries, limiter=limiter, auth=(cfg.username, cfg.secret()), headers={"Accept": "application/json"},
        )

    def items(self, path: str, params: dict[str, Any] | None = None) -> list[JSON]:
        """Collect all pages; NSX returns ``results`` and a ``cursor`` while more pages exist."""
        collected: list[JSON] = []
        query = dict(params or {})
        while True:
            page = self.get(path, query)
            collected.extend(page.get("results", []))
            cursor = page.get("cursor")
            if not cursor:
                return collected
            query = {**query, "cursor": cursor}
