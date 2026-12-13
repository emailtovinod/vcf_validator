"""Network probes made from where the validator runs: DNS, TLS, HTTP and clock comparison."""

from __future__ import annotations

import socket
import ssl
import time
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

import httpx
from cryptography import x509

from ..errors import EndpointError, NotFound
from ..model import JSON

WEAK_CIPHER_MARKERS = ("RC4", "3DES", "DES-CBC", "NULL", "EXPORT", "MD5", "anon")


def cert_days_left(pem_or_der: bytes, now: datetime) -> tuple[int, str, str]:
    """Return (days left, expiry ISO date, subject) for one certificate."""
    cert = (x509.load_pem_x509_certificate(pem_or_der) if pem_or_der.lstrip().startswith(b"-----")
            else x509.load_der_x509_certificate(pem_or_der))
    expiry = cert.not_valid_after_utc
    return (expiry - now).days, expiry.date().isoformat(), cert.subject.rfc4514_string()


class Probes:
    def __init__(self, timeout: float = 10) -> None:
        self._timeout = timeout

    def dns(self, host: str) -> JSON:
        """Forward lookup, then reverse lookup of each address."""
        try:
            addresses = sorted({str(info[4][0]) for info in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)})
        except socket.gaierror as exc:
            return {"addresses": [], "reverse": {}, "error": str(exc)}
        reverse: dict[str, str] = {}
        for address in addresses:
            try:
                reverse[address] = socket.gethostbyaddr(address)[0]
            except (socket.herror, socket.gaierror):
                reverse[address] = ""
        return {"addresses": addresses, "reverse": reverse, "error": ""}

    def _handshake(self, host: str, port: int, context: ssl.SSLContext) -> ssl.SSLSocket:
        raw = socket.create_connection((host, port), timeout=self._timeout)
        try:
            return context.wrap_socket(raw, server_hostname=host)
        except Exception:
            raw.close()
            raise

    def tls(self, host: str, port: int = 443, ca_bundle: Path | None = None) -> JSON:
        """Certificate, trust, negotiated protocol and cipher, and whether TLS 1.0/1.1 are accepted."""
        now = datetime.now(UTC)
        verified, verify_error = True, ""
        try:
            trusted = ssl.create_default_context(cafile=str(ca_bundle) if ca_bundle else None)
            sock = self._handshake(host, port, trusted)
        except ssl.SSLCertVerificationError as exc:
            verified, verify_error = False, exc.verify_message or str(exc)
            untrusted = ssl.create_default_context()
            untrusted.check_hostname = False
            untrusted.verify_mode = ssl.CERT_NONE  # only to read the certificate that failed verification
            try:
                sock = self._handshake(host, port, untrusted)
            except OSError as inner:
                raise EndpointError(f"TLS handshake with {host}:{port} failed: {inner}.") from inner
        except OSError as exc:
            raise EndpointError(f"Cannot open a TLS connection to {host}:{port}: {exc}.",
                                "Check DNS, routing and firewall from the jump host.") from exc
        with sock:
            der = sock.getpeercert(binary_form=True) or b""
            protocol, cipher = sock.version() or "", (sock.cipher() or ("",))[0]
        days, not_after, subject = cert_days_left(der, now)
        return {"verified": verified, "verify_error": verify_error, "days_left": days, "not_after": not_after,
                "subject": subject, "protocol": protocol, "cipher": cipher, "legacy_accepted": self._legacy(host, port)}

    def _legacy(self, host: str, port: int) -> list[str] | None:
        """Offer only TLS 1.0 and 1.1. ``None`` means the local TLS library cannot offer them."""
        accepted: list[str] = []
        for label, version in (("TLSv1", ssl.TLSVersion.TLSv1), ("TLSv1.1", ssl.TLSVersion.TLSv1_1)):
            try:
                context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                context.check_hostname = False
                context.verify_mode = ssl.CERT_NONE
                context.set_ciphers("ALL:@SECLEVEL=0")
                context.minimum_version = version
                context.maximum_version = version
            except (ValueError, ssl.SSLError):
                return None
            try:
                with self._handshake(host, port, context):
                    accepted.append(label)
            except (ssl.SSLError, OSError):
                continue
        return accepted

    def http(self, url: str, ca_bundle: Path | None = None) -> JSON:
        verify: Any = ssl.create_default_context(cafile=str(ca_bundle)) if ca_bundle else True
        started = time.monotonic()
        try:
            with httpx.Client(verify=verify, timeout=self._timeout, trust_env=False) as client:
                response = client.get(url)
        except httpx.HTTPError as exc:
            return {"status": 0, "ms": int((time.monotonic() - started) * 1000), "error": str(exc), "skew_s": None}
        skew = None
        if "date" in response.headers:
            try:
                remote = parsedate_to_datetime(response.headers["date"])
                skew = abs((datetime.now(UTC) - remote).total_seconds())
            except (TypeError, ValueError):
                skew = None
        return {"status": response.status_code, "ms": int((time.monotonic() - started) * 1000), "error": "", "skew_s": skew}


class FixtureProbes:
    """Recorded probe results, keyed ``dns:<host>``, ``tls:<host>:<port>`` and ``http:<url>``."""

    def __init__(self, data: dict[str, Any]) -> None:
        self._data = data

    def _get(self, key: str) -> JSON:
        if key not in self._data:
            raise NotFound(f"probes: no recorded result for {key}.", "Add it to the fixture file.")
        return dict(self._data[key])

    def dns(self, host: str) -> JSON:
        return self._get(f"dns:{host}")

    def tls(self, host: str, port: int = 443, ca_bundle: Path | None = None) -> JSON:
        return self._get(f"tls:{host}:{port}")

    def http(self, url: str, ca_bundle: Path | None = None) -> JSON:
        return self._get(f"http:{url}")
