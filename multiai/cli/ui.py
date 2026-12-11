"""Shared Rich rendering helpers."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from multiai.accounts.models import Account, AuthStatus, AuthType, Provider

if TYPE_CHECKING:
    from multiai.accounts.manager import AccountManager

console = Console(highlight=False)
err_console = Console(stderr=True, highlight=False)

PROVIDER_STYLE = {
    Provider.GEMINI: "bold blue",
    Provider.CLAUDE: "bold dark_orange",
    Provider.CODEX: "bold green",
}

STATUS_STYLE = {
    AuthStatus.VALID: ("✔ valid", "green"),
    AuthStatus.INVALID: ("✘ invalid", "red"),
    AuthStatus.ERROR: ("! error", "yellow"),
    AuthStatus.UNVERIFIED: ("? unverified", "dim"),
    AuthStatus.MISSING_CREDENTIAL: ("✘ missing", "red"),
    AuthStatus.EXTERNAL: ("↗ official CLI", "cyan"),
}


def status_text(status: AuthStatus, auth: AuthType | None = None) -> Text:
    label, style = STATUS_STYLE[status]
    if auth is AuthType.CLI_PROFILE:  # subscription / Google login through an official CLI
        label = {
            AuthStatus.VALID: "✔ signed in",
            AuthStatus.MISSING_CREDENTIAL: "✘ not signed in",
        }.get(status, label)
    return Text(label, style=style)


def provider_text(provider: Provider) -> Text:
    return Text(provider.value, style=PROVIDER_STYLE[provider])


def humanize(dt: datetime | None) -> str:
    if dt is None:
        return "never"
    delta = datetime.now(UTC) - dt
    seconds = int(delta.total_seconds())
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        return f"{seconds // 60}m ago"
    if seconds < 86400:
        return f"{seconds // 3600}h ago"
    return f"{seconds // 86400}d ago"


def markers(account: Account, active_id: str | None, default_id: str | None) -> Text:
    text = Text()
    text.append("●" if account.id == active_id else " ", style="bold green")
    text.append("★" if account.id == default_id else " ", style="yellow")
    return text


def accounts_table(
    accounts: list[Account],
    active_ids: dict[Provider, str | None],
    default_ids: dict[Provider, str | None],
    *,
    title: str | None = None,
    show_provider: bool = True,
    numbering: dict[str, int] | None = None,
) -> Table:
    table = Table(title=title, title_justify="left", expand=True, pad_edge=False)
    if numbering is not None:
        table.add_column("#", justify="right", style="dim", width=3)
    table.add_column("", width=2, no_wrap=True)
    if show_provider:
        table.add_column("Provider")
    table.add_column("Name", style="bold")
    table.add_column("Auth")
    table.add_column("Status")
    table.add_column("Verified")
    table.add_column("Models", justify="right")
    for account in accounts:
        row: list = []
        if numbering is not None:
            row.append(str(numbering.get(account.id, "")))
        row.append(
            markers(account, active_ids.get(account.provider), default_ids.get(account.provider))
        )
        if show_provider:
            row.append(provider_text(account.provider))
        row += [
            account.name,
            account.auth_type.value,
            status_text(account.status, account.auth_type),
            humanize(account.last_verified_at),
            str(len(account.models)) if account.models else "-",
        ]
        table.add_row(*row)
    if not accounts:
        cells = [""] * len(table.columns)
        name_col = next(i for i, c in enumerate(table.columns) if c.header == "Name")
        cells[name_col] = "[dim]no accounts[/dim]"
        table.add_row(*cells)
    table.caption = "● active   ★ default"
    table.caption_justify = "left"
    return table


def account_detail_panel(
    mgr: AccountManager, account: Account, has_cred: bool, models_limit: int = 8
) -> Panel:
    impl = mgr.provider(account.provider)
    grid = Table.grid(padding=(0, 2))
    grid.add_column(style="bold", no_wrap=True)
    grid.add_column()
    grid.add_row("Provider", provider_text(account.provider))
    grid.add_row("Auth", impl.auth_method(account.auth_type).title)
    grid.add_row("Status", status_text(account.status, account.auth_type))
    if account.status_detail:
        grid.add_row("", f"[dim]{account.status_detail}[/dim]")
    if account.auth_type.stores_secret:
        grid.add_row(
            "Credential",
            "stored in " + mgr.credentials.describe() if has_cred else "[red]missing[/red]",
        )
    if account.auth_type is AuthType.CLI_PROFILE:
        grid.add_row("Profile dir", str(mgr.profile_dir(account)))
    grid.add_row("Created", account.created_at.strftime("%Y-%m-%d %H:%M UTC"))
    grid.add_row("Last verified", humanize(account.last_verified_at))
    for key, value in sorted(account.settings.items()):
        grid.add_row(f"⚙ {key}", value)
    grid.add_row("Env vars", ", ".join(impl.env_var_names(account)) or "-")
    if account.models:
        shown = account.models[:models_limit]
        more = len(account.models) - len(shown)
        grid.add_row(
            "Models",
            ", ".join(shown)
            + (f" [dim](+{more} more)[/dim]" if more > 0 else "")
            + f"\n[dim]fetched {humanize(account.models_fetched_at)}[/dim]",
        )
    usage = (
        f"Launched via multiai exec: {account.use_count}x, last {humanize(account.last_used_at)}"
    )
    if account.rate_limits:
        usage += "\n" + "\n".join(f"{k}: {v}" for k, v in sorted(account.rate_limits.items()))
    usage += f"\nProvider usage & billing: {impl.usage_url}"
    grid.add_row("Usage", usage)
    return Panel(grid, title=f"[bold]{account.ref}[/bold]", border_style="cyan", expand=True)
