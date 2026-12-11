"""Per-terminal accounts: use/unuse, claude/gemini launchers, open, shell integration."""

import json
import os
import shutil
import subprocess
import sys
import textwrap

import pytest
from typer.testing import CliRunner

from multiai.auth.credential_manager import EncryptedFileBackend
from multiai.cli import shell as sh
from multiai.cli.commands import app
from tests.conftest import VALID_CLAUDE_KEY, VALID_CLAUDE_KEY_2, VALID_GEMINI_KEY

runner = CliRunner()


def invoke(*args, input=None, env=None):
    return runner.invoke(app, list(args), input=input, env=env)


@pytest.fixture(autouse=True)
def _env(cli_env):
    invoke("account", "add", "claude", "-n", "work", "--key-stdin", input=VALID_CLAUDE_KEY)
    invoke("account", "add", "claude", "-n", "personal", "--key-stdin", input=VALID_CLAUDE_KEY_2)
    invoke("account", "add", "gemini", "-n", "g1", "--key-stdin", input=VALID_GEMINI_KEY)
    return cli_env


# ----------------------------------------------------------------------------- use / unuse
def test_use_emit_prints_directive_only():
    r = invoke("use", "personal", "--emit")
    assert r.exit_code == 0, r.output
    assert r.stdout.strip() == "set MULTIAI_CLAUDE_ACCOUNT personal"


def test_use_provider_and_name_form():
    r = invoke("use", "gemini", "g1", "--emit")
    assert r.stdout.strip() == "set MULTIAI_GEMINI_ACCOUNT g1"
    r = invoke("use", "claude/work", "--emit")
    assert r.stdout.strip() == "set MULTIAI_CLAUDE_ACCOUNT work"


def test_use_unknown_account_fails():
    r = invoke("use", "nope", "--emit")
    assert r.exit_code == 1 and r.stdout.strip() == ""


def test_use_without_shell_hook_explains_setup():
    r = invoke("use", "personal")
    assert r.exit_code == 1
    assert "multiai shell install" in r.output
    assert "MULTIAI_CLAUDE_ACCOUNT" in r.output


def test_unuse_emit():
    r = invoke("unuse", "--emit")
    assert set(r.stdout.split("\n")) >= {
        "unset MULTIAI_GEMINI_ACCOUNT",
        "unset MULTIAI_CLAUDE_ACCOUNT",
    }
    r = invoke("unuse", "claude", "--emit")
    assert r.stdout.strip() == "unset MULTIAI_CLAUDE_ACCOUNT"


# ----------------------------------------------------------------------------- isolation
def test_two_terminals_use_different_accounts_at_once():
    term_a = {"MULTIAI_CLAUDE_ACCOUNT": "work"}
    term_b = {"MULTIAI_CLAUDE_ACCOUNT": "personal"}
    a = json.loads(invoke("current", "--json", env=term_a).stdout)
    b = json.loads(invoke("current", "--json", env=term_b).stdout)
    assert a["claude"]["name"] == "work" and a["claude"]["source"] == "terminal"
    assert b["claude"]["name"] == "personal" and b["claude"]["source"] == "terminal"

    probe = (
        "import os,sys; sys.exit(0 if os.environ['ANTHROPIC_API_KEY'][-4:] == sys.argv[1] else 9)"
    )
    assert (
        invoke(
            "exec", "-p", "claude", "--", sys.executable, "-c", probe, "good", env=term_a
        ).exit_code
        == 0
    )
    assert (
        invoke(
            "exec", "-p", "claude", "--", sys.executable, "-c", probe, "twoo", env=term_b
        ).exit_code
        == 0
    )


def test_global_switch_does_not_override_terminal_choice():
    term_a = {"MULTIAI_CLAUDE_ACCOUNT": "work"}
    r = invoke("account", "switch", "claude", "personal", env=term_a)
    assert "this terminal uses 'work'" in r.output
    assert json.loads(invoke("current", "--json", env=term_a).stdout)["claude"]["name"] == "work"
    # A terminal without its own choice follows the global switch.
    assert json.loads(invoke("current", "--json").stdout)["claude"]["name"] == "personal"


