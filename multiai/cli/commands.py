"""Typer command definitions."""

from __future__ import annotations

import contextlib
import functools
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any, TypeVar

import typer
from rich.panel import Panel
from rich.table import Table

from multiai import __version__
from multiai.accounts.models import Account, AuthStatus, AuthType, Provider
from multiai.auth.authentication import (
    SecretSource,
    child_environment,
    read_secret,
    run_official_cli,
)
from multiai.cli.context import AppContext, new_context
from multiai.cli.ui import (
    account_detail_panel,
    accounts_table,
    console,
    err_console,
    provider_text,
    status_text,
)
from multiai.config.settings import VALID_BACKENDS, load_settings, save_settings
from multiai.errors import AccountNotFoundError, ConfigError, CredentialError, MultiAIError
from multiai.security import Secret

app = typer.Typer(
    name="multiai",
    help="MultiAI Account Manager - manage multiple Claude, Codex (OpenAI) and Gemini accounts.",
    no_args_is_help=True,
    rich_markup_mode="rich",
    # Never render local variables in tracebacks: they could contain secrets.
    pretty_exceptions_enable=False,
    context_settings={"help_option_names": ["-h", "--help"]},
)
account_app = typer.Typer(help="Add, remove, switch and configure accounts.", no_args_is_help=True)
app.add_typer(account_app, name="account")

F = TypeVar("F", bound=Callable[..., Any])


def handle_errors(func: F) -> F:
    """Convert expected errors into clean messages and exit codes."""

    @functools.wraps(func)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return func(*args, **kwargs)
        except MultiAIError as exc:
            err_console.print(f"[bold red]Error:[/bold red] {exc}")
            raise typer.Exit(exc.exit_code) from None
        except KeyboardInterrupt:
            err_console.print("[yellow]Aborted.[/yellow]")
            raise typer.Exit(130) from None

    return wrapper  # type: ignore[return-value]


def _ctx() -> AppContext:
    return new_context()


# ----------------------------------------------------------------------------- options
ProviderOpt = Annotated[
    Provider | None,
    typer.Option(
        "--provider", "-p", help="Limit to / disambiguate by provider.", show_default=False
    ),
]
JsonOpt = Annotated[bool, typer.Option("--json", help="Machine-readable JSON output.")]

SOURCE_LABEL = {
    "terminal": "this terminal",
    "global": "all terminals",
    "default": "default",
}


def _version_callback(value: bool) -> None:
    if value:
        console.print(f"multiai-manager {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: Annotated[
        bool,
        typer.Option(
            "--version", "-V", callback=_version_callback, is_eager=True, help="Show version."
        ),
    ] = False,
) -> None:
    """MultiAI Account Manager."""


def _parse_settings(pairs: list[str] | None) -> dict[str, str]:
    result: dict[str, str] = {}
    for pair in pairs or []:
        key, sep, value = pair.partition("=")
        if not sep or not key.strip():
            raise ConfigError(f"Expected KEY=VALUE, got {pair!r}")
        result[key.strip()] = value.strip()
    return result


def _secret_source(key_stdin: bool, key_env: str | None) -> SecretSource:
    if key_stdin and key_env:
        raise ConfigError("Use only one of --key-stdin and --key-env.")
    if key_stdin:
        return SecretSource.STDIN
    if key_env:
        return SecretSource.ENV
    return SecretSource.PROMPT


def _emit_json(data: Any) -> None:
    typer.echo(json.dumps(data, indent=2, sort_keys=True))


# ----------------------------------------------------------------------------- init
@app.command()
@handle_errors
def init(
    backend: Annotated[
        str | None,
        typer.Option(
            "--backend",
            "-b",
            help=f"Credential backend: {' | '.join(VALID_BACKENDS)}.",
            show_default=False,
        ),
    ] = None,
) -> None:
    """Create the configuration and check that secure credential storage works."""
    settings = load_settings()
    if backend:
        if backend not in VALID_BACKENDS:
            raise ConfigError(f"--backend must be one of: {', '.join(VALID_BACKENDS)}")
        settings.credential_backend = backend
    created = not settings.paths.config_file.exists()
    if created or backend:
        save_settings(settings)
    settings.paths.ensure()

    ctx = AppContext(settings=settings)
    try:
        backend_impl = ctx.backend
        probe_key, probe_val = "multiai:probe", "ok"
        backend_impl.set(probe_key, probe_val)
        ok = backend_impl.get(probe_key) == probe_val
        backend_impl.delete(probe_key)
        if not ok:
            raise CredentialError("Credential backend round-trip check failed.")
        _ = ctx.store  # creates the database
    finally:
        ctx.close()

    grid = Table.grid(padding=(0, 2))
    grid.add_column(style="bold")
    grid.add_column()
    grid.add_row("Config file", str(settings.paths.config_file))
    grid.add_row("Database", str(settings.paths.database))
    grid.add_row("Credentials", backend_impl.describe())
    grid.add_row("Profiles", str(settings.paths.profiles_dir))
    console.print(
        Panel(grid, title="[bold green]MultiAI initialised[/bold green]", border_style="green")
    )
    console.print(
        "Next steps:\n"
        "  multiai providers                 [dim]# supported authentication methods[/dim]\n"
        "  multiai account add gemini        [dim]# add a Gemini API key[/dim]\n"
        "  multiai account add claude        [dim]# add a Claude API key[/dim]\n"
        "  multiai dashboard                 [dim]# interactive overview[/dim]"
    )


# ----------------------------------------------------------------------------- providers
@app.command()
@handle_errors
def providers(provider: ProviderOpt = None) -> None:
    """Show officially supported authentication methods per provider."""
    from multiai.providers import build_providers

    impls = build_providers()
    for p, impl in impls.items():
        if provider and p is not provider:
            continue
        table = Table(
            title=f"{p.display_name}  ([bold]{p.value}[/bold])", title_justify="left", expand=True
        )
        table.add_column("--auth", style="bold", no_wrap=True)
        table.add_column("Method")
        table.add_column("Multiple accounts")
        table.add_column("How to get it")
        for m in impl.auth_methods:
            table.add_row(
                m.auth_type.value,
                f"[bold]{m.title}[/bold]\n{m.summary}",
                m.multi_account,
                m.how_to_obtain,
            )
        console.print(table)
    console.print(
        "[dim]Consumer subscriptions (Claude Pro/Max, Google AI Pro/Ultra) do not include API "
        "access. Their logins belong to the official CLIs and are only used via 'cli-profile' "
        "accounts, where the official CLI performs the login.[/dim]"
    )


