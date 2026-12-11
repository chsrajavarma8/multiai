import subprocess

import pytest
from typer.testing import CliRunner

from multiai import UPDATE_URL, __version__
from multiai.cli import commands
from multiai.cli.commands import _version_tuple, app
from tests.conftest import VALID_CLAUDE_KEY

runner = CliRunner()


@pytest.fixture(autouse=True)
def _env(cli_env, monkeypatch):
    # Never touch the real shell profile or network from these tests.
    monkeypatch.setattr("multiai.cli.shell.profile_targets", lambda shell: [])
    return cli_env


def test_version_tuple():
    assert _version_tuple("1.10.0") > _version_tuple("1.9.9")
    assert _version_tuple("2.0") > _version_tuple("1.99.99")
    assert _version_tuple("1.2.0rc1") == (1, 2, 0)


def test_doctor_offline_ok():
    runner.invoke(app, ["add", "claude", "--key-stdin"], input=VALID_CLAUDE_KEY)
    r = runner.invoke(app, ["doctor", "--offline"])
    assert r.exit_code == 0, r.output
    assert "MultiAI doctor" in r.output
    assert "Key storage" in r.output and "Accounts" in r.output
    assert VALID_CLAUDE_KEY not in r.output


def test_doctor_reports_update(monkeypatch):
    monkeypatch.setattr(commands, "_latest_version", lambda timeout=5.0: "99.0.0")
    r = runner.invoke(app, ["doctor"], env={"COLUMNS": "250"})
    flat = " ".join(r.output.split())
    assert "99.0.0 is available" in flat and "multiai update" in flat


def test_doctor_flags_missing_terminal_account():
    r = runner.invoke(app, ["doctor", "--offline"], env={"MULTIAI_CLAUDE_ACCOUNT": "ghost"})
    assert r.exit_code == 1
    assert "multiai unuse claude" in r.output


def test_update_check(monkeypatch):
    monkeypatch.setattr(commands, "_latest_version", lambda timeout=5.0: __version__)
    r = runner.invoke(app, ["update", "--check"])
    assert r.exit_code == 0 and "latest version" in r.output
    monkeypatch.setattr(commands, "_latest_version", lambda timeout=5.0: "99.0.0")
    r = runner.invoke(app, ["update", "--check"])
    assert "Update available" in r.output


def test_update_runs_pip_from_github(monkeypatch):
    monkeypatch.setattr(commands, "_latest_version", lambda timeout=5.0: "99.0.0")
    calls = []

    def fake_run(cmd, check=False):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(commands, "_move_running_launchers", lambda: [])
    r = runner.invoke(app, ["update"])
    assert r.exit_code == 0, r.output
    assert len(calls) == 2 and all(UPDATE_URL in c for c in calls)
    assert "--no-deps" in calls[0]


def test_update_offline_fails_cleanly(monkeypatch):
    monkeypatch.setattr(commands, "_latest_version", lambda timeout=5.0: None)
    r = runner.invoke(app, ["update"])
    assert r.exit_code == 1 and "Could not reach GitHub" in r.output


def test_windows_launcher_move_and_restore(tmp_path, monkeypatch):
    monkeypatch.setattr(commands, "_scripts_dir", lambda: tmp_path)
    monkeypatch.setattr(commands.sys, "platform", "win32")
    exe = tmp_path / "multiai.exe"
    exe.write_text("old launcher")
    moved = commands._move_running_launchers()
    assert not exe.exists() and len(moved) == 1
    commands._restore_launchers(moved)  # pip failed: put the old one back
    assert exe.read_text() == "old launcher"
    moved = commands._move_running_launchers()
    exe.write_text("new launcher")  # pip succeeded
    commands._restore_launchers(moved)
    assert exe.read_text() == "new launcher"
    commands._cleanup_old_launchers()
    assert [p.name for p in tmp_path.iterdir()] == ["multiai.exe"]


def test_update_reports_launcher_locked_by_other_window(tmp_path, monkeypatch):
    monkeypatch.setattr(commands, "_scripts_dir", lambda: tmp_path)
    monkeypatch.setattr(commands.sys, "platform", "win32")
    (tmp_path / "multiai.exe").write_text("launcher")

    def locked(self, target):
        raise PermissionError("in use")

    monkeypatch.setattr(type(tmp_path), "replace", locked)
    with pytest.raises(commands.ConfigError, match="open in another window"):
        commands._move_running_launchers()
