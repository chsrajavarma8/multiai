"""Helpers that keep secrets out of terminal output, logs and exception messages."""

from __future__ import annotations

import re
from collections.abc import Iterable

# Patterns for credentials we know about. Used as a last line of defence when
# rendering text that came from a third party (e.g. an HTTP error body).
_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"sk-ant-[A-Za-z0-9_\-]{8,}"),  # Anthropic keys
    re.compile(r"sk-(?:proj-|svcacct-|admin-)?[A-Za-z0-9_\-]{20,}"),  # OpenAI keys
    re.compile(r"AIza[0-9A-Za-z_\-]{20,}"),  # Google API keys
    re.compile(r"ya29\.[0-9A-Za-z_\-\.]{10,}"),  # Google OAuth access tokens
)


def mask_secret(secret: str | None, visible: int = 4) -> str:
    """Return a display-safe fingerprint of a secret, e.g. ``****wxyz``.

    Short secrets are fully masked so the visible part never reveals a
    meaningful share of the value.
    """
    if not secret:
        return "(none)"
    if len(secret) < visible * 4:
        return "****"
    return "****" + secret[-visible:]


def redact(text: str, secrets: Iterable[str | None] = ()) -> str:
    """Remove the given secrets and anything that looks like a known key from *text*."""
    for secret in secrets:
        if secret and len(secret) >= 4:
            text = text.replace(secret, mask_secret(secret))
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub("****", text)
    return text


class Secret:
    """Wraps a secret string so it cannot be printed or logged by accident."""

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        if not isinstance(value, str):
            raise TypeError("Secret value must be a string")
        self._value = value

    def reveal(self) -> str:
        """Return the raw value. Only call this at the point of use (HTTP header / child env)."""
        return self._value

    @property
    def fingerprint(self) -> str:
        return mask_secret(self._value)

    def __repr__(self) -> str:
        return f"Secret({self.fingerprint})"

    __str__ = __repr__

    def __format__(self, spec: str) -> str:
        return repr(self)

    def __bool__(self) -> bool:
        return bool(self._value)

    def __eq__(self, other: object) -> bool:
        if isinstance(other, Secret):
            return self._value == other._value
        return NotImplemented

    def __hash__(self) -> int:
        return hash(self._value)

    def __reduce__(self):  # pragma: no cover - defensive
        raise TypeError("Secrets cannot be pickled")