# ----------------------------------------------------------------------------- status
@app.command()
@handle_errors
def status(as_json: JsonOpt = False) -> None:
    """Summary of accounts, active selections and credential storage."""
    ctx = _ctx()
    try:
        mgr = ctx.manager
        summary: dict[str, Any] = {"providers": {}}
        for p in Provider:
            accounts = mgr.list_accounts(p)
            active = mgr.active_account(p, strict=False)
            default = mgr.default_account(p)
            summary["providers"][p.value] = {
                "accounts": len(accounts),
                "active": active.name if active else None,
                "active_source": mgr.active_source(p) if active else None,
                "default": default.name if default else None,
                "active_status": active.status.value if active else None,
                "valid": sum(a.status is AuthStatus.VALID for a in accounts),
            }
        summary["credential_backend"] = ctx.credentials.describe()
        summary["data_dir"] = str(ctx.settings.paths.data_dir)
        if as_json:
            _emit_json(summary)
            return

        table = Table(title="MultiAI status", title_justify="left", expand=True)
        for col in ("Provider", "Accounts", "Active", "Default", "Status"):
            table.add_column(col)
        for p in Provider:
            info = summary["providers"][p.value]
            active = mgr.active_account(p, strict=False)
            source = (
                f" [dim]({SOURCE_LABEL[info['active_source']]})[/dim]"
                if info["active_source"]
                else ""
            )
            table.add_row(
                provider_text(p),
                str(info["accounts"]),
                (info["active"] or "[dim]-[/dim]") + source,
                info["default"] or "[dim]-[/dim]",
                status_text(active.status, active.auth_type) if active else "[dim]-[/dim]",
            )
        console.print(table)
        console.print(f"[bold]Credentials:[/bold] {summary['credential_backend']}")
        console.print(f"[bold]Data dir:[/bold]    {summary['data_dir']}")
    finally:
        ctx.close()


# ----------------------------------------------------------------------------- account add
@account_app.command("add")
@handle_errors
def account_add(
    provider: Annotated[Provider, typer.Argument(help="gemini or claude")],
    name: Annotated[
        str | None, typer.Option("--name", "-n", help="Account name (default: account-N).")
    ] = None,
    auth: Annotated[
        AuthType | None,
        typer.Option(
            "--auth",
            "-a",
            help="api-key, vertex (gemini) or cli-profile (Claude Pro/Max, Google login). "
            "Asked interactively when omitted.",
            show_default=False,
        ),
    ] = None,
    subscription: Annotated[
        bool,
        typer.Option(
            "--subscription",
            "--pro",
            help="Claude Pro/Max (or Google login for Gemini): same as --auth cli-profile.",
        ),
    ] = False,
    key_stdin: Annotated[
        bool, typer.Option("--key-stdin", help="Read the API key from standard input.")
    ] = False,
    key_env: Annotated[
        str | None,
        typer.Option("--key-env", help="Read the API key from this environment variable."),
    ] = None,
    settings: Annotated[
        list[str] | None,
        typer.Option("--set", "-s", help="Account setting KEY=VALUE (repeatable)."),
    ] = None,
    make_default: Annotated[
        bool, typer.Option("--default", help="Make this the provider's default account.")
    ] = False,
    verify: Annotated[
        bool | None,
        typer.Option("--verify/--no-verify", help="Check the credential with the provider."),
    ] = None,
    login: Annotated[
        bool, typer.Option("--login", help="For cli-profile: launch the official CLI to log in.")
    ] = False,
) -> None:
    """Add a Gemini or Claude account.

    API keys are read from a hidden prompt (default), --key-stdin or --key-env.
    They are never accepted as command-line arguments.
    """
    ctx = _ctx()
    try:
        mgr = ctx.manager
        impl = mgr.provider(provider)
        if subscription:
            if auth not in (None, AuthType.CLI_PROFILE):
                raise ConfigError("--subscription cannot be combined with --auth " + auth.value)
            auth = AuthType.CLI_PROFILE
        if auth is None:
            auth = _ask_auth_type(provider, key_given=bool(key_stdin or key_env))
            if auth is AuthType.CLI_PROFILE and not login and _interactive():
                login = True  # interactive users want to log in right away
            if name is None and _interactive():
                name = _ask_name(mgr, provider, auth)
        method = impl.auth_method(auth)
        if provider is Provider.GEMINI and auth is AuthType.CLI_PROFILE:
            err_console.print(
                "[yellow]Note:[/yellow] since 18 June 2026 Gemini CLI only accepts Google sign-in "
                "from work/school accounts with a Gemini Code Assist licence. Personal accounts "
                "and Google AI Pro/Ultra should use an API key: multiai add gemini --auth api-key"
            )
        should_verify = ctx.settings.verify_on_add if verify is None else verify

        secret: Secret | None = None
        if auth.stores_secret:
            source = _secret_source(key_stdin, key_env)
            if source is SecretSource.PROMPT:
                console.print(f"[dim]{method.how_to_obtain}[/dim]")
            secret = read_secret(source, prompt=f"{provider.display_name} API key", env_var=key_env)
        elif key_stdin or key_env:
            raise ConfigError(f"{auth.value} accounts do not take an API key.")

        with (
            console.status("Verifying with provider...", spinner="dots")
            if (should_verify and auth is not AuthType.CLI_PROFILE)
            else contextlib.nullcontext()
        ):
            result = mgr.add_account(
                provider,
                auth,
                name=name,
                secret=secret,
                settings=_parse_settings(settings),
                verify=should_verify,
                make_default=make_default,
            )
        account = result.account
        if result.warning:
            err_console.print(f"[yellow]Warning:[/yellow] {result.warning}")
        fp = f" (key {secret.fingerprint})" if secret else ""
        console.print(f"[green]✔[/green] Added [bold]{account.ref}[/bold] [{auth.value}]{fp}")
        if result.verification and auth is not AuthType.CLI_PROFILE:
            console.print("  ", status_text(account.status), f" {account.status_detail}")
        default = mgr.default_account(provider)
        if default and default.id == account.id:
            console.print(f"  Default {provider.value} account is now [bold]{account.name}[/bold]")

        if auth is AuthType.CLI_PROFILE:
            if login:
                _launch_login(ctx, account)
            else:
                console.print(
                    f"  Log in with the official CLI: [bold]multiai account login "
                    f"{account.ref}[/bold]"
                )
    finally:
        ctx.close()


def _ask_name(mgr, provider: Provider, auth: AuthType) -> str:
    from rich.prompt import Prompt

    from multiai.accounts.models import validate_name
    from multiai.errors import InvalidNameError

    base = {AuthType.CLI_PROFILE: "pro", AuthType.API_KEY: "api", AuthType.VERTEX: "gcp"}[auth]
    suggestion, n = base, 2
    while mgr.store.find(provider, suggestion):
        suggestion, n = f"{base}-{n}", n + 1
    while True:
        answer = Prompt.ask(
            "Name for this account (you'll type it, e.g. 'multiai use NAME')",
            default=suggestion,
            console=console,
        )
        try:
            name = validate_name(answer)
        except InvalidNameError as exc:
            console.print(f"[red]{exc}[/red]")
            continue
        if mgr.store.find(provider, name):
            console.print(f"[red]You already have a {provider.value} account named {name!r}.[/red]")
            continue
        return name


