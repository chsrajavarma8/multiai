"""Secure credential storage.

Backends:

* :class:`KeyringBackend` - the OS credential store via ``keyring``
  (macOS Keychain, Windows Credential Manager, Secret Service/KWallet on Linux).
  This is the default.
* :class:`EncryptedFileBackend` - a local vault encrypted with AES-256-GCM using a
  key derived from a passphrase with scrypt. Each entry is bound to its storage key
  via GCM associated data, so ciphertexts cannot be swapped between accounts.
  Intended for headless Linux/containers where no OS keychain is available.
* :class:`MemoryBackend` - in-process only; used by tests.

Every credential is stored under ``account:<account-id>`` so accounts are
isolated from each other and renames never move secrets.
"""

from __future__ import annotations

import base64
import getpass
import json
import os
import secrets
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Protocol, runtime_checkable

from multiai.errors import CredentialBackendUnavailableError, CredentialError
from multiai.security import Secret

KEYRING_SERVICE = "multiai-manager"


@runtime_checkable
class CredentialBackend(Protocol):
    name: str

    def get(self, key: str) -> str | None: ...

    def set(self, key: str, value: str) -> None: ...

    def delete(self, key: str) -> None: ...

    def describe(self) -> str: ...


# --------------------------------------------------------------------------- keyring
class KeyringBackend:
    name = "keyring"

    def __init__(self, service: str = KEYRING_SERVICE) -> None:
        import keyring  # local import keeps startup fast for --help

        self._keyring = keyring
        self.service = service
        if not self.is_usable():
            raise CredentialBackendUnavailableError(
                "No usable OS keychain was found. On headless Linux install and unlock a "
                "Secret Service provider (e.g. gnome-keyring), or switch to the encrypted "
                "file backend:  multiai init --backend encrypted-file"
            )

    def is_usable(self) -> bool:
        try:
            from keyring.backends import fail

            kr = self._keyring.get_keyring()
            if isinstance(kr, fail.Keyring):
                return False
            try:
                from keyring.backends import null

                if isinstance(kr, null.Keyring):
                    return False
            except ImportError:  # pragma: no cover
                pass
            priority = getattr(kr, "priority", 1)
            return bool(priority is None or priority > 0)
        except Exception:
            return False

    def describe(self) -> str:
        kr = self._keyring.get_keyring()
        return f"OS keychain ({type(kr).__module__.split('.')[-1]}.{type(kr).__name__})"

    def get(self, key: str) -> str | None:
        try:
            return self._keyring.get_password(self.service, key)
        except Exception as exc:
            raise CredentialError(f"Keychain read failed: {type(exc).__name__}") from None

    def set(self, key: str, value: str) -> None:
        try:
            self._keyring.set_password(self.service, key, value)
        except Exception as exc:
            raise CredentialError(f"Keychain write failed: {type(exc).__name__}") from None

    def delete(self, key: str) -> None:
        from keyring.errors import PasswordDeleteError

        try:
            self._keyring.delete_password(self.service, key)
        except PasswordDeleteError:
            pass  # already gone
        except Exception as exc:
            raise CredentialError(f"Keychain delete failed: {type(exc).__name__}") from None


# --------------------------------------------------------------------------- encrypted file
PassphraseProvider = Callable[[bool], str]
"""Called with ``True`` when creating a new vault (should confirm), ``False`` to unlock."""


def default_passphrase_provider(creating: bool) -> str:
    env = os.environ.get("MULTIAI_PASSPHRASE")
    if env:
        return env
    if creating:
        first = getpass.getpass("Create a vault passphrase (min 12 chars): ")
        second = getpass.getpass("Repeat passphrase: ")
        if first != second:
            raise CredentialError("Passphrases do not match.")
        return first
    return getpass.getpass("Vault passphrase: ")


