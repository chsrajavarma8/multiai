"""Provider abstraction.

A provider knows how to:

* describe the officially supported authentication methods,
* verify a credential against the provider's official API,
* list the models the credential can access,
* build environment variables for launching official tools/SDKs with an account.

Providers receive secrets as :class:`~multiai.security.Secret` and must only
``reveal()`` them when building an HTTP header or a child-process environment.
"""

from __future__ import annotations

import shutil
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from multiai.accounts.models import Account, AuthStatus, AuthType, Provider
from multiai.errors import UnsupportedOperationError
from multiai.security import Secret, redact


@dataclass
class ModelInfo:
    id: str
    display_name: str = ""


@dataclass
class VerifyResult:
    status: AuthStatus
    detail: str = ""
    models: list[ModelInfo] = field(default_factory=list)
    rate_limits: dict[str, str] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.status in (AuthStatus.VALID, AuthStatus.EXTERNAL)


@dataclass(frozen=True)
class AuthMethodInfo:
    auth_type: AuthType
    title: str
    summary: str
    multi_account: str
    how_to_obtain: str


@dataclass(frozen=True)
class SettingSpec:
    key: str
    description: str
    auth_types: tuple[AuthType, ...] = ()  # empty = all
    kind: type = str

    def applies_to(self, auth_type: AuthType) -> bool:
        return not self.auth_types or auth_type in self.auth_types


COMMON_SETTINGS: tuple[SettingSpec, ...] = (
    SettingSpec("default_model", "Model id used when launching tools with this account"),
    SettingSpec("description", "Free-text note shown in the dashboard"),
)