def _interactive() -> bool:
    return sys.stdin.isatty()


def _ask_auth_type(provider: Provider, *, key_given: bool) -> AuthType:
    """Ask how to sign in, in plain words. Non-interactive runs default to an API key."""
    if key_given or not _interactive():
        return AuthType.API_KEY
    from rich.prompt import Prompt

    if provider is Provider.CLAUDE:
        options = [
            (
                "1",
                AuthType.CLI_PROFILE,
                "Claude Pro / Max / Team subscription",
                "use Claude Code in the terminal with your subscription; you log in in the browser",
            ),
            (
                "2",
                AuthType.API_KEY,
                "Claude API key (sk-ant-...)",
                "pay-as-you-go key from platform.claude.com, for scripts and apps",
            ),
        ]
    elif provider is Provider.CODEX:
        options = [
            (
                "1",
                AuthType.CLI_PROFILE,
                "ChatGPT plan (Plus / Pro / Business)",
                "use Codex in the terminal with your ChatGPT plan; you sign in in the browser",
            ),
            (
                "2",
                AuthType.API_KEY,
                "OpenAI API key (sk-...)",
                "usage-based key from platform.openai.com, for scripts and apps",
            ),
        ]
    else:
        options = [
            (
                "1",
                AuthType.API_KEY,
                "Gemini API key (AIza...) - recommended",
                "free tier available at aistudio.google.com/apikey; works with Gemini CLI",
            ),
            (
                "2",
                AuthType.CLI_PROFILE,
                "Google sign-in (work/school Gemini Code Assist licence only)",
                "personal Google accounts and Google AI Pro/Ultra can no longer sign in to "
                "Gemini CLI (since 18 June 2026)",
            ),
            ("3", AuthType.VERTEX, "Google Cloud Vertex AI", "for Google Cloud projects"),
        ]
    console.print(f"How do you want to use [bold]{provider.display_name}[/bold]?")
    for key, _auth, title, detail in options:
        console.print(f"  [bold]{key}[/bold]  {title}")
        console.print(f"     [dim]{detail}[/dim]")
    choice = Prompt.ask("Choose", choices=[o[0] for o in options], default="1", console=console)
    return next(a for k, a, *_ in options if k == choice)


# ----------------------------------------------------------------------------- list/current
@account_app.command("list")
@handle_errors
def account_list(provider: ProviderOpt = None, as_json: JsonOpt = False) -> None:
    """List configured accounts."""
    ctx = _ctx()
    try:
        mgr = ctx.manager
        accounts = mgr.list_accounts(provider)
        active = {
            p: (a.id if (a := mgr.active_account(p, strict=False)) else None) for p in Provider
        }
        default = {p: (a.id if (a := mgr.default_account(p)) else None) for p in Provider}
        if as_json:
            data = []
            for a in accounts:
                d = a.to_public_dict()
                d["active"] = a.id == active[a.provider]
                d["default"] = a.id == default[a.provider]
                data.append(d)
            _emit_json(data)
            return
        console.print(accounts_table(accounts, active, default, title="Accounts"))
    finally:
        ctx.close()


@account_app.command("current")
@handle_errors
def account_current(provider: ProviderOpt = None, as_json: JsonOpt = False) -> None:
    """Show the active account for each provider."""
    ctx = _ctx()
    try:
        mgr = ctx.manager
        data = {}
        for p in Provider:
            if provider and p is not provider:
                continue
            pinned = mgr.terminal_account_name(p)
            a = mgr.active_account(p, strict=False)
            if pinned and (a is None or a.name.lower() != pinned.lower()):
                err_console.print(
                    f"[yellow]Note:[/yellow] this terminal is set to {p.value} account "
                    f"{pinned!r}, which no longer exists. Run: multiai unuse {p.value}"
                )
                a = None
            data[p.value] = {**a.to_public_dict(), "source": mgr.active_source(p)} if a else None
        if as_json:
            _emit_json(data)
            return
        for p_name, info in data.items():
            p = Provider(p_name)
            if info is None:
                console.print(provider_text(p), " [dim]no account configured[/dim]")
            else:
                console.print(
                    provider_text(p),
                    f" [bold]{info['name']}[/bold] [{info['auth_type']}] ",
                    status_text(AuthStatus(info["status"]), AuthType(info["auth_type"])),
                    f" [dim]({SOURCE_LABEL[info['source']]})[/dim]",
                )
    finally:
        ctx.close()


# ----------------------------------------------------------------------------- switch/default
@account_app.command("switch")
@handle_errors
def account_switch(
    provider: Annotated[Provider, typer.Argument(help="gemini or claude")],
    name: Annotated[str, typer.Argument(help="Account name")],
) -> None:
    """Make an account active in ALL terminals (use 'multiai use' for just this one)."""
    ctx = _ctx()
    try:
        account = ctx.manager.switch(provider, name)
        console.print(
            f"[green]✔[/green] Active {provider.value} account: [bold]{account.name}[/bold]"
        )
        console.print("[dim]Applies to all terminals that have not chosen their own account.[/dim]")
        pinned = ctx.manager.terminal_account_name(provider)
        if pinned:
            err_console.print(
                f"[yellow]Note:[/yellow] this terminal uses {pinned!r} (multiai use). "
                f"Run [bold]multiai unuse {provider.value}[/bold] to follow the global choice."
            )
    finally:
        ctx.close()


@account_app.command("default")
@handle_errors
def account_default(
    provider: Annotated[Provider, typer.Argument(help="gemini or claude")],
    name: Annotated[str, typer.Argument(help="Account name")],
) -> None:
    """Set the provider's default account (used when nothing has been switched)."""
    ctx = _ctx()
    try:
        account = ctx.manager.resolve(name, provider)
        ctx.manager.set_default(account)
        console.print(
            f"[green]✔[/green] Default {provider.value} account: [bold]{account.name}[/bold]"
        )
    finally:
        ctx.close()


# ----------------------------------------------------------------------------- rename/remove
@account_app.command("rename")
@handle_errors
def account_rename(
    name: Annotated[str, typer.Argument(help="Current name (or provider/name)")],
    new_name: Annotated[str, typer.Argument(help="New name")],
    provider: ProviderOpt = None,
) -> None:
    """Rename an account. Credentials are unaffected."""
    ctx = _ctx()
    try:
        account = ctx.manager.resolve(name, provider)
        old = account.ref
        ctx.manager.rename(account, new_name)
        console.print(f"[green]✔[/green] Renamed {old} → [bold]{account.ref}[/bold]")
    finally:
        ctx.close()