class EncryptedFileBackend:
    name = "encrypted-file"

    _VERSION = 2
    _CHECK_KEY = "__vault_check__"
    _CHECK = "multiai-vault-check"
    # scrypt parameters (~64 MiB memory, within OWASP-recommended range).
    _N, _R, _P = 2**16, 8, 1
    MIN_PASSPHRASE = 12

    def __init__(
        self,
        path: Path,
        passphrase_provider: PassphraseProvider = default_passphrase_provider,
        *,
        scrypt_n: int | None = None,
    ) -> None:
        self.path = Path(path)
        self._provider = passphrase_provider
        self._n = scrypt_n or self._N
        self._aead = None  # lazily unlocked on first use
        self._data: dict | None = None

    def describe(self) -> str:
        return f"Encrypted file vault, AES-256-GCM ({self.path})"

    # -- internals -----------------------------------------------------------------
    def _derive(self, passphrase: str, salt: bytes, n: int):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

        kdf = Scrypt(salt=salt, length=32, n=n, r=self._R, p=self._P)  # 256-bit key
        return AESGCM(kdf.derive(passphrase.encode("utf-8")))

    @staticmethod
    def _encrypt(aead, key: str, plaintext: str) -> str:
        nonce = secrets.token_bytes(12)
        ct = aead.encrypt(nonce, plaintext.encode("utf-8"), key.encode("utf-8"))
        return base64.b64encode(nonce + ct).decode("ascii")

    @staticmethod
    def _decrypt(aead, key: str, token: str) -> str:
        from cryptography.exceptions import InvalidTag

        try:
            raw = base64.b64decode(token)
            return aead.decrypt(raw[:12], raw[12:], key.encode("utf-8")).decode("utf-8")
        except (InvalidTag, ValueError):
            raise CredentialError("Vault entry failed integrity check.") from None

    def _unlock(self) -> None:
        if self._aead is not None:
            return
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                if data.get("version") != self._VERSION or data.get("cipher") != "aes-256-gcm":
                    raise ValueError("unsupported vault format")
                salt = base64.b64decode(data["salt"])
                n = int(data["n"])
                check = data["check"]
            except (OSError, ValueError, KeyError, TypeError) as exc:
                raise CredentialError(
                    f"Credential vault {self.path} is corrupt or unsupported."
                ) from exc
            aead = self._derive(self._provider(False), salt, n)
            try:
                ok = self._decrypt(aead, self._CHECK_KEY, check) == self._CHECK
            except CredentialError:
                ok = False
            if not ok:
                raise CredentialError("Wrong vault passphrase.")
            self._aead, self._data = aead, data
        else:
            passphrase = self._provider(True)
            if len(passphrase) < self.MIN_PASSPHRASE:
                raise CredentialError(
                    f"Vault passphrase must be at least {self.MIN_PASSPHRASE} characters."
                )
            salt = secrets.token_bytes(16)
            aead = self._derive(passphrase, salt, self._n)
            self._aead = aead
            self._data = {
                "version": self._VERSION,
                "cipher": "aes-256-gcm",
                "kdf": "scrypt",
                "n": self._n,
                "r": self._R,
                "p": self._P,
                "salt": base64.b64encode(salt).decode(),
                "check": self._encrypt(aead, self._CHECK_KEY, self._CHECK),
                "entries": {},
            }
            self._flush()

    def _reload_entries(self) -> None:
        """Pick up entries written by other MultiAI processes since we unlocked."""
        assert self._data is not None
        try:
            on_disk = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if on_disk.get("salt") == self._data.get("salt"):  # same vault, same key
            self._data["entries"] = dict(on_disk.get("entries", {}))

    def _flush(self) -> None:
        assert self._data is not None
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Atomic write: temp file in the same directory, then replace.
        fd, tmp = tempfile.mkstemp(prefix=".vault-", dir=str(self.path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(self._data, fh)
            if os.name == "posix":
                os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    # -- API -----------------------------------------------------------------------
    def get(self, key: str) -> str | None:
        self._unlock()
        assert self._data is not None
        self._reload_entries()
        token = self._data["entries"].get(key)
        if token is None:
            return None
        return self._decrypt(self._aead, key, token)

    def set(self, key: str, value: str) -> None:
        if key == self._CHECK_KEY:
            raise CredentialError("Reserved credential key.")
        self._unlock()
        assert self._data is not None
        self._reload_entries()
        self._data["entries"][key] = self._encrypt(self._aead, key, value)
        self._flush()

    def delete(self, key: str) -> None:
        self._unlock()
        assert self._data is not None
        self._reload_entries()
        if self._data["entries"].pop(key, None) is not None:
            self._flush()


# --------------------------------------------------------------------------- memory
class MemoryBackend:
    """Non-persistent backend for tests."""

    name = "memory"

    def __init__(self) -> None:
        self._items: dict[str, str] = {}

    def describe(self) -> str:
        return "In-memory (not persistent)"

    def get(self, key: str) -> str | None:
        return self._items.get(key)

    def set(self, key: str, value: str) -> None:
        self._items[key] = value

    def delete(self, key: str) -> None:
        self._items.pop(key, None)


# --------------------------------------------------------------------------- facade
class CredentialManager:
    """Account-scoped facade over a backend."""

    def __init__(self, backend: CredentialBackend) -> None:
        self.backend = backend

    @staticmethod
    def _key(account_id: str) -> str:
        if not account_id or ":" in account_id:
            raise CredentialError("Invalid account id for credential lookup.")
        return f"account:{account_id}"

    def store(self, account_id: str, secret: Secret) -> None:
        if not secret:
            raise CredentialError("Refusing to store an empty credential.")
        self.backend.set(self._key(account_id), secret.reveal())

    def load(self, account_id: str) -> Secret | None:
        value = self.backend.get(self._key(account_id))
        return Secret(value) if value else None

    def delete(self, account_id: str) -> None:
        self.backend.delete(self._key(account_id))

    def has(self, account_id: str) -> bool:
        return self.load(account_id) is not None

    def describe(self) -> str:
        return self.backend.describe()


def build_backend(
    choice: str,
    vault_path: Path,
    passphrase_provider: PassphraseProvider = default_passphrase_provider,
) -> CredentialBackend:
    """Create the configured backend. ``auto`` prefers the OS keychain."""
    if choice == "keyring":
        return KeyringBackend()
    if choice == "encrypted-file":
        return EncryptedFileBackend(vault_path, passphrase_provider)
    if choice == "auto":
        try:
            return KeyringBackend()
        except CredentialBackendUnavailableError:
            if vault_path.exists():
                return EncryptedFileBackend(vault_path, passphrase_provider)
            raise
    raise CredentialError(f"Unknown credential backend {choice!r}")
