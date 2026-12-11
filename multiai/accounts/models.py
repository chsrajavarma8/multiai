"""Domain model for accounts. Contains metadata only - never secrets."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from multiai.errors import InvalidNameError


class Provider(StrEnum):
    GEMINI = "gemini"
    CLAUDE = "claude"
    CODEX = "codex"

    @property
    def display_name(self) -> str:
        return {
            "gemini": "Google Gemini",
            "claude": "Anthropic Claude",
            "codex": "OpenAI Codex",
        }[self.value]


class AuthType(StrEnum):
    API_KEY = "api-key"
    """Developer API key (Google AI Studio / Claude Console). Stored in the credential store."""

    VERTEX = "vertex"
    """Gemini on Vertex AI via IAM (ADC or a service-account file). No secret stored."""

    CLI_PROFILE = "cli-profile"
    """An isolated config directory for the provider's official CLI (Gemini CLI / Claude Code).
    The official CLI performs and owns the login; MultiAI never reads its tokens."""

    @property
    def stores_secret(self) -> bool:
        return self is AuthType.API_KEY


class AuthStatus(StrEnum):
    UNVERIFIED = "unverified"
    VALID = "valid"
    INVALID = "invalid"
    ERROR = "error"
    MISSING_CREDENTIAL = "missing-credential"
    EXTERNAL = "external"
    """Authentication is managed by an official CLI and cannot be inspected by MultiAI."""


_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$")


def validate_name(name: str) -> str:
    name = name.strip()
    if not _NAME_RE.fullmatch(name):
        raise InvalidNameError(
            f"Invalid account name {name!r}: use 1-63 letters, digits, '.', '_' or '-', "
            "starting with a letter or digit."
        )
    return name


def utcnow() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


@dataclass
class Account:
    id: str
    provider: Provider
    name: str
    auth_type: AuthType
    created_at: datetime = field(default_factory=utcnow)
    updated_at: datetime = field(default_factory=utcnow)
    status: AuthStatus = AuthStatus.UNVERIFIED
    status_detail: str = ""
    last_verified_at: datetime | None = None
    last_used_at: datetime | None = None
    use_count: int = 0
    settings: dict[str, Any] = field(default_factory=dict)
    models: list[str] = field(default_factory=list)
    models_fetched_at: datetime | None = None
    rate_limits: dict[str, str] = field(default_factory=dict)

    @property
    def ref(self) -> str:
        """Fully-qualified reference, e.g. ``claude/work``."""
        return f"{self.provider.value}/{self.name}"

    def to_public_dict(self) -> dict[str, Any]:
        """JSON-safe representation (no secrets - accounts never hold any)."""

        def iso(value: datetime | None) -> str | None:
            return value.isoformat() if value else None

        return {
            "id": self.id,
            "provider": self.provider.value,
            "name": self.name,
            "auth_type": self.auth_type.value,
            "status": self.status.value,
            "status_detail": self.status_detail,
            "created_at": iso(self.created_at),
            "updated_at": iso(self.updated_at),
            "last_verified_at": iso(self.last_verified_at),
            "last_used_at": iso(self.last_used_at),
            "use_count": self.use_count,
            "settings": dict(self.settings),
            "models": list(self.models),
            "models_fetched_at": iso(self.models_fetched_at),
        }
