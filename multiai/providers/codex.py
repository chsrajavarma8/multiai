"""OpenAI Codex provider.

Official authentication methods (https://developers.openai.com/codex/auth):

* **OpenAI API key** (``sk-...`` from platform.openai.com) - usage-based billing.
  Stored in the OS keychain and handed to tools as ``OPENAI_API_KEY``.
* **Sign in with ChatGPT** (Plus / Pro / Business / Enterprise plans) - performed
  by the official ``codex`` CLI itself (``codex login``). A ``cli-profile``
  account is an isolated ``CODEX_HOME`` directory; Codex stores that login in
  ``$CODEX_HOME/auth.json`` (its default "file" credential store). MultiAI only
  checks that the file exists and never reads it.
"""

from __future__ import annotations

import httpx

from multiai.accounts.models import Account, AuthStatus, AuthType, Provider
from multiai.errors import AuthenticationFailedError, ProviderError
from multiai.providers.base import (
    AuthMethodInfo,
    BaseProvider,
    ModelInfo,
    SettingSpec,
    VerifyResult,
)
from multiai.security import Secret

API_BASE = "https://api.openai.com/v1"


class CodexProvider(BaseProvider):
    provider = Provider.CODEX
    api_key_env_var = "OPENAI_API_KEY"
    cli_binary = "codex"
    cli_home_env_var = "CODEX_HOME"
    model_env_var = "OPENAI_MODEL"
    cli_login_markers = ("auth.json",)
    cli_login_args = ("login",)
    console_url = "https://platform.openai.com/api-keys"
    usage_url = "https://platform.openai.com/usage"
    auth_methods = (
        AuthMethodInfo(
            AuthType.CLI_PROFILE,
            "ChatGPT plan through Codex (Plus / Pro / Business)",
            "An isolated CODEX_HOME for the official Codex CLI, which performs the "
            "'Sign in with ChatGPT' login. MultiAI never sees the token.",
            "Yes - each profile directory holds its own independent Codex login.",
            "Install Codex (npm install -g @openai/codex), then: multiai account login <name>",
        ),
        AuthMethodInfo(
            AuthType.API_KEY,
            "OpenAI API key",
            "Usage-based OpenAI API access. Stored in your OS keychain.",
            "Yes - add one MultiAI account per key / project / organization.",
            "Create a key at https://platform.openai.com/api-keys",
        ),
    )
    extra_settings = (
        SettingSpec(
            "organization",
            "OpenAI organization id sent as 'OpenAI-Organization'",
            (AuthType.API_KEY,),
        ),
        SettingSpec("project", "OpenAI project id sent as 'OpenAI-Project'", (AuthType.API_KEY,)),
    )

    def key_format_error(self, key: str) -> str | None:
        if key.startswith("sk-ant-"):
            return "This is an Anthropic Claude key. Add it with: multiai add claude"
        if key.startswith("AIza"):
            return "This is a Google Gemini key. Add it with: multiai add gemini"
        return None

    def key_format_warning(self, key: str) -> str | None:
        if not key.startswith("sk-"):
            return "OpenAI API keys normally start with 'sk-'."
        return None

    def _headers(self, account: Account, secret: Secret) -> dict[str, str]:
        headers = {"authorization": f"Bearer {secret.reveal()}", "accept": "application/json"}
        if org := account.settings.get("organization"):
            headers["openai-organization"] = str(org)
        if project := account.settings.get("project"):
            headers["openai-project"] = str(project)
        return headers

    def _fetch_models(
        self, account: Account, secret: Secret, client: httpx.Client
    ) -> tuple[httpx.Response, list[ModelInfo]]:
        response = client.get(
            f"{API_BASE}/models", headers=self._headers(account, secret), timeout=self.timeout
        )
        models: list[ModelInfo] = []
        if response.status_code == 200:
            models = sorted(
                (ModelInfo(str(m.get("id", ""))) for m in response.json().get("data", [])),
                key=lambda m: m.id,
            )
        return response, models

    def _verify_api_key(
        self, account: Account, secret: Secret, client: httpx.Client
    ) -> VerifyResult:
        try:
            response, models = self._fetch_models(account, secret, client)
        except httpx.HTTPError as exc:
            return VerifyResult(AuthStatus.ERROR, self._network_error_detail(exc, secret))
        limits = {k: v for k, v in response.headers.items() if k.lower().startswith("x-ratelimit")}
        if response.status_code == 200:
            return VerifyResult(
                AuthStatus.VALID,
                f"API key accepted; {len(models)} models available",
                models,
                limits,
            )
        detail = self._http_error_detail(response, secret)
        if response.status_code in (401, 403):
            return VerifyResult(AuthStatus.INVALID, detail)
        if response.status_code == 429:
            return VerifyResult(AuthStatus.VALID, f"Key accepted but limited: {detail}", [], limits)
        return VerifyResult(AuthStatus.ERROR, detail)

    def _list_models_api_key(
        self, account: Account, secret: Secret, client: httpx.Client
    ) -> list[ModelInfo]:
        try:
            response, models = self._fetch_models(account, secret, client)
        except httpx.HTTPError as exc:
            raise ProviderError(self._network_error_detail(exc, secret)) from None
        if response.status_code in (401, 403):
            raise AuthenticationFailedError(self._http_error_detail(response, secret))
        if response.status_code != 200:
            raise ProviderError(self._http_error_detail(response, secret))
        return models