def test_stale_terminal_account_is_handled():
    stale = {"MULTIAI_CLAUDE_ACCOUNT": "deleted-account"}
    r = invoke("current", env=stale)
    assert r.exit_code == 0 and "no longer exists" in " ".join(r.output.split())
    assert invoke("ls", env=stale).exit_code == 0
    assert invoke("status", env=stale).exit_code == 0
    r = invoke("exec", "-p", "claude", "--", sys.executable, "-c", "pass", env=stale)
    assert r.exit_code == 1 and "multiai unuse claude" in r.output


# ----------------------------------------------------------------------------- claude/gemini
@pytest.fixture
def launched(monkeypatch):
    calls = []

    def fake(binary, env, args=None, cwd=None):
        calls.append((binary, dict(env), list(args or [])))
        return 0

    monkeypatch.setattr("multiai.cli.commands.run_official_cli", fake)
    return calls


def test_claude_uses_terminal_account(launched):
    r = invoke("claude", env={"MULTIAI_CLAUDE_ACCOUNT": "personal"})
    assert r.exit_code == 0, r.output
    binary, env, args = launched[-1]
    assert binary == "claude" and args == []
    assert env["ANTHROPIC_API_KEY"] == VALID_CLAUDE_KEY_2


def test_claude_explicit_account_and_passthrough_args(launched):
    r = invoke("claude", "work", "--", "--resume", "-p", "hi")
    assert r.exit_code == 0, r.output
    _, env, args = launched[-1]
    assert env["ANTHROPIC_API_KEY"] == VALID_CLAUDE_KEY
    assert args == ["--resume", "-p", "hi"]


def test_claude_non_account_word_is_passed_to_tool(launched):
    r = invoke("claude", "explain-this-repo")
    assert r.exit_code == 0, r.output
    _, env, args = launched[-1]
    assert args == ["explain-this-repo"]
    assert env["ANTHROPIC_API_KEY"] == VALID_CLAUDE_KEY  # default account


def test_gemini_launcher(launched):
    r = invoke("gemini", "g1")
    assert r.exit_code == 0, r.output
    binary, env, _ = launched[-1]
    assert binary == "gemini" and env["GEMINI_API_KEY"] == VALID_GEMINI_KEY
    assert "ANTHROPIC_API_KEY" not in env


# ----------------------------------------------------------------------------- open
@pytest.fixture
def opened(monkeypatch):
    calls = []

    def fake(env_vars, title, command=None):
        calls.append((dict(env_vars), title, command))
        return "test window"

    monkeypatch.setattr("multiai.cli.terminal.open_terminal", fake)
    return calls


def test_open_window_for_accounts(opened):
    r = invoke("open", "personal", "g1")
    assert r.exit_code == 0, r.output
    env_vars, title, command = opened[-1]
    assert env_vars == {"MULTIAI_CLAUDE_ACCOUNT": "personal", "MULTIAI_GEMINI_ACCOUNT": "g1"}
    assert "claude=personal" in title and command is None
    # No secrets are ever put into the new window's environment.
    assert VALID_CLAUDE_KEY_2 not in json.dumps(opened)


def test_open_with_run(opened):
    assert invoke("open", "work", "--run").exit_code == 0
    assert opened[-1][2] == ["multiai", "claude"]


def test_open_rejects_two_accounts_same_provider(opened):
    r = invoke("open", "work", "personal")
    assert r.exit_code == 1 and "at most one" in r.output


# ----------------------------------------------------------------------------- profile install
def test_profile_install_is_idempotent_and_removable(tmp_path):
    profile = tmp_path / "profile.ps1"
    profile.write_text("Set-Alias ll Get-ChildItem\n", encoding="utf-8")
    target = sh.ProfileTarget("powershell", profile)
    assert sh.install_into(target) == "installed"
    assert sh.install_into(target) == "updated"
    text = profile.read_text(encoding="utf-8")
    assert text.count(sh.MARK_BEGIN) == 1
    assert text.startswith("Set-Alias ll Get-ChildItem")
    assert (tmp_path / "profile.ps1.multiai-backup").exists()
    assert sh.is_installed(target)
    assert sh.uninstall_from(target)
    assert profile.read_text(encoding="utf-8").strip() == "Set-Alias ll Get-ChildItem"
    assert not sh.uninstall_from(target)


