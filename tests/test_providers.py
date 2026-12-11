from pathlib import Path

import httpx
import pytest

from multiai.accounts.models import Account, AuthStatus, AuthType, Provider
from multiai.errors import AuthenticationFailedError, UnsupportedOperationError
from multiai.providers import ClaudeProvider, CodexProvider, GeminiProvider
from multiai.security import Secret
from tests.conftest import (
    INVALID_KEY_CLAUDE,
    INVALID_KEY_GEMINI,
    INVALID_OPENAI_KEY,
    RATE_LIMITED_CLAUDE,
    VALID_CLAUDE_KEY,
    VALID_GEMINI_KEY,
    VALID_OPENAI_KEY,
)


def acct(provider, auth=AuthType.API_KEY, **settings):
    return Account(id="x", provider=provider, name="n", auth_type=auth, settings=settings)


@pytest.fixture
def client(fake_api):
    with fake_api.client_factory()() as c:
        yield c


def test_claude_verify_valid(client, fake_api, tmp_path):
    r = ClaudeProvider().verify(acct(Provider.CLAUDE), Secret(VALID_CLAUDE_KEY), client, tmp_path)
    assert r.status is AuthStatus.VALID
    assert [m.id for m in r.models] == ["claude-opus-5-5", "claude-sonnet-5-5"]
    assert r.rate_limits == {"anthropic-ratelimit-requests-limit": "50"}
    req = fake_api.requests[-1]
    assert req.headers["anthropic-version"] == "2023-06-01"
    assert VALID_CLAUDE_KEY not in str(req.url)


def test_claude_verify_invalid_redacts_key(client, tmp_path):
    r = ClaudeProvider().verify(acct(Provider.CLAUDE), Secret(INVALID_KEY_CLAUDE), client, tmp_path)
    assert r.status is AuthStatus.INVALID
    assert "401" in r.detail
    assert INVALID_KEY_CLAUDE not in r.detail  # server echoed it back; we must redact


def test_claude_rate_limited_counts_as_valid(client, tmp_path):
    r = ClaudeProvider().verify(
        acct(Provider.CLAUDE), Secret(RATE_LIMITED_CLAUDE), client, tmp_path
    )
    assert r.status is AuthStatus.VALID
    assert "rate limited" in r.detail


def test_claude_workspace_header(client, fake_api, tmp_path):
    ClaudeProvider().verify(
        acct(Provider.CLAUDE, workspace_id="wrkspc_1"), Secret(VALID_CLAUDE_KEY), client, tmp_path
    )
    assert fake_api.requests[-1].headers["anthropic-workspace-id"] == "wrkspc_1"


def test_claude_pagination():
    pages = {
        None: {"data": [{"id": "m1"}], "has_more": True, "last_id": "m1"},
        "m1": {"data": [{"id": "m2"}], "has_more": False, "last_id": "m2"},
    }

    def handler(request):
        return httpx.Response(200, json=pages[request.url.params.get("after_id")])

    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        models = ClaudeProvider().list_models(acct(Provider.CLAUDE), Secret(VALID_CLAUDE_KEY), c)
    assert [m.id for m in models] == ["m1", "m2"]


def test_claude_list_models_invalid(client):
    with pytest.raises(AuthenticationFailedError):
        ClaudeProvider().list_models(acct(Provider.CLAUDE), Secret(INVALID_KEY_CLAUDE), client)


def test_gemini_verify_valid_filters_generate_content(client, fake_api, tmp_path):
    r = GeminiProvider().verify(acct(Provider.GEMINI), Secret(VALID_GEMINI_KEY), client, tmp_path)
    assert r.status is AuthStatus.VALID
    assert [m.id for m in r.models] == ["gemini-3-pro"]
    req = fake_api.requests[-1]
    assert req.headers["x-goog-api-key"] == VALID_GEMINI_KEY
    assert VALID_GEMINI_KEY not in str(req.url)


