# MultiAI Account Manager

[![CI](https://github.com/chsrajavarma8/multiai/actions/workflows/ci.yml/badge.svg)](https://github.com/chsrajavarma8/multiai/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue)

Manage multiple **Anthropic Claude**, **OpenAI Codex** and **Google Gemini** accounts from one
terminal.
Add, switch, verify, rename and remove accounts, and launch tools with the right
credentials, while your keys stay in the OS keychain.

```text
$ multiai account list
                                   Accounts
 ┏━━━━┳━━━━━━━━━━┳━━━━━━━━━━━┳━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━┳━━━━━━━━━━┳━━━━━━━━┓
 ┃    ┃ Provider ┃ Name      ┃ Auth        ┃ Status         ┃ Verified ┃ Models ┃
 ┡━━━━╇━━━━━━━━━━╇━━━━━━━━━━━╇━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━╇━━━━━━━━━━╇━━━━━━━━┩
 │ ●★ │ claude   │ work      │ api-key     │ ✔ valid        │ 2m ago   │      9 │
 │    │ claude   │ personal  │ cli-profile │ ✔ signed in    │ 1h ago   │      - │
 │ ●★ │ codex    │ chatgpt   │ cli-profile │ ✔ signed in    │ 5m ago   │      - │
 │ ●★ │ gemini   │ account-1 │ api-key     │ ✔ valid        │ just now │     41 │
 └────┴──────────┴───────────┴─────────────┴────────────────┴──────────┴────────┘
 ● active   ★ default
```

## Contents

- [Features](#features)
- [How authentication works (read this first)](#how-authentication-works-read-this-first)
- [Installation](#installation)
- [Use your Claude Pro / Max subscription](#use-your-claude-pro--max-subscription-in-the-terminal)
- [Use your ChatGPT plan with Codex](#use-your-chatgpt-plan-with-codex)
- [Gemini: what works in 2026](#gemini-what-works-in-2026)
- [Quick start](#quick-start)
- [Different accounts in different terminals](#different-accounts-in-different-terminals)
- [Command reference](#command-reference)
- [Using accounts with other tools: `multiai exec`](#using-accounts-with-other-tools-multiai-exec)
- [Configuration](#configuration)
- [Security model](#security-model)
- [Architecture](#architecture)
- [Development](#development)
- [License](#license)

## Features

- Multiple Claude, Codex (OpenAI) and Gemini accounts, each with its own isolated credential.
- Officially supported authentication only: API keys, Vertex AI IAM, and the providers'
  own CLIs for subscription logins.
- Credentials are kept in the **OS keychain** (macOS Keychain, Windows Credential Manager,
  Linux Secret Service). On headless systems you can use an **AES-256-GCM encrypted vault**
  instead.
- Active and default accounts per provider, with a per-shell override through an
  environment variable.
- Per-account settings, such as `default_model`, `workspace_id`, or Vertex `project`/`location`.
- Live verification and model listing through each provider's official API.
- One-command launchers: `multiai claude`, `multiai codex`, `multiai gemini`.
- An interactive **Rich dashboard** that shows all providers side by side.
- `multiai exec` runs any command with the selected account's credentials in its
  environment. The keys are never printed.
- Linux, macOS and Windows; Python 3.12+; MIT licensed; JSON output for scripting.

## How authentication works (read this first)

This tool only uses the authentication methods each provider officially supports for this
kind of use. It never scrapes cookies, reuses browser sessions, or works around plan or
rate limits.

| Provider | `--auth` | What it is | Multiple accounts? | What MultiAI stores |
|---|---|---|---|---|
| Claude | `api-key` | Claude Console API key (`sk-ant-api…`), pay-as-you-go | ✅ one per key / org / workspace | Key in OS keychain |
| Claude | `cli-profile` | Isolated `CLAUDE_CONFIG_DIR` for the official **Claude Code** CLI. Claude Code performs the login (Pro/Max/Team/Enterprise or Console). | ✅ one login per profile dir | Nothing secret. Claude Code owns its token. |
| Gemini | `api-key` | Gemini API key from Google AI Studio, billed per Cloud project | ✅ one per key / project / Google account | Key in OS keychain |
| Gemini | `vertex` | Gemini on Vertex AI using IAM (ADC or a service-account file) | ✅ one per project / service account | Project, location and credentials *path* only |
| Gemini | `cli-profile` | Isolated `GEMINI_CLI_HOME` for the official **Gemini CLI** "Sign in with Google". Since 18 June 2026 only for work/school Gemini Code Assist licences | ✅ one login per profile dir | Nothing secret. Gemini CLI owns its token. |
| Codex | `api-key` | OpenAI API key (`sk-…`) from platform.openai.com, usage-based | ✅ one per key / project / org | Key in OS keychain |
| Codex | `cli-profile` | Isolated `CODEX_HOME` for the official **Codex CLI**, which performs "Sign in with ChatGPT" (Plus/Pro/Business) | ✅ one login per profile dir | Nothing secret. Codex owns its `auth.json`. |

Run `multiai providers` to see this table in your terminal.

**Subscriptions are not API access.**

- **Claude Pro/Max** subscriptions don't include Claude API credits. Anthropic's terms
  allow subscription OAuth tokens only in Claude Code and Claude.ai, not in third-party
  tools. MultiAI therefore **never reads or uses** those tokens. A `cli-profile` account just
  launches the official `claude` binary with its own config directory, and Claude Code logs
  in and uses its own token. If you paste a subscription token (`sk-ant-oat…`) as an API
  key, MultiAI warns you.
- **Google AI Pro/Ultra** (formerly Gemini Advanced) is a consumer subscription. It is not a
  Gemini API credential, and since 18 June 2026 it can no longer sign in to Gemini CLI.
- **ChatGPT Plus/Pro** works in the terminal through **Codex**, which OpenAI officially
  supports with "Sign in with ChatGPT". MultiAI runs the official `codex login` in a separate
  `CODEX_HOME` per account and never reads the token.

See [docs/authentication.md](docs/authentication.md) for the research behind these choices.

## Installation

Requires **Python 3.12+**. Git is not needed.

**Windows (PowerShell):**

```powershell
irm https://raw.githubusercontent.com/chsrajavarma8/multiai/main/scripts/install.ps1 | iex
```

**macOS / Linux:**

```bash
curl -fsSL https://raw.githubusercontent.com/chsrajavarma8/multiai/main/scripts/install.sh | sh
```

Then open a **new terminal** and run `multiai init`.

**Update** any time with `multiai update` (your accounts and keys are kept).
**Something not working?** Run `multiai doctor`. It checks Python, key storage, accounts,
the shell hook and Claude Code / Codex / Gemini CLI, and tells you how to fix each problem.

Prefer to do it yourself?

```bash
pipx install https://github.com/chsrajavarma8/multiai/archive/refs/heads/main.zip
# or
pip install https://github.com/chsrajavarma8/multiai/archive/refs/heads/main.zip
```

From a clone (for development):

```bash
git clone https://github.com/chsrajavarma8/multiai.git
cd multiai
pip install -e .
```

Optional extra to verify Vertex AI credentials:
`pip install "multiai-manager[vertex] @ https://github.com/chsrajavarma8/multiai/archive/refs/heads/main.zip"`

### Linux keychain note

On a desktop Linux system, GNOME Keyring or KWallet works automatically. On a headless
server, container or WSL without a Secret Service, use the encrypted vault:

```bash
multiai init --backend encrypted-file
```

## Use your Claude Pro / Max subscription in the terminal

```bash
multiai add claude --pro -n pro      # or just: multiai add claude  and choose 1
```

This opens **Claude Code** with its own private profile. Type `/login`, pick
**Claude account with subscription**, and finish in the browser. After that:

```bash
multiai claude pro        # Claude Code, using your Pro/Max plan
```

Add one profile per subscription (for example `-n work-max` and `-n personal-pro`), and use
`multiai use <name>` to keep a different one in each terminal.

Claude Code does the login and keeps the token; MultiAI never reads it. Anthropic only
allows Pro/Max logins inside Claude Code and Claude.ai, so a subscription works for
`multiai claude` but not as an API key for scripts. Scripts need a Console API key.

## Use your ChatGPT plan with Codex

Install Codex once (`npm install -g @openai/codex`), then:

```bash
multiai add codex --pro -n chatgpt   # or just: multiai add codex  and choose 1
```

Codex opens its **Sign in with ChatGPT** page in your browser. When it's done:

```bash
multiai codex chatgpt     # Codex, using your ChatGPT plan
```

For OpenAI API keys use `multiai add codex --auth api-key`. The key is exported as
`OPENAI_API_KEY` for Codex and for your own scripts.

## Gemini: what works in 2026

Since **18 June 2026**, Gemini CLI no longer accepts *personal* Google accounts or Google AI
Pro/Ultra subscriptions. Google points those users to its Antigravity CLI. What still works:

| You have | Use |
|---|---|
| A personal Google account (free) | **Gemini API key** from aistudio.google.com/apikey (free tier): `multiai add gemini` and choose 1 |
| Google Cloud | `multiai add gemini --auth vertex -s project=… -s location=…` |
| A work/school Gemini Code Assist licence | `multiai add gemini --auth cli-profile`, then sign in with Google |

Then `multiai gemini` starts Gemini CLI with that account (install it with
`npm install -g @google/gemini-cli`).

## Quick start

```bash
multiai init                                  # create config, test the keychain

multiai account add gemini                    # prompts for the key (hidden input)
multiai account add claude --name work
multiai account add claude --name personal --auth cli-profile --login

multiai account list
multiai shell install                         # once: per-terminal accounts
multiai use personal                          # this terminal only
multiai claude                                # Claude Code as 'personal'
multiai status
multiai dashboard
```

## Different accounts in different terminals

Each terminal can use its own account at the same time, and switching in one terminal
never affects another.

**One-time setup** adds a small hook to your shell (PowerShell **and** Command Prompt on
Windows; bash or zsh on macOS/Linux):

```bash
multiai shell install        # then open a NEW terminal
```

**The simple commands:**

| Command | What it does |
|---|---|
| `multiai use work` | Use `work` in **this terminal only** (also `multiai use claude work`; `multiai use claude` or just `multiai use` to pick from a list) |
| `multiai claude` | Start Claude Code with this terminal's Claude account |
| `multiai claude work` | Start Claude Code as `work`, without changing anything |
| `multiai codex` | Start Codex with this terminal's Codex account |
| `multiai gemini` | Start Gemini CLI with this terminal's Gemini account |
| `multiai open work --run` | Open a **new window** already set to `work` and start the tool in it |
| `multiai current` | What this terminal is using |
| `multiai unuse` | This terminal goes back to the global/default account |
| `multiai ls` | List all accounts |

Example with two windows side by side:

```text
Terminal 1                          Terminal 2
> multiai use work                  > multiai use personal
> multiai claude                    > multiai claude
  (Claude Code as "work")             (Claude Code as "personal")
```

Or from one terminal: `multiai open work --run` and `multiai open personal --run`.

The terminal's window title shows the account (`multiai: claude=work`), and
`multiai current` shows where the choice comes from: *this terminal*, *all terminals*
(set with `account switch`) or *default*.

How it works: `use` sets `MULTIAI_CLAUDE_ACCOUNT` / `MULTIAI_GEMINI_ACCOUNT` in that
terminal's own environment. Only the account **name** goes there; keys stay in the
keychain and are handed only to the program that `multiai claude` / `exec` starts. Without
the hook, `multiai use` prints the one line to paste instead. `multiai shell uninstall`
removes the hook, and a backup of your profile is kept as `*.multiai-backup`.

## Command reference

| Command | Description |
|---|---|
| `multiai init [--backend auto\|keyring\|encrypted-file]` | Create config and database, then round-trip a probe secret through the credential store |
| `multiai providers [-p PROVIDER]` | Show the officially supported auth methods |
| `multiai status [--json]` | Accounts, active/default selection and credential backend |
| `multiai dashboard [--once]` | Interactive dashboard (`--once` renders it a single time) |
| `multiai models [NAME] [-p P] [--cached] [--json]` | List models available to an account |
| `multiai exec [-p P] [-a NAME] -- CMD…` | Run a command with account credentials in its environment |
| `multiai use [PROVIDER] NAME` / `unuse [PROVIDER]` | Choose / clear the account for **this terminal** |
| `multiai claude [NAME] [-- ARGS]` / `gemini …` | Launch Claude Code / Gemini CLI with the terminal's account |
| `multiai open NAME… [--run]` | New terminal window pinned to the account(s) |
| `multiai shell install\|uninstall\|status\|init SHELL` | Manage the per-terminal shell hook |
| `multiai ls` / `current` / `add` | Shortcuts for `account list` / `current` / `add` |
| `multiai doctor [--offline]` | Check the setup and show how to fix problems |
| `multiai update [--check] [--force]` | Update to the latest version from GitHub (`--force` repairs) |
| `multiai account add PROVIDER [options]` | Add an account (see below) |
| `multiai account list [-p P] [--json]` | List accounts (● active, ★ default) |
| `multiai account current [-p P] [--json]` | Active account per provider and where the choice came from |
| `multiai account switch PROVIDER NAME` | Make an account active in all terminals |
| `multiai account default PROVIDER NAME` | Set the provider's default account |
| `multiai account rename NAME NEW [-p P]` | Rename an account (the credential is unaffected) |
| `multiai account remove NAME [-p P] [-y] [--keep-profile]` | Remove an account and delete its credential |
| `multiai account show NAME [-p P] [--json]` | Details, settings, env var names, models, usage |
| `multiai account set NAME KEY VALUE` / `unset NAME KEY` | Per-account configuration |
| `multiai account verify [NAME] [--all]` | Re-check credentials with the provider API |
| `multiai account update-key NAME` | Rotate an API key |
| `multiai account login NAME` | Log a `cli-profile` account in through the official CLI |

### `account add` options

```text
--name/-n NAME        account name (default: account-N)
--auth/-a TYPE        api-key | vertex (gemini) | cli-profile (asked if omitted)
--pro/--subscription  Claude Pro/Max or Google login (same as --auth cli-profile)
--key-stdin           read the key from stdin:   cat key.txt | multiai account add claude --key-stdin
--key-env VAR         read the key from an environment variable
--set/-s KEY=VALUE    account setting, repeatable
--default             make it the provider's default
--no-verify           skip the online check
--login               (cli-profile) launch the official CLI to log in right away
```

Keys can't be passed as command-line arguments, because those end up in shell history and
process listings.

**Account names** are unique per provider. If the same name exists for both providers,
disambiguate with `-p claude` or `claude/NAME`.

**Active account resolution**, from highest priority:

1. this terminal's choice (`multiai use`, i.e. `MULTIAI_<PROVIDER>_ACCOUNT`)
2. the account chosen with `account switch` (all terminals)
3. the provider's default account

### Per-account settings

| Key | Providers / auth | Effect |
|---|---|---|
| `default_model` | all | Exported as `ANTHROPIC_MODEL` / `GEMINI_MODEL` by `exec` |
| `description` | all | Note shown in the dashboard |
| `workspace_id` | claude api-key | Sent as `anthropic-workspace-id` when verifying |
| `project`, `location` | gemini vertex (required) | `GOOGLE_CLOUD_PROJECT`, `GOOGLE_CLOUD_LOCATION` |
| `credentials_file` | gemini vertex | `GOOGLE_APPLICATION_CREDENTIALS` (omit to use ADC) |

```bash
multiai account add gemini --auth vertex -n gcp-prod -s project=my-proj -s location=us-central1
multiai account set work default_model claude-sonnet-5-5
```

## Using accounts with other tools: `multiai exec`

`exec` starts a child process with the active accounts' credentials in its environment.
Before adding them, it removes any provider variables already set in your shell, so one
account's key can never leak into a process launched for another.

```bash
multiai exec -p claude -- claude                # Claude Code with the active Claude account
multiai exec -p gemini -- gemini                # Gemini CLI with the active Gemini account
multiai exec -a work -- python my_script.py     # anthropic SDK reads ANTHROPIC_API_KEY
multiai exec -- python compare_models.py        # both active accounts at once
```

| Auth type | Variables set |
|---|---|
| Claude `api-key` | `ANTHROPIC_API_KEY` (+ `ANTHROPIC_MODEL`) |
| Claude `cli-profile` | `CLAUDE_CONFIG_DIR` |
| Gemini `api-key` | `GEMINI_API_KEY` (+ `GEMINI_MODEL`) |
| Gemini `vertex` | `GOOGLE_GENAI_USE_VERTEXAI`, `GOOGLE_CLOUD_PROJECT`, `GOOGLE_CLOUD_LOCATION`, `GOOGLE_APPLICATION_CREDENTIALS` |
| Gemini `cli-profile` | `GEMINI_CLI_HOME` |
| Codex `api-key` | `OPENAI_API_KEY` (+ `OPENAI_MODEL`) |
| Codex `cli-profile` | `CODEX_HOME` |

There is deliberately no `multiai env` command that prints `export KEY=…`, because that
would put your keys into terminal scrollback and logs.

## Configuration

| What | Where |
|---|---|
| Config file | `multiai status` shows the data dir; the config lives in the platform config dir (e.g. `~/.config/multiai/config.toml`, `%LOCALAPPDATA%\multiai\config.toml`) |
| Account metadata | SQLite `accounts.db` in the platform data dir (no secrets) |
| Secrets | OS keychain (service `multiai-manager`) or `credentials.vault` |
| CLI profiles | `<data dir>/profiles/<provider>/<account-id>/` |

See [examples/config.example.toml](examples/config.example.toml).

| Environment variable | Purpose |
|---|---|
| `MULTIAI_HOME` | Keep config, database and profiles in one directory (portable installs) |
| `MULTIAI_CREDENTIAL_BACKEND` | Override the backend: `auto`, `keyring` or `encrypted-file` |
| `MULTIAI_PASSPHRASE` | Vault passphrase for non-interactive use (prefer the prompt) |
| `MULTIAI_GEMINI_ACCOUNT`, `MULTIAI_CLAUDE_ACCOUNT` | Per-shell active-account override |
| `MULTIAI_DEBUG` | Show tracebacks for unexpected errors |

## Security model

- **No plaintext secrets.** Keys are stored in the OS keychain, or in a vault encrypted
  with AES-256-GCM using a key derived with scrypt (N=2¹⁶, r=8, p=1). Each vault entry is
  bound to its account through GCM associated data. The SQLite database and config file
  never contain secrets.
- **Isolation.** Credentials are keyed by an immutable random account id (`account:<uuid>`).
  Renaming doesn't move them, and removing an account deletes its credential.
  `exec` scrubs provider variables before injecting the selected account's.
- **No leaks to the terminal.** Keys are only shown as fingerprints (`****wxyz`). Error
  bodies from providers are redacted. Tracebacks never include local variables.
- **No leaks to the network.** Keys go only to the provider's own API host, in headers
  (`x-api-key`, `x-goog-api-key`), never in URLs. Redirects are not followed. There is
  no telemetry.
- **Official methods only.** There is no cookie or session reuse and no use of
  subscription tokens outside the official CLIs. Provider rate limits are reported, never
  bypassed.
- On POSIX, the data directory is `0700` and the database and vault are `0600`.

To report a vulnerability, see [SECURITY.md](SECURITY.md).

## Architecture

```text
multiai/
├── main.py                  entry point (safe error handling)
├── security.py              Secret wrapper, masking and redaction
├── errors.py                user-facing exception hierarchy
├── config/settings.py       paths, config.toml, env overrides
├── accounts/
│   ├── models.py            Account, Provider, AuthType, AuthStatus
│   ├── storage.py           SQLite metadata store (no secrets)
│   └── manager.py           service layer: add/switch/default/rename/remove/verify/env
├── auth/
│   ├── credential_manager.py  keyring / AES-256-GCM vault / memory backends
│   └── authentication.py      secret intake, official-CLI login, child env
├── providers/
│   ├── base.py              provider interface
│   ├── gemini.py            Gemini API (AI Studio), Vertex AI, Gemini CLI profiles
│   └── claude.py            Claude API (Console), Claude Code profiles
└── cli/
    ├── commands.py          Typer commands
    ├── dashboard.py         interactive Rich dashboard
    ├── context.py           lazy service wiring (overridable in tests)
    └── ui.py                shared tables and panels
tests/                       pytest suite (no network, no real keychain)
```

The CLI layer only talks to `AccountManager`. The manager coordinates the metadata store,
the credential manager and the provider implementations, and providers receive an injected
`httpx.Client`, so the whole stack is tested offline with `httpx.MockTransport`.

## Development

```bash
git clone https://github.com/chsrajavarma8/multiai.git
cd multiai
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
pytest
ruff check . && ruff format --check .
```

See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

[MIT](LICENSE). This project is not affiliated with Google or Anthropic. "Gemini" and
"Claude" are trademarks of their respective owners.
