"""Account manager: the application service layer used by the CLI and dashboard.

Active vs default accounts
--------------------------
* The **default** account for a provider is a persistent preference.
* The **active** account is what commands use right now. Resolution order:

  1. this terminal's choice - the ``MULTIAI_<PROVIDER>_ACCOUNT`` environment
     variable, set by ``multiai use`` (shell integration) or ``multiai open``,
  2. the global choice made with ``account switch`` (all terminals),
  3. the provider's default account.

  Because (1) lives in each terminal's own environment, different terminals can
  use different accounts at the same time without affecting each other.
"""

from __future__ import annotations

import os
import shutil
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from multiai.accounts.models import Account, AuthStatus, AuthType, Provider, utcnow, validate_name
from multiai.accounts.storage import AccountStore
from multiai.auth.credential_manager import CredentialManager
from multiai.errors import (
    AccountNotFoundError,
    AmbiguousAccountError,
    AuthenticationFailedError,
    ConfigError,
    UnsupportedOperationError,
)
from multiai.providers.base import BaseProvider, ModelInfo, VerifyResult
from multiai.security import Secret

HttpClientFactory = Callable[[], httpx.Client]


def _default_http_client() -> httpx.Client:
    from multiai import __version__

    return httpx.Client(
        headers={"user-agent": f"multiai-manager/{__version__}"},
        follow_redirects=False,
    )


@dataclass
class AddResult:
    account: Account
    verification: VerifyResult | None
    warning: str | None = None