def test_gemini_verify_invalid(client, tmp_path):
    r = GeminiProvider().verify(acct(Provider.GEMINI), Secret(INVALID_KEY_GEMINI), client, tmp_path)
    assert r.status is AuthStatus.INVALID
    assert "API key not valid" in r.detail


def test_network_error_is_reported_not_raised(tmp_path):
    def boom(request):
        raise httpx.ConnectError("no route", request=request)

    with httpx.Client(transport=httpx.MockTransport(boom)) as c:
        r = GeminiProvider().verify(acct(Provider.GEMINI), Secret(VALID_GEMINI_KEY), c, tmp_path)
    assert r.status is AuthStatus.ERROR
    assert "ConnectError" in r.detail


def test_missing_secret(client, tmp_path):
    r = ClaudeProvider().verify(acct(Provider.CLAUDE), None, client, tmp_path)
    assert r.status is AuthStatus.MISSING_CREDENTIAL


def test_key_format_warnings():
    c, g = ClaudeProvider(), GeminiProvider()
    assert "subscription OAuth token" in c.key_format_error("sk-ant-oat01-xxxx")
    assert c.key_format_error("sk-ant-api03-xxxx") is None
    assert "OAuth token" in g.key_format_error("ya29.abc")
    assert "Admin" in c.key_format_warning("sk-ant-admin01-xxxx")
    assert c.key_format_warning("sk-ant-api03-xxxx") is None
    assert c.key_format_warning("foo") is not None
    assert g.key_format_warning("AIzaSyxxxx") is None


def test_cli_profile_sign_in_states(client, tmp_path, monkeypatch):
    impl = ClaudeProvider()
    a = acct(Provider.CLAUDE, AuthType.CLI_PROFILE)
    profile = tmp_path / "p"

    monkeypatch.setattr("multiai.providers.base.shutil.which", lambda name: None)
    assert impl.verify(a, None, client, profile).status is AuthStatus.ERROR

    monkeypatch.setattr("multiai.providers.base.shutil.which", lambda name: "/bin/" + name)
    r = impl.verify(a, None, client, profile)
    assert r.status is AuthStatus.MISSING_CREDENTIAL and "not signed in" in r.detail

    profile.mkdir()
    (profile / "settings.json").write_text("{}")
    assert impl.verify(a, None, client, profile).status is AuthStatus.EXTERNAL

    (profile / ".credentials.json").write_text("{}")
    r = impl.verify(a, None, client, profile)
    assert r.status is AuthStatus.VALID and "signed in" in r.detail


def test_gemini_cli_sign_in_marker(client, tmp_path, monkeypatch):
    monkeypatch.setattr("multiai.providers.base.shutil.which", lambda name: "/bin/" + name)
    profile = tmp_path / "g"
    (profile / ".gemini").mkdir(parents=True)
    (profile / ".gemini" / "oauth_creds.json").write_text("{}")
    a = acct(Provider.GEMINI, AuthType.CLI_PROFILE)
    assert GeminiProvider().verify(a, None, client, profile).status is AuthStatus.VALID


def test_cli_profile_models_unsupported(client):
    with pytest.raises(UnsupportedOperationError):
        GeminiProvider().list_models(acct(Provider.GEMINI, AuthType.CLI_PROFILE), None, client)


def test_build_env_api_key_and_model(tmp_path):
    env = ClaudeProvider().build_env(
        acct(Provider.CLAUDE, default_model="claude-opus-5-5"), Secret(VALID_CLAUDE_KEY), tmp_path
    )
    assert env == {"ANTHROPIC_API_KEY": VALID_CLAUDE_KEY, "ANTHROPIC_MODEL": "claude-opus-5-5"}


def test_build_env_cli_profile_creates_dir(tmp_path):
    profile = tmp_path / "prof"
    env = GeminiProvider().build_env(acct(Provider.GEMINI, AuthType.CLI_PROFILE), None, profile)
    assert env == {"GEMINI_CLI_HOME": str(profile)}
    assert profile.is_dir()


