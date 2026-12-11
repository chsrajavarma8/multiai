import sqlite3

import pytest

from multiai.accounts.models import Account, AuthStatus, AuthType, Provider, validate_name
from multiai.accounts.storage import AccountStore
from multiai.errors import AccountExistsError, InvalidNameError


def make(provider=Provider.CLAUDE, name="work", id_="id1", **kw):
    return Account(id=id_, provider=provider, name=name, auth_type=AuthType.API_KEY, **kw)


@pytest.fixture
def store(tmp_path):
    s = AccountStore(tmp_path / "db.sqlite")
    yield s
    s.close()


def test_add_get_roundtrip(store):
    a = make(settings={"default_model": "m"}, models=["a", "b"], rate_limits={"x": "1"})
    store.add(a)
    b = store.get("id1")
    assert b == a


def test_unique_name_per_provider_case_insensitive(store):
    store.add(make())
    with pytest.raises(AccountExistsError):
        store.add(make(name="WORK", id_="id2"))
    # Same name for another provider is fine.
    store.add(make(provider=Provider.GEMINI, id_="id3"))
    assert len(store.find_by_name("work")) == 2


def test_update_and_delete(store):
    a = make()
    store.add(a)
    a.status = AuthStatus.VALID
    a.name = "renamed"
    store.update(a)
    assert store.get("id1").status is AuthStatus.VALID
    assert store.find(Provider.CLAUDE, "renamed")
    store.delete("id1")
    assert store.get("id1") is None


def test_list_filters_by_provider(store):
    store.add(make(id_="1", name="a"))
    store.add(make(provider=Provider.GEMINI, id_="2", name="b"))
    assert [a.name for a in store.list(Provider.GEMINI)] == ["b"]
    assert store.count() == 2
    assert store.count(Provider.CLAUDE) == 1


def test_state(store):
    assert store.get_state("k") is None
    store.set_state("k", "v")
    store.set_state("k", "v2")
    assert store.get_state("k") == "v2"
    store.set_state("k", None)
    assert store.get_state("k") is None


def test_database_contains_no_secret_columns(tmp_path):
    s = AccountStore(tmp_path / "db.sqlite")
    s.close()
    conn = sqlite3.connect(tmp_path / "db.sqlite")
    cols = {r[1] for r in conn.execute("PRAGMA table_info(accounts)")}
    conn.close()
    assert not cols & {"api_key", "key", "secret", "token", "password"}


def test_newer_schema_rejected(tmp_path):
    path = tmp_path / "db.sqlite"
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA user_version = 99")
    conn.close()
    with pytest.raises(RuntimeError, match="newer"):
        AccountStore(path)


@pytest.mark.parametrize("name", ["a", "work-1", "my.acct_2", "A" * 63])
def test_valid_names(name):
    assert validate_name(name) == name


@pytest.mark.parametrize("name", ["", "-x", "has space", "a/b", "A" * 64, "x;drop"])
def test_invalid_names(name):
    with pytest.raises(InvalidNameError):
        validate_name(name)