@account_app.command("remove")
@handle_errors
def account_remove(
    name: Annotated[str, typer.Argument(help="Account name (or provider/name)")],
    provider: ProviderOpt = None,
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Do not ask for confirmation.")] = False,
    keep_profile: Annotated[
        bool,
        typer.Option("--keep-profile", help="Keep the official CLI's profile directory on disk."),
    ] = False,
) -> None:
    """Remove an account and delete its stored credential."""
    ctx = _ctx()
    try:
        account = ctx.manager.resolve(name, provider)
        if not yes:
            what = "its API key" if account.auth_type.stores_secret else "its metadata"
            if account.auth_type is AuthType.CLI_PROFILE and not keep_profile:
                what = "its official-CLI profile directory (this logs it out)"
            typer.confirm(f"Remove {account.ref} and {what}?", abort=True)
        ctx.manager.remove(account, delete_profile=not keep_profile)
        console.print(f"[green]✔[/green] Removed {account.ref}")
    finally:
        ctx.close()


# ----------------------------------------------------------------------------- show/set/unset
@account_app.command("show")
@handle_errors
def account_show(
    name: Annotated[str, typer.Argument(help="Account name (or provider/name)")],
    provider: ProviderOpt = None,
    as_json: JsonOpt = False,
) -> None:
    """Show an account's details and configuration (never the secret)."""
    ctx = _ctx()
    try:
        mgr = ctx.manager
        account = mgr.resolve(name, provider)
        impl = mgr.provider(account.provider)
        has_cred = mgr.has_credential(account)
        if as_json:
            data = account.to_public_dict()
            data["credential_stored"] = has_cred
            data["env_vars"] = impl.env_var_names(account)
            _emit_json(data)
            return
        console.print(account_detail_panel(mgr, account, has_cred, models_limit=20))
    finally:
        ctx.close()


@account_app.command("set")
@handle_errors
def account_set(
    name: Annotated[str, typer.Argument(help="Account name (or provider/name)")],
    key: Annotated[str, typer.Argument(help="Setting key, e.g. default_model")],
    value: Annotated[str, typer.Argument(help="Setting value")],
    provider: ProviderOpt = None,
) -> None:
    """Set an account-specific configuration value."""
    ctx = _ctx()
    try:
        account = ctx.manager.resolve(name, provider)
        ctx.manager.set_setting(account, key, value)
        console.print(f"[green]✔[/green] {account.ref}: {key} = {value}")
    finally:
        ctx.close()


@account_app.command("unset")
@handle_errors
def account_unset(
    name: Annotated[str, typer.Argument(help="Account name (or provider/name)")],
    key: Annotated[str, typer.Argument(help="Setting key")],
    provider: ProviderOpt = None,
) -> None:
    """Remove an account-specific configuration value."""
    ctx = _ctx()
    try:
        account = ctx.manager.resolve(name, provider)
        ctx.manager.unset_setting(account, key)
        console.print(f"[green]✔[/green] {account.ref}: {key} removed")
    finally:
        ctx.close()


# ----------------------------------------------------------------------------- verify/update-key
@account_app.command("verify")
@handle_errors
def account_verify(
    name: Annotated[
        str | None, typer.Argument(help="Account to verify (default: all active accounts)")
    ] = None,
    provider: ProviderOpt = None,
    all_accounts: Annotated[bool, typer.Option("--all", help="Verify every account.")] = False,
) -> None:
    """Check credentials with the provider's official API and refresh status."""
    ctx = _ctx()
    try:
        mgr = ctx.manager
        if name:
            targets = [mgr.resolve(name, provider)]
        elif all_accounts:
            targets = mgr.list_accounts(provider)
        else:
            targets = [
                a
                for p in Provider
                if (not provider or p is provider)
                if (a := mgr.active_account(p))
            ]
        if not targets:
            console.print("[dim]No accounts to verify.[/dim]")
            return
        failed = 0
        for account in targets:
            with console.status(f"Verifying {account.ref}...", spinner="dots"):
                result = mgr.verify(account)
            console.print(
                f"[bold]{account.ref:<28}[/bold] ",
                status_text(result.status, account.auth_type),
                f" [dim]{result.detail}[/dim]",
            )
            failed += result.status in (
                AuthStatus.INVALID,
                AuthStatus.MISSING_CREDENTIAL,
                AuthStatus.ERROR,
            )
        if failed:
            raise typer.Exit(2)
    finally:
        ctx.close()


@account_app.command("update-key")
@handle_errors
def account_update_key(
    name: Annotated[str, typer.Argument(help="Account name (or provider/name)")],
    provider: ProviderOpt = None,
    key_stdin: Annotated[bool, typer.Option("--key-stdin", help="Read key from stdin.")] = False,
    key_env: Annotated[
        str | None, typer.Option("--key-env", help="Read key from this environment variable.")
    ] = None,
    verify: Annotated[bool, typer.Option("--verify/--no-verify")] = True,
) -> None:
    """Replace (rotate) an account's API key."""
    ctx = _ctx()
    try:
        account = ctx.manager.resolve(name, provider)
        secret = read_secret(
            _secret_source(key_stdin, key_env),
            prompt=f"New API key for {account.ref}",
            env_var=key_env,
        )
        result = ctx.manager.update_secret(account, secret, verify=verify)
        if result.warning:
            err_console.print(f"[yellow]Warning:[/yellow] {result.warning}")
        console.print(f"[green]✔[/green] Updated key for {account.ref} ({secret.fingerprint})")
    finally:
        ctx.close()


# ----------------------------------------------------------------------------- login
def _launch_login(ctx: AppContext, account: Account) -> int:
    mgr = ctx.manager
    impl = mgr.provider(account.provider)
    env = child_environment(mgr.build_env([account]), scrub=mgr.scrub_vars())
    console.print(
        f"Launching the official [bold]{impl.cli_binary}[/bold] CLI with an isolated profile "
        f"for {account.ref}.\n[dim]Complete the login inside it "
        + {
            Provider.CLAUDE: "(type /login if not prompted), then exit",
            Provider.CODEX: "(choose 'Sign in with ChatGPT' in the browser)",
            Provider.GEMINI: "(choose 'Sign in with Google'), then exit",
        }[account.provider]
        + ". MultiAI never reads the resulting tokens.[/dim]"
    )
    code = run_official_cli(impl.cli_binary, env, list(impl.cli_login_args))
    result = mgr.verify(account)
    console.print(
        f"{account.ref}: ",
        status_text(result.status, account.auth_type),
        f" [dim]{result.detail}[/dim]",
    )
    if result.status is AuthStatus.VALID:
        console.print(
            f"Start it any time with: [bold]multiai {account.provider.value} {account.name}[/bold]"
        )
    return code


