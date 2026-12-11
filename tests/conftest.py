from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

from multiai.accounts.manager import AccountManager
from multiai.accounts.storage import AccountStore
from multiai.auth.credential_manager import CredentialManager, MemoryBackend
from multiai.cli import context as cli_context
from multiai.cli.context import AppContext
from multiai.config.settings import AppPaths, load_settings
from multiai.providers import build_providers

VALID_CLAUDE_KEY = "sk-ant-api03-" + "A" * 40 + "good"
VALID_CLAUDE_KEY_2 = "sk-ant-api03-" + "B" * 40 + "twoo"
VALID_GEMINI_KEY = "AIza" + "C" * 31 + "gem1"
INVALID_KEY_CLAUDE = "sk-ant-api03-" + "Z" * 40 + "badd"
INVALID_KEY_GEMINI = "AIza" + "Z" * 31 + "badd"
RATE_LIMITED_CLAUDE = "sk-ant-api03-" + "R" * 40 + "rate"
VALID_OPENAI_KEY = "sk-proj-" + "O" * 40 + "open"
INVALID_OPENAI_KEY = "sk-proj-" + "X" * 40 + "nope"

CLAUDE_MODELS = [
    {"id": "claude-opus-5-5", "display_name": "Claude Opus 5.5", "type": "model"},
    {"id": "claude-sonnet-5-5", "display_name": "Claude Sonnet 5.5", "type": "model"},
]
GEMINI_MODELS = [
    {
        "name": "models/gemini-3-pro",
        "displayName": "Gemini 3 Pro",
        "supportedGenerationMethods": ["generateContent", "countTokens"],
    },
    {
        "name": "models/text-embedding-004",
        "displayName": "Embedding",
        "supportedGenerationMethods": ["embedContent"],
    },
]


class FakeAPI:
    """httpx MockTransport handler emulating the two provider APIs."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        host = request.url.host
        if host == "api.anthropic.com" and request.url.path == "/v1/models":
            key = request.headers.get("x-api-key")
            if key == RATE_LIMITED_CLAUDE:
                return httpx.Response(429, json={"error": {"message": "rate limited"}})
            if key not in (VALID_CLAUDE_KEY, VALID_CLAUDE_KEY_2):
                return httpx.Response(
                    401,
                    json={
                        "type": "error",
                        "error": {
                            "type": "authentication_error",
                            "message": f"invalid x-api-key {key}",
                        },
                    },
                )
            return httpx.Response(
                200,
                json={"data": CLAUDE_MODELS, "has_more": False, "last_id": "claude-sonnet-5-5"},
                headers={"anthropic-ratelimit-requests-limit": "50"},
            )
        if host == "generativelanguage.googleapis.com" and request.url.path == "/v1beta/models":
            assert "key" not in request.url.params, "API key must not be sent in the URL"
            key = request.headers.get("x-goog-api-key")
            if key != VALID_GEMINI_KEY:
                return httpx.Response(
                    400,
                    json={
                        "error": {
                            "code": 400,
                            "message": "API key not valid. Please pass a valid API key.",
                            "status": "INVALID_ARGUMENT",
                            "details": [{"reason": "API_KEY_INVALID"}],
                        }
                    },
                )
            return httpx.Response(200, json={"models": GEMINI_MODELS})
        if host == "api.openai.com" and request.url.path == "/v1/models":
            auth = request.headers.get("authorization", "")
            if auth != f"Bearer {VALID_OPENAI_KEY}":
                return httpx.Response(
                    401,
                    json={
                        "error": {
                            "message": f"Incorrect API key provided: {auth[7:]}",
                            "type": "invalid_request_error",
                            "code": "invalid_api_key",
                        }
                    },
                )
            return httpx.Response(
                200,
                json={"object": "list", "data": [{"id": "gpt-5.5-codex"}, {"id": "gpt-5.5"}]},
                headers={"x-ratelimit-limit-requests": "500"},
            )
        return httpx.Response(404, text=json.dumps({"error": "not found"}))

    def client_factory(self):
        return lambda: httpx.Client(transport=httpx.MockTransport(self))


@pytest.fixture
def fake_api() -> FakeAPI:
    return FakeAPI()


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("MULTIAI_HOME", str(tmp_path / "home"))
    for var in (
        "MULTIAI_CREDENTIAL_BACKEND",
        "MULTIAI_PASSPHRASE",
        "MULTIAI_GEMINI_ACCOUNT",
        "MULTIAI_CLAUDE_ACCOUNT",
    ):
        monkeypatch.delenv(var, raising=False)
    return tmp_path / "home"


@pytest.fixture
def memory_backend() -> MemoryBackend:
    return MemoryBackend()


@pytest.fixture
def manager(
    tmp_path: Path, fake_api: FakeAPI, memory_backend: MemoryBackend
) -> Iterator[AccountManager]:
    store = AccountStore(tmp_path / "accounts.db")
    mgr = AccountManager(
        store=store,
        credentials=CredentialManager(memory_backend),
        providers=build_providers(),
        profiles_root=tmp_path / "profiles",
        http_client_factory=fake_api.client_factory(),
        environ={},
    )
    yield mgr
    store.close()


@pytest.fixture
def cli_env(home: Path, fake_api: FakeAPI, memory_backend: MemoryBackend) -> Iterator[FakeAPI]:
    """Route CLI commands to a temp home, the fake API and an in-memory credential store."""

    def factory() -> AppContext:
        return AppContext(
            settings=load_settings(AppPaths.resolve()),
            http_client_factory=fake_api.client_factory(),
            backend_factory=lambda _settings: memory_backend,
        )

    cli_context.set_context_factory(factory)
    yield fake_api
    cli_context.reset_context_factory()
