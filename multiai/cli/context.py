"""Lazy construction of the application services for CLI commands."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from functools import cached_property

from multiai.accounts.manager import AccountManager, HttpClientFactory, _default_http_client
from multiai.accounts.storage import AccountStore
from multiai.auth.credential_manager import (
    CredentialBackend,
    CredentialManager,
    PassphraseProvider,
    build_backend,
    default_passphrase_provider,
)
from multiai.config.settings import Settings, load_settings
from multiai.providers import build_providers


@dataclass
class AppContext:
    settings: Settings = field(default_factory=load_settings)
    http_client_factory: HttpClientFactory = _default_http_client
    passphrase_provider: PassphraseProvider = default_passphrase_provider
    backend_factory: Callable[[Settings], CredentialBackend] | None = None

    @cached_property
    def store(self) -> AccountStore:
        self.settings.paths.ensure()
        return AccountStore(self.settings.paths.database)

    @cached_property
    def backend(self) -> CredentialBackend:
        if self.backend_factory:
            return self.backend_factory(self.settings)
        return build_backend(
            self.settings.credential_backend, self.settings.paths.vault, self.passphrase_provider
        )

    @cached_property
    def credentials(self) -> CredentialManager:
        return CredentialManager(self.backend)

    @cached_property
    def manager(self) -> AccountManager:
        return AccountManager(
            store=self.store,
            credentials=self.credentials,
            providers=build_providers(self.settings.http_timeout),
            profiles_root=self.settings.paths.profiles_dir,
            http_client_factory=self.http_client_factory,
        )

    def close(self) -> None:
        if "store" in self.__dict__:
            self.store.close()


# Tests replace this factory to inject fakes (HTTP transport, in-memory backend).
_context_factory: Callable[[], AppContext] = AppContext


def set_context_factory(factory: Callable[[], AppContext]) -> None:
    global _context_factory
    _context_factory = factory


def reset_context_factory() -> None:
    set_context_factory(AppContext)


def new_context() -> AppContext:
    return _context_factory()
