import pytest
from rich.console import Console

from multiai.accounts.models import AuthType, Provider
from multiai.cli.context import new_context
from multiai.cli.dashboard import Dashboard
from multiai.security import Secret
from tests.conftest import VALID_CLAUDE_KEY, VALID_CLAUDE_KEY_2, VALID_GEMINI_KEY


@pytest.fixture
def dash(cli_env):
    ctx = new_context()
    console = Console(record=True, width=160, force_terminal=False)
    d = Dashboard(ctx, console)
    yield d
    ctx.close()


def text(d):
    d.console.print(d.render())
    return d.console.export_text(clear=True)


def test_empty_dashboard(dash):
    out = text(dash)
    assert "Getting started" in out
    assert "no accounts" in out


def test_dashboard_shows_accounts_and_details(dash):
    m = dash.mgr
    m.add_account(Provider.CLAUDE, AuthType.API_KEY, name="work", secret=Secret(VALID_CLAUDE_KEY))
    m.add_account(Provider.GEMINI, AuthType.API_KEY, name="g1", secret=Secret(VALID_GEMINI_KEY))
    out = text(dash)
    assert "work" in out and "g1" in out
    assert "valid" in out
    assert "claude-opus-5-5" in out or "gemini-3-pro" in out
    assert "Provider usage & billing" in out
    for secret in (VALID_CLAUDE_KEY, VALID_GEMINI_KEY):
        assert secret not in out


def test_dashboard_actions(dash):
    m = dash.mgr
    m.add_account(Provider.CLAUDE, AuthType.API_KEY, name="a1", secret=Secret(VALID_CLAUDE_KEY))
    m.add_account(Provider.CLAUDE, AuthType.API_KEY, name="a2", secret=Secret(VALID_CLAUDE_KEY_2))
    numbering = dash._numbering()
    a2_num = next(n for i, n in numbering.items() if m.store.get(i).name == "a2")
    assert dash._act(str(a2_num))
    assert dash._act("s")
    assert m.active_account(Provider.CLAUDE).name == "a2"
    assert dash._act("d")
    assert m.default_account(Provider.CLAUDE).name == "a2"
    assert dash._act("v")
    assert "valid" in dash.message.plain
    assert dash._act("m")
    assert "models fetched" in dash.message.plain
    assert dash._act("a")
    assert dash._act("99") and "No account" in dash.message.plain
    assert dash._act("zz") and "Unknown" in dash.message.plain
    assert dash._act("q") is False
