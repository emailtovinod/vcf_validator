"""Exception hierarchy and exit codes.

Every failure the operator can act on carries a ``hint`` that says what to do next.
"""

from __future__ import annotations

EXIT_GO = 0
EXIT_CONDITIONS = 10
EXIT_NO_GO = 20
EXIT_ERROR = 30


class ValidatorError(Exception):
    """Base class. ``code`` is a stable identifier used in logs and TROUBLESHOOTING.md."""

    code = "VKS-E000"

    def __init__(self, message: str, hint: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint

    def __str__(self) -> str:
        return f"[{self.code}] {self.message}" + (f" Hint: {self.hint}" if self.hint else "")


class ConfigError(ValidatorError):
    """The configuration, a policy file or a data file is missing or invalid."""

    code = "VKS-E100"


class SecretError(ConfigError):
    """A credential could not be read from its environment variable or file."""

    code = "VKS-E110"


class EndpointError(ValidatorError):
    """An endpoint could not be reached (DNS, TCP, TLS or timeout)."""

    code = "VKS-E200"


class AuthError(ValidatorError):
    """The endpoint rejected the credentials or the role lacks a permission."""

    code = "VKS-E210"


class AdapterError(ValidatorError):
    """The endpoint answered, but not with what the check needs."""

    code = "VKS-E220"


class NotFound(AdapterError):
    """The requested API object or path does not exist on this endpoint."""

    code = "VKS-E221"


class CheckTimeout(ValidatorError):
    """A check exceeded its timeout or the run exceeded its time budget."""

    code = "VKS-E300"


class SkipCheck(Exception):
    """Raised by a check to report SKIP with a reason."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason
