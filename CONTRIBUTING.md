# Contributing

Thanks for helping improve MultiAI Account Manager!

## Ground rules

1. **Official authentication only.** We do not accept changes that scrape cookies, reuse
   browser sessions, extract tokens from other applications (including the official CLIs'
   own credential files), use consumer-subscription OAuth tokens outside the official
   clients, or work around rate limits and plan restrictions. New auth methods must cite
   the provider's documentation in the PR.
2. **Secrets never leave the credential store** except in an HTTP header sent to the
   provider's API host, or in a child process environment created by `multiai exec` /
   `account login`. Never print, log, or put a secret into an exception message, a URL,
   the SQLite database, or `config.toml`. Use `multiai.security.Secret` and `redact()`.
3. **No telemetry** and no network calls except to the provider APIs on explicit user
   action.

## Development setup

```bash
git clone https://github.com/chsrajavarma8/multiai.git
cd multiai
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
```

Use an isolated home while hacking so you don't touch your real accounts:

```bash
export MULTIAI_HOME=/tmp/multiai-dev MULTIAI_CREDENTIAL_BACKEND=encrypted-file
```

## Checks

```bash
pytest                       # tests run fully offline (httpx.MockTransport)
ruff check . && ruff format --check .
```

CI runs the same checks on Linux, macOS and Windows with Python 3.12 and 3.13.

## Adding a provider

1. Add a value to `Provider` in `multiai/accounts/models.py`.
2. Implement `BaseProvider` in `multiai/providers/<name>.py`: auth methods, `_verify_api_key`,
   `_list_models_api_key`, env var names.
3. Register it in `multiai/providers/__init__.py`.
4. Add `FakeAPI` routes in `tests/conftest.py` and tests in `tests/test_providers.py`.
5. Document the auth methods in `README.md` and `docs/authentication.md`, with sources.

## Pull requests

- One logical change per PR; include tests.
- Update `CHANGELOG.md` under "Unreleased".
- Describe any security-relevant change explicitly in the PR description.

By contributing you agree that your contributions are licensed under the MIT License.
