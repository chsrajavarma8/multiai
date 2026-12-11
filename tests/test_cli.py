import json
import sys

import pytest
from typer.testing import CliRunner

from multiai.cli.commands import app
from tests.conftest import INVALID_KEY_CLAUDE, VALID_CLAUDE_KEY, VALID_GEMINI_KEY

runner = CliRunner()


def invoke(*args, input=None, env=None):
    return runner.invoke(app, list(args), input=input, env=env)


def add_claude(name, key=VALID_CLAUDE_KEY, *extra):
    return invoke(
        "account", "add", "claude", "--name", name, "--key-stdin", *extra, input=key + "\n"
    )


@pytest.fixture(autouse=True)
def _env(cli_env):
    return cli_env


def test_help_and_version():
    assert invoke("--help").exit_code == 0
    r = invoke("--version")
    assert r.exit_code == 0 and "multiai-manager" in r.output


def test_providers_command():
    r = invoke("providers")
    assert r.exit_code == 0
    assert "cli-profile" in r.output and "vertex" in r.output


def test_add_list_and_never_print_key():
    r = add_claude("work")
    assert r.exit_code == 0, r.output
    assert "Added" in r.output and "claude/work" in r.output
    assert VALID_CLAUDE_KEY not in r.output
    assert VALID_CLAUDE_KEY[-4:] in r.output  # fingerprint

    r = invoke("account", "list", "--json")
    data = json.loads(r.output)
    assert data[0]["name"] == "work" and data[0]["active"] and data[0]["default"]
    assert VALID_CLAUDE_KEY not in r.output


def test_add_from_env_var():
    r = invoke("account", "add", "gemini", "--key-env", "MY_KEY", env={"MY_KEY": VALID_GEMINI_KEY})
    assert r.exit_code == 0, r.output
    assert "gemini/account-1" in r.output


def test_add_invalid_key_fails_cleanly():
    r = add_claude("bad", INVALID_KEY_CLAUDE)
    assert r.exit_code == 1
    assert "rejected" in r.output
    assert INVALID_KEY_CLAUDE not in r.output
    assert json.loads(invoke("account", "list", "--json").output) == []


def test_key_cannot_be_positional_argument():
    r = invoke("account", "add", "claude", VALID_CLAUDE_KEY)
    assert r.exit_code != 0


def test_switch_current_and_status():
    add_claude("a1")
    add_claude("a2")
    r = invoke("account", "switch", "claude", "a2")
    assert r.exit_code == 0 and "a2" in r.output
    cur = json.loads(invoke("account", "current", "--json").output)
    assert cur["claude"]["name"] == "a2" and cur["claude"]["source"] == "global"
    assert cur["gemini"] is None
    st = json.loads(invoke("status", "--json").output)
    assert st["providers"]["claude"]["accounts"] == 2
    assert st["providers"]["claude"]["default"] == "a1"
    r = invoke("status")
    assert r.exit_code == 0 and "MultiAI status" in r.output


def test_default_rename_remove():
    add_claude("a1")
    add_claude("a2")
    assert invoke("account", "default", "claude", "a2").exit_code == 0
    assert invoke("account", "rename", "a2", "main").exit_code == 0
    cur = json.loads(invoke("account", "current", "--json").output)
    assert cur["claude"]["name"] == "main"
    r = invoke("account", "remove", "main", "--yes")
    assert r.exit_code == 0
    names = [a["name"] for a in json.loads(invoke("account", "list", "--json").output)]
    assert names == ["a1"]


def test_remove_requires_confirmation():
    add_claude("a1")
    r = invoke("account", "remove", "a1", input="n\n")
    assert r.exit_code != 0
    assert len(json.loads(invoke("account", "list", "--json").output)) == 1


def test_ambiguous_name_error():
    add_claude("shared")
    invoke("account", "add", "gemini", "-n", "shared", "--key-stdin", input=VALID_GEMINI_KEY)
    r = invoke("account", "remove", "shared", "--yes")
    assert r.exit_code == 1 and "matches several accounts" in r.output
    assert invoke("account", "remove", "shared", "-p", "gemini", "--yes").exit_code == 0


