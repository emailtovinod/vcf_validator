"""Kubernetes API access through plain REST, authenticated from a kubeconfig or in-cluster account.

Supported kubeconfig credentials: bearer token, token file, client certificate and key (inline or
file). Exec credential plugins are not supported because the image ships no CLI binaries; export a
token- or certificate-based kubeconfig instead (see docs/RUNBOOK.md).
"""

from __future__ import annotations

import base64
import os
import ssl
import tempfile
from pathlib import Path
from typing import Any

import httpx
import yaml

from ..errors import AdapterError, ConfigError
from ..logs import REDACTOR
from ..model import JSON
from .base import HttpSource, RateLimiter

SA_DIR = Path("/var/run/secrets/kubernetes.io/serviceaccount")


def _material(entry: dict[str, Any], key: str, base: Path) -> bytes | None:
    """Return PEM bytes from ``<key>-data`` (base64) or the file named by ``<key>``."""
    if entry.get(f"{key}-data"):
        return base64.b64decode(entry[f"{key}-data"])
    if entry.get(key):
        return (base / entry[key]).read_bytes() if not Path(entry[key]).is_absolute() else Path(entry[key]).read_bytes()
    return None


class KubernetesSource(HttpSource):
    def __init__(self, name: str, server: str, context: ssl.SSLContext | bool, token: str | None,
                 timeout: float, retries: int, limiter: RateLimiter) -> None:
        headers = {"Accept": "application/json"}
        if token:
            REDACTOR.register(token)
            headers["Authorization"] = f"Bearer {token}"
        super().__init__(name, server, verify=context, timeout=timeout, retries=retries, limiter=limiter, headers=headers)
        self._verify = context

    def items(self, path: str, params: dict[str, Any] | None = None) -> list[JSON]:
        """List a collection, following ``continue`` tokens."""
        collected: list[JSON] = []
        query = {"limit": 500, **(params or {})}
        while True:
            page = self.get(path, query)
            collected.extend(page.get("items", []))
            token = page.get("metadata", {}).get("continue")
            if not token:
                return collected
            query = {**query, "continue": token}

    def anonymous_status(self, path: str) -> int:
        """HTTP status of an unauthenticated GET; proves whether anonymous access is rejected."""
        anonymous_context: ssl.SSLContext | bool = self._verify
        if isinstance(self._verify, ssl.SSLContext):
            # Same trust, but without the client certificate that the main context may carry.
            anonymous_context = ssl.create_default_context()
            for der in self._verify.get_ca_certs(binary_form=True):
                anonymous_context.load_verify_locations(cadata=der)
        with httpx.Client(base_url=self.base_url, verify=anonymous_context, timeout=10, trust_env=False) as client:
            return client.get(path).status_code

    def can_i(self, verb: str, resource: str, group: str = "") -> bool:
        """SelfSubjectAccessReview: asks the API server what this identity may do. Nothing is stored."""
        body = {
            "apiVersion": "authorization.k8s.io/v1", "kind": "SelfSubjectAccessReview",
            "spec": {"resourceAttributes": {"verb": verb, "resource": resource, "group": group}},
        }
        path = "/apis/authorization.k8s.io/v1/selfsubjectaccessreviews"
        response = self._checked(self.request("POST", path, json=body), path)
        return bool(response.json().get("status", {}).get("allowed", False))


