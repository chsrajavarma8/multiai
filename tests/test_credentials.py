import json

import keyring
import pytest
from keyring.backend import KeyringBackend as KRBase

from multiai.auth.credential_manager import (
    CredentialManager,
    EncryptedFileBackend,
    KeyringBackend,
    MemoryBackend,
    build_backend,
)
from multiai.errors import CredentialBackendUnavailableError, CredentialError
from multiai.security import Secret

PASS = "correct horse battery staple"
FAST_N = 2**10  # keep tests quick; production uses 2**16


def vault(path, passphrase=PASS):
    return EncryptedFileBackend(path, lambda creating: passphrase, scrypt_n=FAST_N)


# ----------------------------------------------------------------------------- manager
def test_manager_isolates_accounts():
    cm = CredentialManager(MemoryBackend())
    cm.store("a1", Secret("secret-one-xxxxxxxx"))
    cm.store("a2", Secret("secret-two-xxxxxxxx"))
    assert cm.load("a1").reveal() == "secret-one-xxxxxxxx"
    assert cm.load("a2").reveal() == "secret-two-xxxxxxxx"
    cm.delete("a1")
    assert cm.load("a1") is None
    assert cm.has("a2")


def test_manager_rejects_empty_and_bad_ids():
    cm = CredentialManager(MemoryBackend())
    with pytest.raises(CredentialError):
        cm.store("a1", Secret(""))
    with pytest.raises(CredentialError):
        cm.store("bad:id", Secret("x" * 20))


# ----------------------------------------------------------------------------- vault
def test_vault_roundtrip_and_persistence(tmp_path):
    path = tmp_path / "v.vault"
    v = vault(path)
    v.set("account:1", "sk-ant-api03-topsecret")
    assert v.get("account:1") == "sk-ant-api03-topsecret"
    # New instance (new process) can read it back with the passphrase.
    assert vault(path).get("account:1") == "sk-ant-api03-topsecret"
    raw = path.read_text()
    assert "topsecret" not in raw
    data = json.loads(raw)
    assert data["cipher"] == "aes-256-gcm"
    assert data["kdf"] == "scrypt"


def test_vault_wrong_passphrase(tmp_path):
    path = tmp_path / "v.vault"
    vault(path).set("account:1", "value")
    with pytest.raises(CredentialError, match="Wrong vault passphrase"):
        vault(path, "not the right passphrase").get("account:1")


def test_vault_short_passphrase_rejected(tmp_path):
    with pytest.raises(CredentialError, match="at least"):
        vault(tmp_path / "v.vault", "short").set("account:1", "x")


def test_vault_detects_tampering(tmp_path):
    path = tmp_path / "v.vault"
    vault(path).set("account:1", "value")
    data = json.loads(path.read_text())
    token = data["entries"]["account:1"]
    data["entries"]["account:1"] = token[:-4] + ("AAAA" if token[-4:] != "AAAA" else "BBBB")
    path.write_text(json.dumps(data))
    with pytest.raises(CredentialError, match="integrity"):
        vault(path).get("account:1")


def test_vault_entries_cannot_be_swapped_between_accounts(tmp_path):
    path = tmp_path / "v.vault"
    v = vault(path)
    v.set("account:1", "key-one")
    v.set("account:2", "key-two")
    data = json.loads(path.read_text())
    data["entries"]["account:1"], data["entries"]["account:2"] = (
        data["entries"]["account:2"],
        data["entries"]["account:1"],
    )
    path.write_text(json.dumps(data))
    with pytest.raises(CredentialError):
        vault(path).get("account:1")


def test_vault_delete(tmp_path):
    v = vault(tmp_path / "v.vault")
    v.set("account:1", "x")
    v.delete("account:1")
    v.delete("account:1")  # idempotent
    assert v.get("account:1") is None


def test_vault_corrupt_file(tmp_path):
    path = tmp_path / "v.vault"
    path.write_text("not json")
    with pytest.raises(CredentialError, match="corrupt"):
        vault(path).get("x")


# ----------------------------------------------------------------------------- keyring
class InMemoryKeyring(KRBase):
    priority = 1

    def __init__(self):
        super().__init__()
        self.items = {}

    def get_password(self, service, username):
        return self.items.get((service, username))

    def set_password(self, service, username, password):
        self.items[(service, username)] = password

    def delete_password(self, service, username):
        from keyring.errors import PasswordDeleteError

        if (service, username) not in self.items:
            raise PasswordDeleteError("missing")
        del self.items[(service, username)]


@pytest.fixture
def fake_keyring():
    original = keyring.get_keyring()
    kr = InMemoryKeyring()
    keyring.set_keyring(kr)
    yield kr
    keyring.set_keyring(original)


def test_keyring_backend(fake_keyring):
    kb = KeyringBackend()
    kb.set("account:1", "value")
    assert fake_keyring.items[("multiai-manager", "account:1")] == "value"
    assert kb.get("account:1") == "value"
    kb.delete("account:1")
    kb.delete("account:1")  # missing is fine
    assert kb.get("account:1") is None


def test_keyring_unavailable_raises():
    from keyring.backends import fail

    original = keyring.get_keyring()
    keyring.set_keyring(fail.Keyring())
    try:
        with pytest.raises(CredentialBackendUnavailableError):
            KeyringBackend()
    finally:
        keyring.set_keyring(original)


def test_build_backend_auto_falls_back_to_existing_vault(tmp_path):
    from keyring.backends import fail

    original = keyring.get_keyring()
    keyring.set_keyring(fail.Keyring())
    try:
        path = tmp_path / "v.vault"
        with pytest.raises(CredentialBackendUnavailableError):
            build_backend("auto", path)
        vault(path).set("account:1", "x")
        backend = build_backend("auto", path, lambda c: PASS)
        assert isinstance(backend, EncryptedFileBackend)
    finally:
        keyring.set_keyring(original)


def test_build_backend_unknown(tmp_path):
    with pytest.raises(CredentialError):
        build_backend("plaintext", tmp_path / "v")
