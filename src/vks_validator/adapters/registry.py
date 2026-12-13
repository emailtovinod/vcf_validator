"""OCI registry (distribution API) and Harbor API access."""

from __future__ import annotations

import re

from ..config import RegistryConfig
from ..errors import AdapterError
from .base import HttpSource, RateLimiter, tls_context

MANIFEST_TYPES = ", ".join([
    "application/vnd.oci.image.index.v1+json", "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json", "application/vnd.docker.distribution.manifest.v2+json",
])


class RegistrySource(HttpSource):
    def __init__(self, cfg: RegistryConfig, timeout: float, retries: int, limiter: RateLimiter) -> None:
        auth = (cfg.username, cfg.secret()) if cfg.username else None
        super().__init__("registry", cfg.base_url, verify=tls_context(cfg.ca_bundle, cfg.verify_tls),
                         timeout=timeout, retries=retries, limiter=limiter, auth=auth)
        self._auth = auth
        self._tokens: dict[str, str] = {}

    def ping(self) -> int:
        """GET /v2/ : 200 or 401 both prove a registry is answering."""
        return self.request("GET", "/v2/").status_code

    def _token(self, challenge: str, repository: str) -> str:
        fields = dict(re.findall(r'(\w+)="([^"]*)"', challenge))
        if "realm" not in fields:
            raise AdapterError("registry: unsupported authentication challenge.", "Only Basic and Bearer token auth are supported.")
        params = {"service": fields.get("service", ""), "scope": f"repository:{repository}:pull"}
        response = self._client.get(fields["realm"], params=params)
        if response.status_code != 200:
            raise AdapterError(f"registry: token service returned HTTP {response.status_code}.")
        body = response.json()
        return str(body.get("token") or body.get("access_token") or "")

    def manifest_exists(self, repository: str, reference: str) -> bool:
        """HEAD /v2/<repository>/manifests/<tag or digest>."""
        path = f"/v2/{repository}/manifests/{reference}"
        headers = {"Accept": MANIFEST_TYPES}
        if repository in self._tokens:
            headers["Authorization"] = f"Bearer {self._tokens[repository]}"
        response = self.request("HEAD", path, headers=headers)
        challenge = response.headers.get("www-authenticate", "")
        if response.status_code == 401 and challenge.lower().startswith("bearer"):
            self._tokens[repository] = self._token(challenge, repository)
            headers["Authorization"] = f"Bearer {self._tokens[repository]}"
            response = self.request("HEAD", path, headers=headers, auth=None)
        if response.status_code == 404:
            return False
        self._checked(response, path)
        return True