def test_settings_show_set_unset():
    add_claude("a1")
    assert invoke("account", "set", "a1", "default_model", "claude-opus-5-5").exit_code == 0
    data = json.loads(invoke("account", "show", "a1", "--json").output)
    assert data["settings"] == {"default_model": "claude-opus-5-5"}
    assert data["credential_stored"] is True
    assert set(data["env_vars"]) == {"ANTHROPIC_API_KEY", "ANTHROPIC_MODEL"}
    r = invoke("account", "show", "a1")
    assert r.exit_code == 0 and "default_model" in r.output
    assert VALID_CLAUDE_KEY not in r.output
    assert invoke("account", "set", "a1", "bogus", "x").exit_code == 1
    assert invoke("account", "unset", "a1", "default_model").exit_code == 0


def test_add_with_settings_vertex():
    r = invoke(
        "account",
        "add",
        "gemini",
        "-a",
        "vertex",
        "-n",
        "gcp",
        "-s",
        "project=p1",
        "-s",
        "location=us-central1",
        "--no-verify",
    )
    assert r.exit_code == 0, r.output
    r = invoke("account", "add", "gemini", "-a", "vertex", "-n", "gcp2", "--no-verify")
    assert r.exit_code == 1 and "require" in r.output


def test_cli_profile_add():
    r = invoke("account", "add", "claude", "-a", "cli-profile", "-n", "sub")
    assert r.exit_code == 0, r.output
    assert "multiai account login claude/sub" in r.output
    r = invoke("account", "login", "sub")  # binary missing in test env (or present): no crash
    assert r.exit_code in (0, 1)


def test_login_rejects_api_key_account():
    add_claude("a1")
    r = invoke("account", "login", "a1")
    assert r.exit_code == 1 and "only cli-profile" in r.output


def test_verify_and_update_key(cli_env):
    add_claude("a1")
    r = invoke("account", "verify")
    assert r.exit_code == 0 and "valid" in r.output
    r = invoke("account", "update-key", "a1", "--key-stdin", input=INVALID_KEY_CLAUDE)
    assert r.exit_code == 1
    r = invoke(
        "account", "update-key", "a1", "--key-stdin", "--no-verify", input=INVALID_KEY_CLAUDE
    )
    assert r.exit_code == 0
    r = invoke("account", "verify", "--all")
    assert r.exit_code == 2 and "invalid" in r.output


def test_models_command():
    add_claude("a1")
    invoke("account", "add", "gemini", "--key-stdin", input=VALID_GEMINI_KEY)
    data = json.loads(invoke("models", "--json").output)
    assert data == {
        "gemini/account-1": ["gemini-3-pro"],
        "claude/a1": ["claude-opus-5-5", "claude-sonnet-5-5"],
    }
    cached = json.loads(invoke("models", "a1", "--cached", "--json").output)
    assert cached == {"claude/a1": ["claude-opus-5-5", "claude-sonnet-5-5"]}


def test_exec_injects_only_selected_account(monkeypatch):
    add_claude("a1")
    add_claude("a2", VALID_CLAUDE_KEY[:-4] + "zzzz", "--no-verify")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-parent-shell-leak")
    monkeypatch.setenv("GEMINI_API_KEY", "AIza-parent-shell-leak")
    code = (
        "import os,sys;"
        "sys.exit(0 if os.environ.get('ANTHROPIC_API_KEY','').endswith('good') "
        "and 'GEMINI_API_KEY' not in os.environ else 3)"
    )
    r = invoke("exec", "-a", "a1", "--", sys.executable, "-c", code)
    assert r.exit_code == 0, r.output
    assert VALID_CLAUDE_KEY not in r.output
    used = json.loads(invoke("account", "show", "a1", "--json").output)
    assert used["use_count"] == 1


def test_exec_without_accounts():
    r = invoke("exec", "--", sys.executable, "-c", "pass")
    assert r.exit_code == 1 and "No active account" in r.output


def test_dashboard_once():
    add_claude("a1")
    r = invoke("dashboard", "--once")
    assert r.exit_code == 0, r.output
    assert "MultiAI Account Manager" in r.output
    assert "Anthropic Claude" in r.output and "Google Gemini" in r.output
    assert VALID_CLAUDE_KEY not in r.output


