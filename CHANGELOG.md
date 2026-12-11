# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [1.5.0] - 2026-12-11

### Added
- **OpenAI Codex** as a third provider: `multiai add codex`, `multiai codex`,
  `multiai use codex …`. It supports ChatGPT plans (Plus/Pro/Business) through Codex's
  official "Sign in with ChatGPT" (`codex login` in an isolated `CODEX_HOME`), and OpenAI
  API keys (exported as `OPENAI_API_KEY`).
- `doctor` checks for the Codex CLI; install hints for Codex and Gemini CLI via npm.

### Changed
- Gemini setup now recommends an API key. Since 18 June 2026, Gemini CLI no longer
  accepts personal Google accounts or Google AI Pro/Ultra; Google sign-in is offered only
  for work/school Gemini Code Assist licences, with a clear warning.

## [1.4.1] - 2026-12-11

### Fixed
- After `multiai shell install` in Command Prompt, the **current** window works right away
  (no need to open a new one).
- `multiai use` in a window opened before the setup no longer tells you to install again:
  in cmd it turns MultiAI on for that window ("run the same command again"), and in
  PowerShell it shows the one line that loads it.

## [1.4.0] - 2026-12-11

### Added
- **Command Prompt (cmd.exe) support** for per-terminal accounts. On Windows,
  `multiai shell install` sets up both PowerShell and cmd.
- `multiai use claude` (provider only) picks among that provider's accounts.
- Quick setup (`multiai add claude`) asks for an account name instead of `account-1`.
- Subscription accounts show **✔ signed in** / **✘ not signed in**, based only on whether
  the official CLI has saved a login file. The file is never read.

### Fixed
- Help for `multiai use` without the hook now shows the right syntax for the current shell
  (`set` for cmd, `$env:` for PowerShell, `export` for bash/zsh).

## [1.3.2] - 2026-12-11

### Fixed
- Updating while `multiai` is open in another window (for example waiting for a key) now
  stops with a clear "close that window" message, naming the command, instead of a
  confusing pip error. Applies to both the Windows installer and `multiai update`.

## [1.3.1] - 2026-12-11

### Fixed
- `multiai update` failed on Windows because the running `multiai.exe` is locked. The
  launcher is now moved aside before installing; leftovers are removed on the next update.

### Added
- `multiai update --force` reinstalls the current version (repairs an install).

## [1.3.0] - 2026-12-11

### Added
- `multiai add claude` asks whether to use a **Claude Pro/Max subscription** (through Claude
  Code) or an **API key**, and opens the Claude Code login straight away for subscriptions.
- `--pro` / `--subscription` flags, the same as `--auth cli-profile`.
- README section on using Pro/Max in the terminal.

## [1.2.0] - 2026-12-11

### Added
- `multiai doctor`: checks Python, key storage, accounts, shell hook and the official CLIs,
  with a fix for each problem and an update notice.
- `multiai update`: updates to the latest version from GitHub.
- GitHub Releases with wheel and sdist when a `v*` tag is pushed.

### Changed
- The version is defined once, in `multiai/__init__.py`.
- The release workflow publishes to GitHub Releases instead of PyPI.

## [1.1.0] - 2026-12-11

### Added
- Per-terminal accounts: `multiai use` / `unuse` with shell integration
  (`multiai shell install|uninstall|status|init`) for PowerShell, bash and zsh.
- `multiai claude [account]` and `multiai gemini [account]` launch the official CLIs.
- `multiai open <account> [--run]` opens a new terminal window pinned to an account.
- Shortcuts: `multiai ls`, `multiai current`, `multiai add`.

### Changed
- `account switch` is documented as the all-terminals choice; `current` shows whether the
  choice comes from this terminal, all terminals or the default.

### Fixed
- Keys piped from Windows PowerShell 5.1 had a UTF-8 BOM prepended; it is now stripped and
  other invisible characters are rejected.
- Several terminals at once: SQLite waits for locks, and the encrypted vault re-reads
  entries before writing, so concurrent changes are not lost.
- A terminal pointing at a deleted account gets a clear message instead of failing list/status.

## [1.0.0] - 2026-12-11

### Added
- Gemini accounts: AI Studio API keys, Vertex AI (IAM/ADC), Gemini CLI profiles.
- Claude accounts: Claude Console API keys, Claude Code profiles.
- Commands: `init`, `providers`, `status`, `models`, `exec`, `dashboard`, and
  `account add|list|current|switch|default|rename|remove|show|set|unset|verify|update-key|login`.
- OS keychain credential storage with an AES-256-GCM encrypted-vault fallback.
- Interactive Rich dashboard.
- Refusal of consumer-subscription OAuth tokens used as API keys.
- Test suite and CI on Linux, macOS and Windows.
