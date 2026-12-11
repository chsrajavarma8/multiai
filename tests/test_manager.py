import pytest

from multiai.accounts.models import AuthStatus, AuthType, Provider
from multiai.errors import (
    AccountExistsError,
    AccountNotFoundError,
    AmbiguousAccountError,
    AuthenticationFailedError,
    ConfigError,
    CredentialError,
    UnsupportedOperationError,
)
from multiai.security import Secret
from tests.conftest import (
    INVALID_KEY_CLAUDE,
    VALID_CLAUDE_KEY,
    VALID_CLAUDE_KEY_2,
    VALID_GEMINI_KEY,
)


def add_claude(mgr, name=None, key=VALID_CLAUDE_KEY, **kw):
    return mgr.add_account(
        Provider.CLAUDE, AuthType.API_KEY, name=name, secret=Secret(key), **kw
    ).account


def test_add_verifies_and_stores_secret_separately(manager):
    res = manager.add_account(
        Provider.CLAUDE, AuthType.API_KEY, name="work", secret=Secret(VALID_CLAUDE_KEY)
    )
    a = res.account
    assert a.status is AuthStatus.VALID
    assert a.models == ["claude-opus-5-5", "claude-sonnet-5-5"]
    assert manager.credentials.load(a.id).reveal() == VALID_CLAUDE_KEY
    # Metadata store holds no secret.
    assert VALID_CLAUDE_KEY not in repr(manager.store.get(a.id).to_public_dict())


def test_first_account_becomes_default_and_active(manager):
    a = add_claude(manager)
    assert a.name == "account-1"
    assert manager.default_account(Provider.CLAUDE).id == a.id
    assert manager.active_account(Provider.CLAUDE).id == a.id
    assert manager.active_account(Provider.GEMINI) is None


def test_invalid_key_is_rejected_and_not_saved(manager):
    with pytest.raises(AuthenticationFailedError):
        add_claude(manager, "bad", INVALID_KEY_CLAUDE)
    assert manager.list_accounts() == []
    assert manager.credentials.backend._items == {}


def test_no_verify_saves_unverified(manager):
    a = add_claude(manager, "x", INVALID_KEY_CLAUDE, verify=False)
    assert a.status is AuthStatus.UNVERIFIED


def test_duplicate_name(manager):
    add_claude(manager, "work")
    with pytest.raises(AccountExistsError):
        add_claude(manager, "Work", VALID_CLAUDE_KEY_2)


def test_switch_default_and_env_override(manager):
    a1 = add_claude(manager, "a1")
    a2 = add_claude(manager, "a2", VALID_CLAUDE_KEY_2)
    manager.switch(Provider.CLAUDE, "a2")
    assert manager.active_account(Provider.CLAUDE).id == a2.id
    assert manager.active_source(Provider.CLAUDE) == "global"
    assert manager.default_account(Provider.CLAUDE).id == a1.id
    manager._environ["MULTIAI_CLAUDE_ACCOUNT"] = "a1"
    assert manager.active_account(Provider.CLAUDE).id == a1.id
    assert manager.active_source(Provider.CLAUDE) == "terminal"


def test_make_default(manager):
    add_claude(manager, "a1")
    a2 = add_claude(manager, "a2", VALID_CLAUDE_KEY_2, make_default=True)
    assert manager.default_account(Provider.CLAUDE).id == a2.id


def test_resolve_ambiguity_and_forms(manager):
    add_claude(manager, "shared")
    manager.add_account(
        Provider.GEMINI, AuthType.API_KEY, name="shared", secret=Secret(VALID_GEMINI_KEY)
    )
    with pytest.raises(AmbiguousAccountError):
        manager.resolve("shared")
    assert manager.resolve("shared", Provider.GEMINI).provider is Provider.GEMINI
    assert manager.resolve("claude/shared").provider is Provider.CLAUDE
    with pytest.raises(AccountNotFoundError):
        manager.resolve("nope")


def test_rename_keeps_credential(manager):
    a = add_claude(manager, "old")
    manager.rename(a, "new")
    b = manager.resolve("new")
    assert b.id == a.id
    assert manager.credentials.load(b.id).reveal() == VALID_CLAUDE_KEY


def test_remove_deletes_secret_and_reassigns_default(manager):
    a1 = add_claude(manager, "a1")
    a2 = add_claude(manager, "a2", VALID_CLAUDE_KEY_2)
    manager.switch(Provider.CLAUDE, "a1")
    manager.remove(a1)
    assert manager.credentials.load(a1.id) is None
    assert manager.default_account(Provider.CLAUDE).id == a2.id
    assert manager.active_account(Provider.CLAUDE).id == a2.id


def test_remove_cli_profile_deletes_profile_dir(manager):
    a = manager.add_account(Provider.CLAUDE, AuthType.CLI_PROFILE, name="sub").account
    assert a.status in (AuthStatus.MISSING_CREDENTIAL, AuthStatus.ERROR)  # not signed in yet
    profile = manager.profile_dir(a)
    profile.mkdir(parents=True)
    (profile / "x.json").write_text("{}")
    manager.remove(a)
    assert not profile.exists()