@account_app.command("login")
@handle_errors
def account_login(
    name: Annotated[str, typer.Argument(help="cli-profile account name (or provider/name)")],
    provider: ProviderOpt = None,
) -> None:
    """Log a cli-profile account in using the provider's official CLI."""
    ctx = _ctx()
    try:
        account = ctx.manager.resolve(name, provider)
        if account.auth_type is not AuthType.CLI_PROFILE:
            raise ConfigError(
                f"{account.ref} is a {account.auth_type.value} account; only cli-profile "
                "accounts log in through the official CLI."
            )
        raise typer.Exit(_launch_login(ctx, account))
    finally:
        ctx.close()


# ----------------------------------------------------------------------------- models
@app.command()
@handle_errors
def models(
    name: Annotated[
        str | None, typer.Argument(help="Account (default: active account of each provider)")
    ] = None,
    provider: ProviderOpt = None,
    cached: Annotated[
        bool, typer.Option("--cached", help="Show cached list, no API call.")
    ] = False,
    as_json: JsonOpt = False,
) -> None:
    """List the models available to an account (via the provider's official API)."""
    ctx = _ctx()
    try:
        mgr = ctx.manager
        if name:
            targets = [mgr.resolve(name, provider)]
        else:
            targets = [
                a
                for p in Provider
                if (not provider or p is provider)
                if (a := mgr.active_account(p))
            ]
        out: dict[str, list[str]] = {}
        for account in targets:
            if cached:
                out[account.ref] = list(account.models)
            else:
                with console.status(f"Fetching models for {account.ref}...", spinner="dots"):
                    out[account.ref] = [m.id for m in mgr.list_models(account)]
        if as_json:
            _emit_json(out)
            return
        for ref, ids in out.items():
            table = Table(title=f"Models for {ref} ({len(ids)})", title_justify="left")
            table.add_column("Model id")
            for model_id in ids:
                table.add_row(model_id)
            console.print(table)
    finally:
        ctx.close()


# ----------------------------------------------------------------------------- exec
@app.command(
    "exec",
    context_settings={"allow_extra_args": True, "ignore_unknown_options": True},
)
@handle_errors
def exec_command(
    command: Annotated[list[str], typer.Argument(help="Command to run, after '--'.")],
    provider: ProviderOpt = None,
    account: Annotated[
        str | None,
        typer.Option("--account", "-a", help="Use this account instead of the active one."),
    ] = None,
) -> None:
    """Run a command with the active account's credentials in its environment.

    Example:  multiai exec -p claude -- claude      multiai exec -- python app.py

    Keys are passed only to the child process environment - never printed.
    Variables from other accounts or the parent shell are scrubbed first.
    """
    ctx = _ctx()
    try:
        mgr = ctx.manager
        if account:
            targets = [mgr.resolve(account, provider)]
        else:
            targets = [
                a
                for p in Provider
                if (not provider or p is provider)
                if (a := mgr.active_account(p))
            ]
        if not targets:
            raise ConfigError("No active account. Add one with: multiai account add <provider>")
        env = _prepare_env(mgr, targets)
    finally:
        ctx.close()
    raise typer.Exit(_run_command(command, env))


def _prepare_env(mgr, targets: list[Account]) -> dict[str, str]:
    """Child environment for *targets*: scrub inherited provider vars, inject accounts."""
    env = child_environment(mgr.build_env(targets), scrub=mgr.scrub_vars())
    err_console.print(
        "[dim]multiai: "
        + ", ".join(
            f"{a.ref} → {', '.join(mgr.provider(a.provider).env_var_names(a))}" for a in targets
        )
        + "[/dim]"
    )
    mgr.record_use(targets)
    return env


def _run_command(command: list[str], env: dict[str, str]) -> int:
    import shutil
    import subprocess

    exe = shutil.which(command[0], path=env.get("PATH")) or command[0]
    try:
        return subprocess.run([exe, *command[1:]], env=env, check=False).returncode
    except FileNotFoundError:
        raise ConfigError(f"Command not found: {command[0]}") from None


# ----------------------------------------------------------------------------- dashboard
@app.command()
@handle_errors
def dashboard(
    once: Annotated[
        bool, typer.Option("--once", help="Render once and exit (non-interactive).")
    ] = False,
) -> None:
    """Interactive terminal dashboard."""
    from multiai.cli.dashboard import Dashboard

    ctx = _ctx()
    try:
        Dashboard(ctx, console).run(interactive=not once and sys.stdin.isatty())
    finally:
        ctx.close()


# ============================================================================ per-terminal
def _pick_account(mgr, provider: Provider | None, prompt_text: str) -> Account:
    """Interactive numbered picker (prompts on stderr so shell wrappers can capture stdout)."""
    from rich.prompt import IntPrompt

    accounts = mgr.list_accounts(provider)
    if not accounts:
        raise ConfigError("No accounts yet. Add one with: multiai account add claude|gemini")
    if len(accounts) == 1:
        return accounts[0]
    for i, a in enumerate(accounts, start=1):
        err_console.print(
            f"  [bold]{i}[/bold]  ",
            provider_text(a.provider),
            f" {a.name}  [dim]{a.auth_type}[/dim]",
        )
    if not sys.stdin.isatty():
        raise ConfigError("Several accounts exist; name the one you want.")
    choice = IntPrompt.ask(
        prompt_text,
        console=err_console,
        choices=[str(i) for i in range(1, len(accounts) + 1)],
        show_choices=False,
    )
    return accounts[choice - 1]


def _resolve_target(
    mgr, target: str | None, name: str | None, provider: Provider | None, prompt_text: str
) -> Account:
    if name:
        try:
            provider = Provider(target.lower()) if target else provider
        except ValueError:
            raise ConfigError(f"{target!r} is not a provider (use gemini or claude).") from None
        return mgr.resolve(name, provider)
    if target:
        try:
            return mgr.resolve(target, provider)
        except AccountNotFoundError:
            # "multiai use claude" -> choose among the Claude accounts.
            if provider is None and target.lower() in {p.value for p in Provider}:
                return _pick_account(mgr, Provider(target.lower()), prompt_text)
            raise
    return _pick_account(mgr, provider, prompt_text)


def _manual_hint(assignments: dict[str, str | None]) -> str:
    from multiai.cli.shell import detect_shell

    shell = detect_shell()
    if shell == "cmd":
        lines = [f"set {k}={v or ''}" for k, v in assignments.items()]
    elif shell == "powershell":
        lines = [
            f"$env:{k} = '{v}'" if v else f"Remove-Item Env:{k} -ErrorAction SilentlyContinue"
            for k, v in assignments.items()
        ]
    else:
        lines = [f"export {k}={v}" if v else f"unset {k}" for k, v in assignments.items()]
    return "\n".join(f"    {line}" for line in lines)