def test_init_with_encrypted_file(home, monkeypatch):
    from multiai.cli import context as cli_context

    cli_context.reset_context_factory()
    monkeypatch.setenv("MULTIAI_PASSPHRASE", "a long enough test passphrase")
    monkeypatch.setattr(
        "multiai.auth.credential_manager.EncryptedFileBackend._N", 2**10, raising=True
    )
    r = invoke("init", "--backend", "encrypted-file")
    assert r.exit_code == 0, r.output
    assert "MultiAI initialised" in r.output
    assert (home / "config.toml").exists()
    assert (home / "credentials.vault").exists()
    assert "encrypted-file" in (home / "config.toml").read_text()


def test_init_rejects_bad_backend():
    r = invoke("init", "--backend", "plaintext")
    assert r.exit_code == 1


def test_add_subscription_flag_creates_claude_code_profile():
    for flag, name in (("--subscription", "pro"), ("--pro", "max")):
        r = invoke("account", "add", "claude", "-n", name, flag)
        assert r.exit_code == 0, r.output
    data = {a["name"]: a for a in json.loads(invoke("account", "list", "--json").output)}
    assert data["pro"]["auth_type"] == "cli-profile"
    assert data["max"]["auth_type"] == "cli-profile"
    r = invoke("account", "add", "claude", "-n", "x", "--pro", "--auth", "api-key")
    assert r.exit_code == 1


def test_interactive_chooser_picks_subscription(monkeypatch):
    import multiai.cli.commands as commands

    monkeypatch.setattr(commands, "_interactive", lambda: True)
    monkeypatch.setattr(commands, "_launch_login", lambda ctx, account: 0)
    r = invoke("add", "claude", "-n", "sub", input="1\n")
    assert r.exit_code == 0, r.output
    assert "Claude Pro / Max" in r.output
    acct = json.loads(invoke("account", "show", "sub", "--json").output)
    assert acct["auth_type"] == "cli-profile"
    assert acct["env_vars"] == ["CLAUDE_CONFIG_DIR"]


def test_interactive_chooser_picks_api_key(monkeypatch):
    import multiai.cli.commands as commands

    monkeypatch.setattr(commands, "_ask_auth_type", lambda provider, key_given: AuthTypeAPI)
    r = invoke("add", "claude", "-n", "k", "--key-stdin", input=VALID_CLAUDE_KEY)
    assert r.exit_code == 0, r.output


from multiai.accounts.models import AuthType as _AuthType  # noqa: E402

AuthTypeAPI = _AuthType.API_KEY


def test_codex_accounts_end_to_end(monkeypatch):
    from tests.conftest import VALID_OPENAI_KEY

    r = invoke("add", "codex", "-n", "chatgpt", "--pro")
    assert r.exit_code == 0, r.output
    r = invoke("add", "codex", "-n", "api", "--key-stdin", input=VALID_OPENAI_KEY)
    assert r.exit_code == 0, r.output
    assert VALID_OPENAI_KEY not in r.output
    data = {a["name"]: a for a in json.loads(invoke("ls", "--json").output)}
    assert data["chatgpt"]["auth_type"] == "cli-profile"
    assert data["api"]["status"] == "valid"
    calls = []
    monkeypatch.setattr(
        "multiai.cli.commands.run_official_cli",
        lambda binary, env, args=None, cwd=None: calls.append((binary, dict(env), args)) or 0,
    )
    assert invoke("codex", "api").exit_code == 0
    binary, env, _ = calls[-1]
    assert binary == "codex" and env["OPENAI_API_KEY"] == VALID_OPENAI_KEY
    assert invoke("codex", "chatgpt").exit_code == 0
    assert "CODEX_HOME" in calls[-1][1] and "OPENAI_API_KEY" not in calls[-1][1]
    r = invoke("use", "codex", "chatgpt", "--emit")
    assert r.stdout.strip() == "set MULTIAI_CODEX_ACCOUNT chatgpt"


def test_gemini_google_login_warns_about_personal_accounts():
    r = invoke("add", "gemini", "-n", "work", "--auth", "cli-profile")
    assert r.exit_code == 0
    assert "18 June 2026" in " ".join(r.output.split())