def test_profile_targets_posix(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("ZDOTDIR", raising=False)
    assert sh.profile_targets("bash")[0].path.name == ".bashrc"
    assert sh.profile_targets("zsh")[0].path.name == ".zshrc"


def test_shell_init_prints_script():
    r = invoke("shell", "init", "bash")
    assert r.exit_code == 0 and "multiai()" in r.stdout
    assert invoke("shell", "init", "fish").exit_code == 1


# ----------------------------------------------------------------------------- real shells
FAKE_OUTPUT = [
    "set MULTIAI_CLAUDE_ACCOUNT work",
    "set PATH hijacked",  # not a MULTIAI_*_ACCOUNT variable: must be ignored
    "set MULTIAI_GEMINI_ACCOUNT bad;touch-pwned",  # invalid value: must be ignored
]


def _fake_multiai(tmp_path):
    """A stand-in 'multiai' executable that emits hostile directives."""
    script = tmp_path / "fake_multiai.py"
    script.write_text(
        f"import sys\nif sys.argv[1:2] == ['use']:\n    print({chr(10).join(FAKE_OUTPUT)!r})\n",
        encoding="utf-8",
    )
    bindir = tmp_path / "bin"
    bindir.mkdir()
    if os.name == "nt":
        (bindir / "multiai.bat").write_text(f'@"{sys.executable}" "{script}" %*\n')
    else:
        exe = bindir / "multiai"
        exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')
        exe.chmod(0o755)
    return bindir


@pytest.mark.skipif(os.name != "nt", reason="Windows PowerShell")
def test_powershell_hook_sets_only_safe_vars(tmp_path):
    ps = shutil.which("powershell")
    if not ps:
        pytest.skip("powershell not available")
    bindir = _fake_multiai(tmp_path)
    cmd = textwrap.dedent(
        f"""
        $env:PATH = '{bindir};' + $env:PATH
        $before = $env:PATH
        {sh.POWERSHELL_SCRIPT}
        multiai use work | Out-Null
        "CLAUDE=$env:MULTIAI_CLAUDE_ACCOUNT"
        "GEMINI=$env:MULTIAI_GEMINI_ACCOUNT"
        "PATHOK=$($env:PATH -eq $before)"
        multiai unuse | Out-Null
        """
    )
    out = subprocess.run(
        [ps, "-NoProfile", "-NonInteractive", "-Command", cmd],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    ).stdout
    lines = [line.strip() for line in out.splitlines()]
    assert "CLAUDE=work" in lines
    assert "GEMINI=" in lines  # hostile value rejected
    assert "PATHOK=True" in lines


@pytest.mark.skipif(os.name == "nt", reason="POSIX shells")
@pytest.mark.parametrize("shell_name", ["bash", "zsh"])
def test_posix_hook_sets_only_safe_vars(tmp_path, shell_name):
    exe = shutil.which(shell_name)
    if not exe:
        pytest.skip(f"{shell_name} not available")
    bindir = _fake_multiai(tmp_path)
    cmd = (
        f'export PATH="{bindir}:$PATH"; before="$PATH"\n{sh.POSIX_SCRIPT}\n'
        "multiai use work >/dev/null 2>&1\n"
        'echo "CLAUDE=$MULTIAI_CLAUDE_ACCOUNT"; echo "GEMINI=$MULTIAI_GEMINI_ACCOUNT"\n'
        '[ "$PATH" = "$before" ] && echo PATHOK\n'
    )
    out = subprocess.run(
        [exe, "-c", cmd], capture_output=True, text=True, timeout=60, check=False
    ).stdout
    assert "CLAUDE=work" in out
    assert "GEMINI=\n" in out
    assert "PATHOK" in out


# ----------------------------------------------------------------------------- vault concurrency
def test_vault_two_processes_do_not_lose_updates(tmp_path):
    path = tmp_path / "v.vault"

    def vault():
        return EncryptedFileBackend(path, lambda c: "a long enough passphrase", scrypt_n=2**10)

    first, second = vault(), vault()
    first.set("account:a", "one")
    second.set("account:b", "two")  # second unlocked after the file existed
    first.set("account:c", "three")  # must not drop account:b
    fresh = vault()
    assert fresh.get("account:a") == "one"
    assert fresh.get("account:b") == "two"
    assert fresh.get("account:c") == "three"


# ----------------------------------------------------------------------------- cmd.exe
def test_cmd_autorun_install_preserves_other_entries(tmp_path, monkeypatch):
    store = {"value": "doskey ll=dir $* & echo hi"}
    monkeypatch.setattr(sh.os, "name", "nt")
    monkeypatch.setattr(sh, "_read_autorun", lambda: store["value"])
    monkeypatch.setattr(sh, "_write_autorun", lambda v: store.update(value=v))

    action, hook = sh.cmd_install(tmp_path)
    assert action == "installed" and hook.exists()
    assert hook.read_bytes().count(b"\r\n") > 5  # batch files need CRLF
    assert store["value"].startswith("doskey ll=dir $* & echo hi & doskey multiai=")
    assert sh.cmd_install(tmp_path)[0] == "updated"
    assert store["value"].count(sh.CMD_HOOK_NAME) == 1
    assert sh.cmd_installed()
    assert sh.cmd_uninstall(tmp_path)
    assert store["value"] == "doskey ll=dir $* & echo hi"
    assert not hook.exists()


def test_manual_hint_uses_cmd_syntax(monkeypatch):
    import multiai.cli.shell as shell_mod
    from multiai.cli.commands import _manual_hint

    monkeypatch.setattr(shell_mod, "detect_shell", lambda: "cmd")
    assert (
        _manual_hint({"MULTIAI_CLAUDE_ACCOUNT": "pro"}).strip() == "set MULTIAI_CLAUDE_ACCOUNT=pro"
    )
    monkeypatch.setattr(shell_mod, "detect_shell", lambda: "powershell")
    assert "$env:MULTIAI_CLAUDE_ACCOUNT = 'pro'" in _manual_hint({"MULTIAI_CLAUDE_ACCOUNT": "pro"})


def test_use_provider_only_picks_that_providers_account():
    r = invoke("use", "gemini", "--emit")  # only one Gemini account -> chosen directly
    assert r.exit_code == 0 and r.stdout.strip() == "set MULTIAI_GEMINI_ACCOUNT g1"


@pytest.mark.skipif(os.name != "nt", reason="Windows Command Prompt")
def test_cmd_hook_sets_only_safe_vars(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    script = tmp_path / "fake.py"
    script.write_text(
        "import sys\n"
        "if 'use' in sys.argv[1:2]:\n"
        "    print('set MULTIAI_CLAUDE_ACCOUNT work')\n"
        "    print('set PATH hijacked')\n"
        "    print('set MULTIAI_GEMINI_ACCOUNT bad&echo PWNED')\n",
        encoding="utf-8",
    )
    (bindir / "multiai.bat").write_text(f'@"{sys.executable}" "{script}" %*\n')
    hook = tmp_path / "hook.cmd"
    # The hook calls multiai.exe; point it at the fake shim for this test.
    hook.write_bytes(
        sh.CMD_SCRIPT.replace("multiai.exe", "multiai.bat").replace("\n", "\r\n").encode()
    )
    runner_bat = tmp_path / "run.cmd"
    runner_bat.write_bytes(
        (
            "@echo off\r\n"
            f'set "PATH={bindir};%PATH%"\r\n'
            'set "BEFORE=%PATH%"\r\n'
            f'call "{hook}" use work >nul 2>&1\r\n'
            "echo CLAUDE=%MULTIAI_CLAUDE_ACCOUNT%\r\n"
            'if "%PATH%"=="%BEFORE%" echo PATHOK\r\n'
        ).encode()
    )
    out = subprocess.run(
        ["cmd.exe", "/d", "/c", str(runner_bat)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    ).stdout
    assert "CLAUDE=work" in out
    assert "PATHOK" in out
    assert "PWNED" not in out