_NO_HOOK = (
    "[yellow]This terminal was not changed:[/yellow] shell integration is not loaded.\n"
    "  One-time setup:  [bold]multiai shell install[/bold]  (then open a new terminal)\n"
    "  Or set it by hand in this terminal:\n{hint}"
)


def _explain_no_hook(assignments: dict[str, str | None]) -> None:
    """Explain why this window wasn't changed, and fix it right away where possible."""
    from multiai.cli import shell as sh

    shell = sh.detect_shell()
    hint = _manual_hint(assignments)
    hook = sh.cmd_hook_path(_ctx().settings.paths.data_dir)
    if shell == "cmd" and sh.cmd_installed() and sh.cmd_activate_here(hook):
        err_console.print(
            "[green]✔[/green] Turned on MultiAI for this Command Prompt window. "
            "[bold]Run the same command again.[/bold]"
        )
        return
    if shell == "powershell":
        try:
            installed = any(sh.is_installed(t) for t in sh.profile_targets("powershell"))
        except MultiAIError:
            installed = False
        if installed:
            err_console.print(
                "[yellow]This window was opened before the setup.[/yellow] Open a new window, "
                "or load it here with:\n    . $PROFILE.CurrentUserAllHosts\n"
                f"  Or set it by hand in this window:\n{hint}"
            )
            return
    err_console.print(_NO_HOOK.format(hint=hint))


@app.command("use")
@handle_errors
def use(
    target: Annotated[
        str | None,
        typer.Argument(help="Account name, provider/name, or a provider followed by NAME."),
    ] = None,
    name: Annotated[str | None, typer.Argument(help="Account name (after a provider).")] = None,
    provider: ProviderOpt = None,
    emit: Annotated[bool, typer.Option("--emit", hidden=True)] = False,
) -> None:
    """Use an account in THIS terminal only. Other terminals are not affected.

    Examples:  multiai use work     multiai use claude work     multiai use   (pick from a list)
    """
    ctx = _ctx()
    try:
        mgr = ctx.manager
        account = _resolve_target(
            mgr, target, name, provider, "Use which account in this terminal?"
        )
        var = mgr.terminal_var(account.provider)
        if emit:
            typer.echo(f"set {var} {account.name}")
            return
        _explain_no_hook({var: account.name})
        raise typer.Exit(1)
    finally:
        ctx.close()


@app.command("unuse")
@handle_errors
def unuse(
    target: Annotated[
        Provider | None, typer.Argument(help="Provider to reset (default: both).")
    ] = None,
    emit: Annotated[bool, typer.Option("--emit", hidden=True)] = False,
) -> None:
    """Stop using a per-terminal account; this terminal follows the global choice again."""
    from multiai.accounts.manager import AccountManager

    providers = [target] if target else list(Provider)
    names = [AccountManager.terminal_var(p) for p in providers]
    if emit:
        for var in names:
            typer.echo(f"unset {var}")
        return
    _explain_no_hook(dict.fromkeys(names))
    raise typer.Exit(1)


# ----------------------------------------------------------------------------- run tools
_TOOL_HELP = (
    "Launch the official {tool} CLI with the account for this terminal.\n\n"
    "Examples:  multiai {tool}            multiai {tool} work          "
    "multiai {tool} work -- --help\n\n"
    "Anything after the account name is passed to {tool}."
)


def _launch_tool(provider: Provider, args: list[str]) -> int:
    ctx = _ctx()
    try:
        mgr = ctx.manager
        account: Account | None = None
        if args and not args[0].startswith("-"):
            try:
                account = mgr.resolve(args[0], provider)
                args = args[1:]
            except AccountNotFoundError:
                account = None  # not an account name: pass it through to the tool
        if account is None:
            account = mgr.active_account(provider)
        if account is None:
            raise ConfigError(
                f"No {provider.value} account yet. Add one with: multiai account add "
                f"{provider.value}"
            )
        impl = mgr.provider(account.provider)
        env = _prepare_env(mgr, [account])
    finally:
        ctx.close()
    return run_official_cli(impl.cli_binary, env, args)


_TOOL_SETTINGS = {"allow_extra_args": True, "ignore_unknown_options": True}


@app.command("claude", context_settings=_TOOL_SETTINGS, help=_TOOL_HELP.format(tool="claude"))
@handle_errors
def run_claude(ctx: typer.Context) -> None:
    raise typer.Exit(_launch_tool(Provider.CLAUDE, list(ctx.args)))


@app.command("codex", context_settings=_TOOL_SETTINGS, help=_TOOL_HELP.format(tool="codex"))
@handle_errors
def run_codex(ctx: typer.Context) -> None:
    raise typer.Exit(_launch_tool(Provider.CODEX, list(ctx.args)))


@app.command("gemini", context_settings=_TOOL_SETTINGS, help=_TOOL_HELP.format(tool="gemini"))
@handle_errors
def run_gemini(ctx: typer.Context) -> None:
    raise typer.Exit(_launch_tool(Provider.GEMINI, list(ctx.args)))


# ----------------------------------------------------------------------------- open
@app.command("open")
@handle_errors
def open_window(
    names: Annotated[
        list[str] | None,
        typer.Argument(help="Account(s) for the new window, e.g. 'work' or 'work personal'."),
    ] = None,
    provider: ProviderOpt = None,
    run: Annotated[
        bool, typer.Option("--run", "-r", help="Start Claude Code / Gemini CLI in the window.")
    ] = False,
) -> None:
    """Open a NEW terminal window that uses the given account(s).

    Example:  multiai open work --run      (new window running Claude Code as 'work')
    """
    from multiai.cli.terminal import open_terminal

    ctx = _ctx()
    try:
        mgr = ctx.manager
        if names:
            accounts = [mgr.resolve(n, provider) for n in names]
        else:
            accounts = [_pick_account(mgr, provider, "Open a window for which account?")]
        chosen: dict[Provider, Account] = {}
        for a in accounts:
            if a.provider in chosen:
                raise ConfigError(f"Pick at most one {a.provider.value} account per window.")
            chosen[a.provider] = a
        env_vars = {mgr.terminal_var(p): a.name for p, a in chosen.items()}
        title = "multiai: " + " ".join(f"{p.value}={a.name}" for p, a in chosen.items())
        command = None
        if run:
            if len(chosen) != 1:
                raise ConfigError("--run needs exactly one account.")
            command = ["multiai", next(iter(chosen)).value]
        where = open_terminal(env_vars, title, command)
        console.print(
            f"[green]✔[/green] Opened {where} using "
            + ", ".join(f"[bold]{a.ref}[/bold]" for a in chosen.values())
        )
    finally:
        ctx.close()


# ----------------------------------------------------------------------------- shell
shell_app = typer.Typer(
    help="Shell integration that lets each terminal use its own account.", no_args_is_help=True
)
app.add_typer(shell_app, name="shell")