def test_build_env_vertex(tmp_path):
    a = acct(
        Provider.GEMINI,
        AuthType.VERTEX,
        project="p1",
        location="us-central1",
        credentials_file="~/sa.json",
    )
    env = GeminiProvider().build_env(a, None, tmp_path)
    assert env["GOOGLE_GENAI_USE_VERTEXAI"] == "true"
    assert env["GOOGLE_CLOUD_PROJECT"] == "p1"
    assert env["GOOGLE_APPLICATION_CREDENTIALS"] == str(Path("~/sa.json").expanduser())
    assert "GEMINI_API_KEY" not in env


def test_vertex_verify_missing_settings(client, tmp_path):
    r = GeminiProvider().verify(acct(Provider.GEMINI, AuthType.VERTEX), None, client, tmp_path)
    assert r.status is AuthStatus.MISSING_CREDENTIAL


def test_vertex_verify_missing_file(client, tmp_path):
    a = acct(
        Provider.GEMINI,
        AuthType.VERTEX,
        project="p",
        location="l",
        credentials_file=str(tmp_path / "nope.json"),
    )
    r = GeminiProvider().verify(a, None, client, tmp_path)
    assert r.status is AuthStatus.MISSING_CREDENTIAL


def test_unsupported_auth_type():
    with pytest.raises(UnsupportedOperationError):
        ClaudeProvider().auth_method(AuthType.VERTEX)


# ----------------------------------------------------------------------------- codex / openai
def test_codex_verify_valid_uses_bearer_header(client, fake_api, tmp_path):
    a = acct(Provider.CODEX, organization="org-1", project="proj-1")
    r = CodexProvider().verify(a, Secret(VALID_OPENAI_KEY), client, tmp_path)
    assert r.status is AuthStatus.VALID
    assert [m.id for m in r.models] == ["gpt-5.5", "gpt-5.5-codex"]
    req = fake_api.requests[-1]
    assert req.headers["authorization"] == f"Bearer {VALID_OPENAI_KEY}"
    assert req.headers["openai-organization"] == "org-1"
    assert req.headers["openai-project"] == "proj-1"
    assert VALID_OPENAI_KEY not in str(req.url)


def test_codex_invalid_key_is_redacted(client, tmp_path):
    r = CodexProvider().verify(acct(Provider.CODEX), Secret(INVALID_OPENAI_KEY), client, tmp_path)
    assert r.status is AuthStatus.INVALID
    assert INVALID_OPENAI_KEY not in r.detail  # server echoed the key back


def test_codex_wrong_provider_keys_refused():
    impl = CodexProvider()
    assert "Claude" in impl.key_format_error("sk-ant-api03-xxxx")
    assert "Gemini" in impl.key_format_error("AIzaSyxxxx")
    assert impl.key_format_error("sk-proj-abc") is None
    assert impl.key_format_warning("abc") is not None


def test_codex_chatgpt_profile_sign_in_marker(client, tmp_path, monkeypatch):
    monkeypatch.setattr("multiai.providers.base.shutil.which", lambda name: "/bin/" + name)
    profile = tmp_path / "c"
    profile.mkdir()
    a = acct(Provider.CODEX, AuthType.CLI_PROFILE)
    assert CodexProvider().verify(a, None, client, profile).status is AuthStatus.MISSING_CREDENTIAL
    (profile / "auth.json").write_text("{}")
    assert CodexProvider().verify(a, None, client, profile).status is AuthStatus.VALID


def test_codex_env(tmp_path):
    env = CodexProvider().build_env(acct(Provider.CODEX), Secret(VALID_OPENAI_KEY), tmp_path)
    assert env == {"OPENAI_API_KEY": VALID_OPENAI_KEY}
    p = tmp_path / "home"
    env = CodexProvider().build_env(acct(Provider.CODEX, AuthType.CLI_PROFILE), None, p)
    assert env == {"CODEX_HOME": str(p)} and p.is_dir()
    assert CodexProvider.cli_login_args == ("login",)