class AccountManager:
    def __init__(
        self,
        store: AccountStore,
        credentials: CredentialManager,
        providers: dict[Provider, BaseProvider],
        profiles_root: Path,
        http_client_factory: HttpClientFactory = _default_http_client,
        environ: dict[str, str] | None = None,
    ) -> None:
        self.store = store
        self.credentials = credentials
        self.providers = providers
        self.profiles_root = Path(profiles_root)
        self._http_factory = http_client_factory
        self._environ = environ if environ is not None else os.environ

    # ------------------------------------------------------------------ helpers
    def provider(self, provider: Provider) -> BaseProvider:
        return self.providers[provider]

    def profile_dir(self, account: Account) -> Path:
        # Keyed by immutable id so renames don't orphan the CLI login.
        return self.profiles_root / account.provider.value / account.id

    def _next_name(self, provider: Provider) -> str:
        n = self.store.count(provider) + 1
        while self.store.find(provider, f"account-{n}"):
            n += 1
        return f"account-{n}"

    @staticmethod
    def _state_key(kind: str, provider: Provider) -> str:
        return f"{kind}:{provider.value}"

    # ------------------------------------------------------------------ lookup
    def list_accounts(self, provider: Provider | None = None) -> list[Account]:
        return self.store.list(provider)

    def resolve(self, name: str, provider: Provider | None = None) -> Account:
        """Find an account by name, by ``provider/name`` or by id."""
        if provider is None and "/" in name:
            prefix, _, rest = name.partition("/")
            try:
                provider, name = Provider(prefix.lower()), rest
            except ValueError:
                pass
        if provider is not None:
            account = self.store.find(provider, name)
            if account:
                return account
            raise AccountNotFoundError(f"No {provider.value} account named {name!r}.")
        matches = self.store.find_by_name(name)
        if not matches:
            by_id = self.store.get(name)
            if by_id:
                return by_id
            raise AccountNotFoundError(f"No account named {name!r}. See: multiai account list")
        if len(matches) > 1:
            refs = ", ".join(a.ref for a in matches)
            raise AmbiguousAccountError(
                f"{name!r} matches several accounts ({refs}). "
                "Use --provider or the provider/name form."
            )
        return matches[0]

    def default_account(self, provider: Provider) -> Account | None:
        account_id = self.store.get_state(self._state_key("default", provider))
        return self.store.get(account_id) if account_id else None

    @staticmethod
    def terminal_var(provider: Provider) -> str:
        """Environment variable that pins *provider*'s account for one terminal."""
        return f"MULTIAI_{provider.value.upper()}_ACCOUNT"

    def terminal_account_name(self, provider: Provider) -> str | None:
        return self._environ.get(self.terminal_var(provider)) or None

    def active_account(self, provider: Provider, *, strict: bool = True) -> Account | None:
        """The account commands should use in *this* terminal.

        With ``strict=False`` a terminal override that names a deleted account is
        ignored (used by read-only views so they keep working).
        """
        override = self.terminal_account_name(provider)
        if override:
            try:
                return self.resolve(override, provider)
            except AccountNotFoundError:
                if strict:
                    raise AccountNotFoundError(
                        f"This terminal is set to {provider.value} account {override!r} "
                        f"({self.terminal_var(provider)}), which no longer exists. "
                        f"Run: multiai unuse {provider.value}"
                    ) from None
        account_id = self.store.get_state(self._state_key("active", provider))
        if account_id:
            account = self.store.get(account_id)
            if account:
                return account
        return self.default_account(provider)

    def active_source(self, provider: Provider) -> str:
        """Where the active account comes from: ``terminal``, ``global`` or ``default``."""
        if self.terminal_account_name(provider):
            return "terminal"
        if self.store.get_state(self._state_key("active", provider)):
            return "global"
        return "default"

    # ------------------------------------------------------------------ mutations
    def add_account(
        self,
        provider: Provider,
        auth_type: AuthType,
        *,
        name: str | None = None,
        secret: Secret | None = None,
        settings: dict[str, Any] | None = None,
        verify: bool = True,
        make_default: bool = False,
    ) -> AddResult:
        impl = self.provider(provider)
        impl.auth_method(auth_type)  # raises if unsupported
        name = validate_name(name) if name else self._next_name(provider)
        settings = self._validate_settings(impl, auth_type, settings or {})

        missing = [k for k in impl.required_settings(auth_type) if not settings.get(k)]
        if missing:
            raise ConfigError(
                f"{auth_type.value} accounts require: {', '.join(missing)} "
                f"(pass with --set KEY=VALUE)"
            )
        if auth_type.stores_secret and not secret:
            raise ConfigError("An API key is required for api-key accounts.")
        if not auth_type.stores_secret and secret:
            raise ConfigError(f"{auth_type.value} accounts do not take an API key.")

        if secret and (error := impl.key_format_error(secret.reveal())):
            raise ConfigError(error)
        warning = impl.key_format_warning(secret.reveal()) if secret else None
        account = Account(
            id=uuid.uuid4().hex,
            provider=provider,
            name=name,
            auth_type=auth_type,
            settings=settings,
        )
        if auth_type is AuthType.CLI_PROFILE:
            account.status = AuthStatus.EXTERNAL

        verification: VerifyResult | None = None
        if verify:
            verification = self._run_verify(account, secret)
            self._apply_verification(account, verification)
            if account.status is AuthStatus.INVALID:
                raise AuthenticationFailedError(
                    f"{provider.display_name} rejected the credential: {verification.detail}"
                )

        # Insert metadata, then the secret; roll back metadata if the secret write fails.
        self.store.add(account)
        if secret:
            try:
                self.credentials.store(account.id, secret)
            except Exception:
                self.store.delete(account.id)
                raise

        if make_default or self.default_account(provider) is None:
            self.store.set_state(self._state_key("default", provider), account.id)
        return AddResult(account, verification, warning)

    def switch(self, provider: Provider, name: str) -> Account:
        account = self.resolve(name, provider)
        self.store.set_state(self._state_key("active", provider), account.id)
        return account

    def set_default(self, account: Account) -> None:
        self.store.set_state(self._state_key("default", account.provider), account.id)

    def rename(self, account: Account, new_name: str) -> Account:
        account.name = validate_name(new_name)
        account.updated_at = utcnow()
        self.store.update(account)
        return account

    def remove(self, account: Account, *, delete_profile: bool = True) -> None:
        self.credentials.delete(account.id)
        self.store.delete(account.id)
        profile = self.profile_dir(account)
        if delete_profile and profile.exists():
            shutil.rmtree(profile, ignore_errors=True)
        for kind in ("default", "active"):
            key = self._state_key(kind, account.provider)
            if self.store.get_state(key) == account.id:
                self.store.set_state(key, None)
        if self.default_account(account.provider) is None:
            remaining = self.store.list(account.provider)
            if remaining:
                self.set_default(remaining[0])

    def update_secret(self, account: Account, secret: Secret, *, verify: bool = True) -> AddResult:
        if not account.auth_type.stores_secret:
            raise UnsupportedOperationError(f"{account.auth_type.value} accounts have no API key.")
        impl = self.provider(account.provider)
        if error := impl.key_format_error(secret.reveal()):
            raise ConfigError(error)
        warning = impl.key_format_warning(secret.reveal())
        verification = None
        if verify:
            verification = self._run_verify(account, secret)
            if verification.status is AuthStatus.INVALID:
                raise AuthenticationFailedError(
                    f"The provider rejected the new key: {verification.detail}"
                )
        self.credentials.store(account.id, secret)
        if verification:
            self._apply_verification(account, verification)
        else:
            account.status, account.status_detail = AuthStatus.UNVERIFIED, "Key updated"
        account.updated_at = utcnow()
        self.store.update(account)
        return AddResult(account, verification, warning)

    def set_setting(self, account: Account, key: str, value: str) -> Account:
        impl = self.provider(account.provider)
        account.settings.update(self._validate_settings(impl, account.auth_type, {key: value}))
        account.updated_at = utcnow()
        self.store.update(account)
        return account

    def unset_setting(self, account: Account, key: str) -> Account:
        impl = self.provider(account.provider)
        if key in impl.required_settings(account.auth_type):
            raise ConfigError(f"{key!r} is required for {account.auth_type.value} accounts.")
        if key not in account.settings:
            raise ConfigError(f"{key!r} is not set on {account.ref}.")
        del account.settings[key]
        account.updated_at = utcnow()
        self.store.update(account)
        return account

    @staticmethod
    def _validate_settings(
        impl: BaseProvider, auth_type: AuthType, settings: dict[str, Any]
    ) -> dict[str, Any]:
        allowed = {s.key: s for s in impl.setting_specs(auth_type)}
        clean: dict[str, Any] = {}
        for key, value in settings.items():
            if key not in allowed:
                raise ConfigError(
                    f"Unknown setting {key!r} for {impl.provider.value} {auth_type.value} "
                    "accounts. "
                    f"Allowed: {', '.join(sorted(allowed))}"
                )
            text = str(value).strip()
            if len(text) > 500:
                raise ConfigError(f"Value for {key!r} is too long.")
            clean[key] = text
        return clean

    # ------------------------------------------------------------------ provider ops
    def _run_verify(self, account: Account, secret: Secret | None) -> VerifyResult:
        impl = self.provider(account.provider)
        with self._http_factory() as client:
            return impl.verify(account, secret, client, self.profile_dir(account))

    @staticmethod
    def _apply_verification(account: Account, result: VerifyResult) -> None:
        account.status = result.status
        account.status_detail = result.detail
        account.last_verified_at = utcnow()
        if result.models:
            account.models = sorted({m.id for m in result.models})
            account.models_fetched_at = utcnow()
        if result.rate_limits:
            account.rate_limits = dict(result.rate_limits)

    def verify(self, account: Account) -> VerifyResult:
        secret = self.credentials.load(account.id) if account.auth_type.stores_secret else None
        result = self._run_verify(account, secret)
        self._apply_verification(account, result)
        self.store.update(account)
        return result

    def list_models(self, account: Account) -> list[ModelInfo]:
        impl = self.provider(account.provider)
        secret = self.credentials.load(account.id) if account.auth_type.stores_secret else None
        with self._http_factory() as client:
            models = impl.list_models(account, secret, client)
        account.models = sorted({m.id for m in models})
        account.models_fetched_at = utcnow()
        self.store.update(account)
        return models

    def has_credential(self, account: Account) -> bool:
        if not account.auth_type.stores_secret:
            return True
        return self.credentials.has(account.id)

    def build_env(self, accounts: list[Account]) -> dict[str, str]:
        """Environment variables that make official tools/SDKs use *accounts*."""
        env: dict[str, str] = {}
        for account in accounts:
            impl = self.provider(account.provider)
            secret = self.credentials.load(account.id) if account.auth_type.stores_secret else None
            env.update(impl.build_env(account, secret, self.profile_dir(account)))
        return env

    def scrub_vars(self) -> tuple[str, ...]:
        """Variables removed from the parent env before launching a child process."""
        names: set[str] = set()
        for impl in self.providers.values():
            names.update({impl.api_key_env_var, impl.cli_home_env_var, impl.model_env_var})
        names.update(
            {
                "GOOGLE_API_KEY",
                "GOOGLE_GENAI_USE_VERTEXAI",
                "GOOGLE_APPLICATION_CREDENTIALS",
                "GOOGLE_CLOUD_PROJECT",
                "GOOGLE_CLOUD_LOCATION",
                "ANTHROPIC_AUTH_TOKEN",
                "MULTIAI_PASSPHRASE",
            }
        )
        return tuple(sorted(names))

    def record_use(self, accounts: list[Account]) -> None:
        for account in accounts:
            account.use_count += 1
            account.last_used_at = utcnow()
            self.store.update(account)