def test_secrets_isolated_per_account(manager):
    a1 = add_claude(manager, "a1")
    a2 = add_claude(manager, "a2", VALID_CLAUDE_KEY_2)
    assert manager.build_env([a1])["ANTHROPIC_API_KEY"] == VALID_CLAUDE_KEY
    assert manager.build_env([a2])["ANTHROPIC_API_KEY"] == VALID_CLAUDE_KEY_2


def test_build_env_multiple_providers(manager):
    c = add_claude(manager, "c")
    g = manager.add_account(
        Provider.GEMINI, AuthType.API_KEY, name="g", secret=Secret(VALID_GEMINI_KEY)
    ).account
    env = manager.build_env([c, g])
    assert env == {"ANTHROPIC_API_KEY": VALID_CLAUDE_KEY, "GEMINI_API_KEY": VALID_GEMINI_KEY}
    assert "ANTHROPIC_API_KEY" in manager.scrub_vars()
    assert "MULTIAI_PASSPHRASE" in manager.scrub_vars()


def test_settings_validation(manager):
    a = add_claude(manager, "a")
    manager.set_setting(a, "default_model", "claude-opus-5-5")
    assert manager.resolve("a").settings["default_model"] == "claude-opus-5-5"
    with pytest.raises(ConfigError, match="Unknown setting"):
        manager.set_setting(a, "project", "x")  # vertex-only
    manager.unset_setting(a, "default_model")
    with pytest.raises(ConfigError):
        manager.unset_setting(a, "default_model")


def test_vertex_requires_project_and_location(manager):
    with pytest.raises(ConfigError, match="require"):
        manager.add_account(Provider.GEMINI, AuthType.VERTEX, name="v", verify=False)
    a = manager.add_account(
        Provider.GEMINI,
        AuthType.VERTEX,
        name="v",
        settings={"project": "p", "location": "us-central1"},
        verify=False,
    ).account
    with pytest.raises(ConfigError, match="required"):
        manager.unset_setting(a, "project")


def test_auth_type_secret_rules(manager):
    with pytest.raises(ConfigError):
        manager.add_account(Provider.CLAUDE, AuthType.API_KEY, name="x", secret=None)
    with pytest.raises(ConfigError):
        manager.add_account(
            Provider.CLAUDE, AuthType.CLI_PROFILE, name="y", secret=Secret(VALID_CLAUDE_KEY)
        )
    with pytest.raises(UnsupportedOperationError):
        manager.add_account(Provider.CLAUDE, AuthType.VERTEX, name="z")


@pytest.mark.parametrize(
    ("provider", "token"),
    [(Provider.CLAUDE, "sk-ant-oat01-" + "x" * 40), (Provider.GEMINI, "ya29." + "x" * 40)],
)
def test_subscription_and_oauth_tokens_are_refused(manager, provider, token):
    with pytest.raises(ConfigError, match="OAuth token"):
        manager.add_account(
            provider, AuthType.API_KEY, name="t", secret=Secret(token), verify=False
        )
    assert manager.list_accounts() == []
    a = add_claude(manager, "a")
    if provider is Provider.CLAUDE:
        with pytest.raises(ConfigError):
            manager.update_secret(a, Secret(token), verify=False)
        assert manager.credentials.load(a.id).reveal() == VALID_CLAUDE_KEY


def test_update_secret(manager):
    a = add_claude(manager, "a")
    with pytest.raises(AuthenticationFailedError):
        manager.update_secret(a, Secret(INVALID_KEY_CLAUDE))
    assert manager.credentials.load(a.id).reveal() == VALID_CLAUDE_KEY  # unchanged
    manager.update_secret(a, Secret(VALID_CLAUDE_KEY_2))
    assert manager.credentials.load(a.id).reveal() == VALID_CLAUDE_KEY_2


def test_verify_detects_missing_credential(manager):
    a = add_claude(manager, "a")
    manager.credentials.delete(a.id)
    assert manager.verify(a).status is AuthStatus.MISSING_CREDENTIAL
    assert manager.resolve("a").status is AuthStatus.MISSING_CREDENTIAL


def test_list_models_caches(manager):
    g = manager.add_account(
        Provider.GEMINI, AuthType.API_KEY, name="g", secret=Secret(VALID_GEMINI_KEY), verify=False
    ).account
    assert g.models == []
    manager.list_models(g)
    assert manager.resolve("g").models == ["gemini-3-pro"]


def test_secret_write_failure_rolls_back(manager, monkeypatch):
    def fail(*a, **k):
        raise CredentialError("keychain locked")

    monkeypatch.setattr(manager.credentials.backend, "set", fail)
    with pytest.raises(CredentialError):
        add_claude(manager, "a")
    assert manager.list_accounts() == []


def test_record_use(manager):
    a = add_claude(manager, "a")
    manager.record_use([a])
    b = manager.resolve("a")
    assert b.use_count == 1
    assert b.last_used_at is not None