def from_kubeconfig_text(name: str, text: str, context: str | None, base: Path, timeout: float,
                         retries: int, limiter: RateLimiter) -> KubernetesSource:
    try:
        doc = yaml.safe_load(text)
        ctx_name = context or doc["current-context"]
        ctx = next(c["context"] for c in doc["contexts"] if c["name"] == ctx_name)
        cluster = next(c["cluster"] for c in doc["clusters"] if c["name"] == ctx["cluster"])
        user = next(u["user"] for u in doc["users"] if u["name"] == ctx["user"])
    except (KeyError, StopIteration, TypeError, yaml.YAMLError) as exc:
        raise ConfigError(
            f"Kubeconfig for {name} is incomplete or the context '{context}' does not exist.",
            "Check contexts with: kubectl config get-contexts --kubeconfig <file>.",
        ) from exc
    if "exec" in user or "auth-provider" in user:
        raise ConfigError(
            f"Kubeconfig for {name} uses an exec or auth-provider plugin, which cannot run in the image.",
            "Provide a kubeconfig with a token or client certificate; docs/RUNBOOK.md step 5 shows how.",
        )
    tls: ssl.SSLContext | bool
    if cluster.get("insecure-skip-tls-verify"):
        tls = False
    else:
        tls = ssl.create_default_context()
        ca = _material(cluster, "certificate-authority", base)
        if ca:
            tls.load_verify_locations(cadata=ca.decode())
    cert, key = _material(user, "client-certificate", base), _material(user, "client-key", base)
    if cert and key:
        if tls is False:
            tls = ssl.create_default_context()
            tls.check_hostname = False
            tls.verify_mode = ssl.CERT_NONE
        # The ssl module only loads key pairs from files; keep them on tmpfs for a moment only.
        with tempfile.TemporaryDirectory() as folder:
            cert_file, key_file = Path(folder, "c.pem"), Path(folder, "k.pem")
            for file, content in ((cert_file, cert), (key_file, key)):
                fd = os.open(file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "wb") as handle:
                    handle.write(content)
            assert isinstance(tls, ssl.SSLContext)
            tls.load_cert_chain(str(cert_file), str(key_file))
    token = user.get("token")
    if not token and user.get("tokenFile"):
        token = Path(user["tokenFile"]).read_text(encoding="utf-8").strip()
    if not token and not (cert and key):
        raise ConfigError(f"Kubeconfig for {name} has no token and no client certificate.",
                          "Export a kubeconfig that contains credentials for the read-only account.")
    return KubernetesSource(name, cluster["server"], tls, token, timeout, retries, limiter)


def from_kubeconfig(name: str, path: Path, context: str | None, timeout: float, retries: int,
                    limiter: RateLimiter) -> KubernetesSource:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"Cannot read kubeconfig {path} for {name}: {exc.strerror}.",
                          "Mount it read-only under /config and make it readable by UID 10001.") from exc
    return from_kubeconfig_text(name, text, context, Path(path).parent, timeout, retries, limiter)


def in_cluster(name: str, timeout: float, retries: int, limiter: RateLimiter) -> KubernetesSource:
    host, port = os.environ.get("KUBERNETES_SERVICE_HOST"), os.environ.get("KUBERNETES_SERVICE_PORT", "443")
    if not host or not (SA_DIR / "token").exists():
        raise ConfigError(f"{name}: in_cluster is set but no service account is mounted.",
                          "Run as the Job in deploy/k8s or give a kubeconfig instead.")
    tls = ssl.create_default_context(cafile=str(SA_DIR / "ca.crt"))
    token = (SA_DIR / "token").read_text(encoding="utf-8").strip()
    return KubernetesSource(name, f"https://{host}:{port}", tls, token, timeout, retries, limiter)


def from_supervisor_secret(name: str, namespace: str, supervisor: Any, timeout: float, retries: int,
                           limiter: RateLimiter) -> KubernetesSource:
    """Read the Cluster API kubeconfig secret ``<cluster>-kubeconfig`` (key ``value``) from the Supervisor.

    Needs 'get secrets' in the vSphere Namespace, which is more than the read-only role; off by default.
    """
    secret = supervisor.get(f"/api/v1/namespaces/{namespace}/secrets/{name}-kubeconfig")
    try:
        text = base64.b64decode(secret["data"]["value"]).decode()
    except (KeyError, ValueError) as exc:
        raise AdapterError(f"Secret {name}-kubeconfig in {namespace} has no 'value' key.",
                           "Provide clusters[].kubeconfig instead.") from exc
    return from_kubeconfig_text(name, text, None, Path("."), timeout, retries, limiter)