class BaseProvider(ABC):
    provider: Provider
    api_key_env_var: str
    cli_binary: str
    cli_home_env_var: str
    model_env_var: str
    console_url: str
    usage_url: str
    auth_methods: tuple[AuthMethodInfo, ...]
    extra_settings: tuple[SettingSpec, ...] = ()
    cli_login_args: tuple[str, ...] = ()
    """Arguments that start the official CLI's sign-in (e.g. ``codex login``)."""
    cli_login_markers: tuple[str, ...] = ()
    """Files the official CLI creates in its profile after a successful sign-in.
    MultiAI only checks that they exist; it never opens them."""

    def __init__(self, timeout: float = 15.0) -> None:
        self.timeout = timeout

    # -- metadata ------------------------------------------------------------------
    @property
    def supported_auth_types(self) -> tuple[AuthType, ...]:
        return tuple(m.auth_type for m in self.auth_methods)

    def auth_method(self, auth_type: AuthType) -> AuthMethodInfo:
        for method in self.auth_methods:
            if method.auth_type is auth_type:
                return method
        raise UnsupportedOperationError(
            f"{self.provider.display_name} does not support auth type {auth_type.value!r}. "
            f"Supported: {', '.join(t.value for t in self.supported_auth_types)}"
        )

    def setting_specs(self, auth_type: AuthType) -> list[SettingSpec]:
        return [s for s in (*COMMON_SETTINGS, *self.extra_settings) if s.applies_to(auth_type)]

    def required_settings(self, auth_type: AuthType) -> list[str]:
        return []

    def key_format_error(self, key: str) -> str | None:
        """Return a reason to *refuse* this credential (e.g. a subscription OAuth token)."""
        return None

    def key_format_warning(self, key: str) -> str | None:
        """Return a human-readable warning if *key* does not look like this provider's key."""
        return None

    # -- operations ----------------------------------------------------------------
    def verify(
        self, account: Account, secret: Secret | None, client: httpx.Client, profile_dir: Path
    ) -> VerifyResult:
        if account.auth_type is AuthType.CLI_PROFILE:
            return self._verify_cli_profile(profile_dir)
        if account.auth_type is AuthType.API_KEY:
            if secret is None:
                return VerifyResult(
                    AuthStatus.MISSING_CREDENTIAL,
                    "No API key found in the credential store. Run: multiai account update-key",
                )
            return self._verify_api_key(account, secret, client)
        return self._verify_other(account, client)

    def list_models(
        self, account: Account, secret: Secret | None, client: httpx.Client
    ) -> list[ModelInfo]:
        if account.auth_type is AuthType.API_KEY:
            if secret is None:
                raise UnsupportedOperationError("No API key stored for this account.")
            return self._list_models_api_key(account, secret, client)
        if account.auth_type is AuthType.CLI_PROFILE:
            raise UnsupportedOperationError(
                f"Model listing is not available for '{AuthType.CLI_PROFILE.value}' accounts: "
                f"authentication is owned by the official '{self.cli_binary}' CLI."
            )
        return self._list_models_other(account, client)

    def build_env(
        self, account: Account, secret: Secret | None, profile_dir: Path
    ) -> dict[str, str]:
        env: dict[str, str] = {}
        if account.auth_type is AuthType.API_KEY:
            if secret is None:
                raise UnsupportedOperationError(
                    f"Account {account.ref} has no stored API key. "
                    "Run: multiai account update-key " + account.name
                )
            env[self.api_key_env_var] = secret.reveal()
        elif account.auth_type is AuthType.CLI_PROFILE:
            profile_dir.mkdir(parents=True, exist_ok=True)
            env[self.cli_home_env_var] = str(profile_dir)
        model = account.settings.get("default_model")
        if model:
            env[self.model_env_var] = str(model)
        env.update(self._extra_env(account))
        return env

    def env_var_names(self, account: Account) -> list[str]:
        """Names (not values) of the variables :meth:`build_env` may set."""
        names = []
        if account.auth_type is AuthType.API_KEY:
            names.append(self.api_key_env_var)
        elif account.auth_type is AuthType.CLI_PROFILE:
            names.append(self.cli_home_env_var)
        if account.settings.get("default_model"):
            names.append(self.model_env_var)
        names.extend(self._extra_env(account).keys())
        return names

    # -- hooks for subclasses ------------------------------------------------------
    @abstractmethod
    def _verify_api_key(
        self, account: Account, secret: Secret, client: httpx.Client
    ) -> VerifyResult: ...

    @abstractmethod
    def _list_models_api_key(
        self, account: Account, secret: Secret, client: httpx.Client
    ) -> list[ModelInfo]: ...

    def _verify_other(self, account: Account, client: httpx.Client) -> VerifyResult:
        raise UnsupportedOperationError(f"Auth type {account.auth_type.value} not supported.")

    def _list_models_other(self, account: Account, client: httpx.Client) -> list[ModelInfo]:
        raise UnsupportedOperationError(f"Auth type {account.auth_type.value} not supported.")

    def _extra_env(self, account: Account) -> dict[str, str]:
        return {}

    def _verify_cli_profile(self, profile_dir: Path) -> VerifyResult:
        if not shutil.which(self.cli_binary):
            return VerifyResult(
                AuthStatus.ERROR,
                f"'{self.cli_binary}' is not installed or not on PATH - install the official CLI",
            )
        if any((profile_dir / marker).is_file() for marker in self.cli_login_markers):
            return VerifyResult(
                AuthStatus.VALID, f"signed in with the official {self.cli_binary} CLI"
            )
        if profile_dir.is_dir() and any(profile_dir.iterdir()):
            # e.g. macOS keeps the login in the Keychain, so there is no file to see.
            return VerifyResult(
                AuthStatus.EXTERNAL,
                f"profile set up; sign-in is managed by {self.cli_binary} "
                "and can't be checked here",
            )
        return VerifyResult(
            AuthStatus.MISSING_CREDENTIAL, "not signed in yet - run: multiai account login <name>"
        )

    # -- shared HTTP helpers -------------------------------------------------------
    @staticmethod
    def _http_error_detail(response: httpx.Response, secret: Secret | None) -> str:
        """Extract a short, redacted error message from a provider error response."""
        message = ""
        try:
            body = response.json()
            err = body.get("error", body)
            if isinstance(err, dict):
                message = str(err.get("message") or err.get("status") or err.get("type") or "")
            else:
                message = str(err)
        except ValueError:
            message = response.text[:200]
        message = " ".join(message.split())[:300]
        return redact(
            f"HTTP {response.status_code}: {message}".strip(": "),
            [secret.reveal() if secret else None],
        )

    @staticmethod
    def _network_error_detail(exc: httpx.HTTPError, secret: Secret | None) -> str:
        return redact(
            f"Network error contacting provider: {type(exc).__name__}",
            [secret.reveal() if secret else None],
        )
