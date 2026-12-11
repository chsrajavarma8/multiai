"""Interactive Rich dashboard.

Renders Gemini and Claude accounts side by side, the active/default markers,
authentication status, configuration, cached models and usage information,
and offers single-key actions (select, switch, default, verify, models).
"""

from __future__ import annotations

from datetime import UTC, datetime

from rich.columns import Columns
from rich.console import Console, Group, RenderableType
from rich.panel import Panel
from rich.prompt import Prompt
from rich.rule import Rule
from rich.table import Table
from rich.text import Text

from multiai import __version__
from multiai.accounts.models import Account, Provider
from multiai.cli.context import AppContext
from multiai.cli.ui import PROVIDER_STYLE, account_detail_panel, accounts_table, status_text
from multiai.errors import MultiAIError

HELP = (
    "[bold]#[/bold] select  [bold]s[/bold] switch to selected  [bold]d[/bold] make default  "
    "[bold]v[/bold] verify selected  [bold]a[/bold] verify all  [bold]m[/bold] fetch models  "
    "[bold]r[/bold] refresh  [bold]q[/bold] quit"
)


class Dashboard:
    def __init__(self, ctx: AppContext, console: Console) -> None:
        self.ctx = ctx
        self.console = console
        self.mgr = ctx.manager
        self.selected_id: str | None = None
        self.message: Text | None = None

    # ------------------------------------------------------------------ data
    def _ordered(self) -> list[Account]:
        return [a for p in Provider for a in self.mgr.list_accounts(p)]

    def _numbering(self) -> dict[str, int]:
        return {a.id: i for i, a in enumerate(self._ordered(), start=1)}

    def _selected(self) -> Account | None:
        if self.selected_id:
            account = self.mgr.store.get(self.selected_id)
            if account:
                return account
        for p in Provider:
            active = self.mgr.active_account(p, strict=False)
            if active:
                return active
        return None

    # ------------------------------------------------------------------ rendering
    def render(self) -> RenderableType:
        active = {
            p: (a.id if (a := self.mgr.active_account(p, strict=False)) else None) for p in Provider
        }
        default = {p: (a.id if (a := self.mgr.default_account(p)) else None) for p in Provider}
        numbering = self._numbering()

        header = Table.grid(expand=True)
        header.add_column()
        header.add_column(justify="right")
        header.add_row(
            Text.assemble(("MultiAI Account Manager", "bold magenta"), f"  v{__version__}"),
            Text(
                f"{self.mgr.credentials.describe()}  ·  "
                f"{datetime.now(UTC).astimezone().strftime('%H:%M:%S')}",
                style="dim",
            ),
        )

        provider_panels = []
        for p in Provider:
            accounts = self.mgr.list_accounts(p)
            table = accounts_table(
                accounts, active, default, show_provider=False, numbering=numbering
            )
            act = self.mgr.active_account(p, strict=False)
            subtitle = (
                Text.assemble(
                    "active: ", (act.name, "bold"), " ", status_text(act.status, act.auth_type)
                )
                if act
                else Text("no active account", style="dim")
            )
            provider_panels.append(
                Panel(
                    table,
                    title=Text(p.display_name, style=PROVIDER_STYLE[p]),
                    subtitle=subtitle,
                    border_style=PROVIDER_STYLE[p].split()[-1],
                    expand=True,
                )
            )

        selected = self._selected()
        if selected:
            detail: RenderableType = account_detail_panel(
                self.mgr,
                selected,
                self.mgr.has_credential(selected),
                models_limit=self.ctx.settings.dashboard_models_limit,
            )
        else:
            detail = Panel(
                "No accounts yet.\n\nAdd one with [bold]multiai account add gemini[/bold] or "
                "[bold]multiai account add claude[/bold].",
                title="Getting started",
                border_style="cyan",
            )

        parts: list[RenderableType] = [
            Panel(header, border_style="magenta"),
            Columns(provider_panels, equal=True, expand=True),
            detail,
        ]
        if self.message is not None:
            parts.append(self.message)
        parts.append(Rule(style="dim"))
        parts.append(Text.from_markup(HELP))
        return Group(*parts)

    # ------------------------------------------------------------------ actions
    def _act(self, key: str) -> bool:
        """Handle one keystroke. Returns False to quit."""
        key = key.strip()
        self.message = None
        if key in ("q", "quit", "exit"):
            return False
        if key in ("r", ""):
            return True
        if key.isdigit():
            ordered = self._ordered()
            idx = int(key)
            if 1 <= idx <= len(ordered):
                self.selected_id = ordered[idx - 1].id
            else:
                self.message = Text(f"No account #{idx}", style="yellow")
            return True

        selected = self._selected()
        if key == "a":
            for account in self._ordered():
                with self.console.status(f"Verifying {account.ref}..."):
                    self.mgr.verify(account)
            self.message = Text("All accounts verified.", style="green")
            return True
        if selected is None:
            self.message = Text("Select an account first.", style="yellow")
            return True
        if key == "s":
            self.mgr.switch(selected.provider, selected.name)
            self.message = Text(
                f"Switched {selected.provider.value} to {selected.name}.", style="green"
            )
        elif key == "d":
            self.mgr.set_default(selected)
            self.message = Text(f"{selected.ref} is now the default.", style="green")
        elif key == "v":
            with self.console.status(f"Verifying {selected.ref}..."):
                result = self.mgr.verify(selected)
            self.message = Text.assemble(
                f"{selected.ref}: ",
                status_text(result.status, selected.auth_type),
                f" {result.detail}",
            )
        elif key == "m":
            with self.console.status(f"Fetching models for {selected.ref}..."):
                models = self.mgr.list_models(selected)
            self.message = Text(f"{len(models)} models fetched for {selected.ref}.", style="green")
        else:
            self.message = Text(f"Unknown command {key!r}.", style="yellow")
        return True

    def run(self, interactive: bool = True) -> None:
        if not interactive:
            self.console.print(self.render())
            return
        while True:
            self.console.clear()
            self.console.print(self.render())
            try:
                key = Prompt.ask(
                    "[bold]>[/bold]", console=self.console, default="r", show_default=False
                )
            except (EOFError, KeyboardInterrupt):
                break
            try:
                if not self._act(key.lower()):
                    break
            except MultiAIError as exc:
                self.message = Text(f"Error: {exc}", style="red")