ShellOpt = Annotated[
    str | None,
    typer.Option(
        "--shell",
        "-s",
        help="powershell | cmd | bash | zsh (default: detected; on Windows both "
        "PowerShell and Command Prompt).",
    ),
]


def _shells_for(shell: str | None) -> list[str]:
    from multiai.cli import shell as sh

    if shell:
        if shell not in sh.SUPPORTED_SHELLS:
            raise ConfigError(f"Unsupported shell {shell!r}. Use: {', '.join(sh.SUPPORTED_SHELLS)}")
        return [shell]
    if sys.platform == "win32":
        return ["powershell", "cmd"]
    return [sh.detect_shell()]


@shell_app.command("install")
@handle_errors
def shell_install(shell: ShellOpt = None) -> None:
    """Add the integration to your shell profile (enables 'multiai use')."""
    from multiai.cli import shell as sh

    for name in _shells_for(shell):
        if name == "cmd":
            action, hook = sh.cmd_install(_ctx().settings.paths.data_dir / "shell")
            console.print(
                f"[green]✔[/green] {action.capitalize()} Command Prompt integration ({hook})"
            )
            if sh.detect_shell() == "cmd" and sh.cmd_activate_here(hook):
                console.print("[green]✔[/green] Already active in this Command Prompt window")
            continue
        for target in sh.profile_targets(name):
            action = sh.install_into(target)
            console.print(
                f"[green]✔[/green] {action.capitalize()} {name} integration in {target.path}"
            )
    name = "powershell" if sys.platform == "win32" else (shell or sh.detect_shell())
    console.print(
        "Open a [bold]new terminal[/bold], then try:\n"
        "  multiai use <account>      [dim]# this terminal only[/dim]\n"
        "  multiai claude             [dim]# run Claude Code with that account[/dim]"
    )
    if name == "powershell" and sys.platform == "win32":
        import subprocess

        policy = subprocess.run(
            ["powershell", "-NoProfile", "-Command", "Get-ExecutionPolicy"],
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip()
        if policy in ("Restricted", "AllSigned"):
            err_console.print(
                f"[yellow]Your PowerShell execution policy is {policy}, so profiles won't "
                "load.[/yellow] Allow your own scripts with:\n"
                "  Set-ExecutionPolicy -Scope CurrentUser RemoteSigned"
            )


@shell_app.command("uninstall")
@handle_errors
def shell_uninstall(shell: ShellOpt = None) -> None:
    """Remove the integration from your shell profile."""
    from multiai.cli import shell as sh

    removed = False
    for name in _shells_for(shell):
        if name == "cmd":
            if sh.cmd_uninstall(_ctx().settings.paths.data_dir / "shell"):
                removed = True
                console.print("[green]✔[/green] Removed Command Prompt integration")
            continue
        for target in sh.profile_targets(name):
            if sh.uninstall_from(target):
                removed = True
                console.print(f"[green]✔[/green] Removed integration from {target.path}")
    if not removed:
        console.print("[dim]Integration was not installed.[/dim]")


@shell_app.command("status")
@handle_errors
def shell_status(shell: ShellOpt = None) -> None:
    """Show whether the integration is installed."""
    from multiai.cli import shell as sh

    def mark(ok: bool) -> str:
        return "[green]installed[/green]" if ok else "[dim]not installed[/dim]"

    for name in _shells_for(shell):
        if name == "cmd":
            console.print(f"cmd: {mark(sh.cmd_installed())}  (doskey macro via AutoRun)")
            continue
        for target in sh.profile_targets(name):
            console.print(f"{name}: {mark(sh.is_installed(target))}  {target.path}")


@shell_app.command("init")
@handle_errors
def shell_init(
    shell: Annotated[str, typer.Argument(help="powershell | cmd | bash | zsh")],
) -> None:
    """Print the integration script (to add to your profile manually)."""
    from multiai.cli import shell as sh

    typer.echo(sh.script_for(shell))


# ----------------------------------------------------------------------------- shortcuts
app.command("ls", help="Shortcut for 'account list'.")(account_list)
app.command("current", help="Shortcut for 'account current' (what THIS terminal uses).")(
    account_current
)
app.command("add", help="Shortcut for 'account add'.")(account_add)


# ============================================================================ doctor / update
def _latest_version(timeout: float = 5.0) -> str | None:
    """Version string of the code on GitHub's main branch (None if unreachable)."""
    import re

    import httpx

    from multiai import REPOSITORY

    try:
        r = httpx.get(
            f"https://raw.githubusercontent.com/{REPOSITORY}/main/multiai/__init__.py",
            timeout=timeout,
            follow_redirects=False,
        )
        if r.status_code != 200:
            return None
        m = re.search(r'__version__\s*=\s*"([^"]+)"', r.text)
        return m.group(1) if m else None
    except httpx.HTTPError:
        return None


def _version_tuple(v: str) -> tuple[int, ...]:
    parts = []
    for piece in v.split("."):
        digits = ""
        for ch in piece:  # leading digits only: "0rc1" -> 0
            if not ch.isdigit():
                break
            digits += ch
        parts.append(int(digits or 0))
    return tuple(parts)


@app.command()
@handle_errors
def doctor(
    offline: Annotated[
        bool, typer.Option("--offline", help="Skip the online update check.")
    ] = False,
) -> None:
    """Check your setup and explain how to fix any problem."""
    import os
    import shutil

    from multiai.cli import shell as sh

    rows: list[tuple[str, str, str, str]] = []  # (state, check, result, fix)

    def ok(check: str, result: str, _fix: str = "") -> None:
        rows.append(("ok", check, result, ""))

    def warn(check: str, result: str, fix: str = "") -> None:
        rows.append(("warn", check, result, fix))

    def fail(check: str, result: str, fix: str = "") -> None:
        rows.append(("fail", check, result, fix))

    # Python and MultiAI itself.
    py = sys.version_info
    (ok if py >= (3, 12) else fail)(
        "Python", f"{py.major}.{py.minor}.{py.micro}", "Install Python 3.12 or newer"
    )
    if offline:
        ok("MultiAI version", __version__)
    else:
        latest = _latest_version()
        if latest is None:
            warn("MultiAI version", f"{__version__} (could not check for updates)")
        elif _version_tuple(latest) > _version_tuple(__version__):
            warn("MultiAI version", f"{__version__} - {latest} is available", "multiai update")
        else:
            ok("MultiAI version", f"{__version__} (latest)")

    # Configuration and storage.
    ctx = _ctx()
    try:
        settings = ctx.settings
        try:
            settings.paths.ensure()
            probe = settings.paths.data_dir / ".write-test"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
            ok("Data folder", str(settings.paths.data_dir))
        except OSError as exc:
            fail("Data folder", f"not writable: {exc}", "Check folder permissions")

        backend_choice = settings.credential_backend
        vault_locked = (
            backend_choice == "encrypted-file"
            or (backend_choice == "auto" and settings.paths.vault.exists())
        ) and not os.environ.get("MULTIAI_PASSPHRASE")
        if vault_locked and settings.paths.vault.exists():
            ok("Key storage", f"encrypted vault (locked) at {settings.paths.vault}")
        else:
            try:
                backend = ctx.backend
                key = "multiai:doctor-probe"
                backend.set(key, "ok")
                good = backend.get(key) == "ok"
                backend.delete(key)
                (ok if good else fail)("Key storage", backend.describe(), "Run: multiai init")
            except MultiAIError as exc:
                fail("Key storage", str(exc), "Run: multiai init --backend encrypted-file")

        # Accounts.
        mgr = ctx.manager
        accounts = mgr.list_accounts()
        if not accounts:
            warn("Accounts", "none yet", "multiai add claude   or   multiai add gemini")
        else:
            broken = [
                a
                for a in accounts
                if a.status in (AuthStatus.INVALID, AuthStatus.MISSING_CREDENTIAL, AuthStatus.ERROR)
            ]
            summary = ", ".join(f"{p.value}: {len(mgr.list_accounts(p))}" for p in Provider)
            if broken:
                warn(
                    "Accounts",
                    f"{summary}; needs attention: " + ", ".join(a.ref for a in broken),
                    "multiai account verify --all",
                )
            else:
                ok("Accounts", summary)
        for p in Provider:
            pinned = mgr.terminal_account_name(p)
            if pinned and mgr.active_account(p, strict=False) is None:
                fail(
                    f"This terminal ({p.value})",
                    f"set to missing account {pinned!r}",
                    f"multiai unuse {p.value}",
                )
    finally:
        ctx.close()

    # Shell integration.
    try:
        name = sh.detect_shell()
        installed = (
            sh.cmd_installed()
            if name == "cmd"
            else any(sh.is_installed(t) for t in sh.profile_targets(name))
        )
        if installed:
            if os.environ.get("MULTIAI_SHELL_HOOK"):
                ok("Per-terminal accounts", f"{name} hook installed and active")
            else:
                warn(
                    "Per-terminal accounts",
                    f"{name} hook installed, not loaded here",
                    "Open a new terminal",
                )
        else:
            warn(
                "Per-terminal accounts",
                "shell hook not installed (optional)",
                "multiai shell install",
            )
    except MultiAIError as exc:
        warn("Per-terminal accounts", str(exc))

    # Official CLIs.
    for binary, label, url in (
        ("claude", "Claude Code", "https://code.claude.com/docs/en/setup"),
        ("gemini", "Gemini CLI", "npm install -g @google/gemini-cli"),
        ("codex", "Codex CLI", "npm install -g @openai/codex"),
    ):
        path = shutil.which(binary)
        if path:
            ok(label, path)
        else:
            warn(label, "not installed (optional)", f"Needed for 'multiai {binary}': {url}")

    icon = {"ok": "[green]✔[/green]", "warn": "[yellow]![/yellow]", "fail": "[red]✘[/red]"}
    table = Table(title="MultiAI doctor", title_justify="left", expand=True)
    table.add_column("", width=1)
    table.add_column("Check", style="bold", no_wrap=True)
    table.add_column("Result", overflow="fold")
    table.add_column("How to fix", style="cyan", overflow="fold")
    for state, check, result, fix in rows:
        table.add_row(icon[state], check, result, fix)
    console.print(table)
    failures = sum(state == "fail" for state, *_ in rows)
    if failures:
        console.print(f"[red]{failures} problem(s) found.[/red]")
        raise typer.Exit(1)
    console.print("[green]Everything needed is working.[/green]")


def _scripts_dir() -> Path:
    return Path(sys.executable).parent


def _cleanup_old_launchers() -> None:
    """Delete launchers moved aside by a previous Windows update (now unlocked)."""
    for old in _scripts_dir().glob("multiai*.exe.old-*"):
        with contextlib.suppress(OSError):
            old.unlink()


def _move_running_launchers() -> list[tuple[Path, Path]]:
    """Windows locks a running .exe against overwriting but allows renaming it.

    Move our launcher(s) aside so pip can write fresh ones; returns the moves so they
    can be undone if the update fails.
    """
    if sys.platform != "win32":
        return []
    import time

    moved: list[tuple[Path, Path]] = []
    for exe in _scripts_dir().glob("multiai*.exe"):
        target = exe.with_name(f"{exe.name}.old-{int(time.time())}")
        try:
            exe.replace(target)
            moved.append((exe, target))
        except OSError:
            _restore_launchers(moved)
            raise ConfigError(
                "MultiAI is open in another window (for example a 'multiai' command waiting "
                "for input), so it can't be updated right now. Finish or close it (Ctrl+C) "
                "and run 'multiai update' again."
            ) from None
    return moved


def _restore_launchers(moved: list[tuple[Path, Path]]) -> None:
    for original, aside in moved:
        if not original.exists():
            with contextlib.suppress(OSError):
                aside.replace(original)


@app.command()
@handle_errors
def update(
    check: Annotated[
        bool, typer.Option("--check", help="Only check whether an update is available.")
    ] = False,
    force: Annotated[
        bool, typer.Option("--force", help="Reinstall even if up to date (repairs an install).")
    ] = False,
) -> None:
    """Update MultiAI to the latest version from GitHub."""
    import os
    import subprocess

    from multiai import UPDATE_URL

    source = os.environ.get("MULTIAI_UPDATE_SOURCE") or UPDATE_URL
    _cleanup_old_launchers()
    latest = _latest_version()
    if latest is None and not force:
        raise ConfigError("Could not reach GitHub to check for updates. Check your connection.")
    newer = latest is not None and _version_tuple(latest) > _version_tuple(__version__)
    if check:
        if newer:
            console.print(
                f"Update available: {__version__} → [bold]{latest}[/bold]. Run: multiai update"
            )
        else:
            console.print(f"You have the latest version ({__version__}).")
        return
    if not newer and not force:
        console.print(f"You already have the latest version ({__version__}).")
        return
    moved = _move_running_launchers()
    label = latest if newer else "a fresh copy"
    console.print(f"Updating MultiAI {__version__} → [bold]{label}[/bold] ...")
    # Reinstall only this package first, then make sure any new dependencies are present.
    base = [sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check"]
    steps = (
        [*base, "--upgrade", "--force-reinstall", "--no-deps", source],
        [*base, source],
    )
    for step in steps:
        if subprocess.run(step, check=False).returncode != 0:
            _restore_launchers(moved)
            raise ConfigError("Update failed. You can always re-run the installer from the README.")
    _restore_launchers(moved)  # only restores if pip did not create a new launcher
    console.print(f"[green]✔[/green] Updated to {label}. Your accounts and keys are unchanged.")
