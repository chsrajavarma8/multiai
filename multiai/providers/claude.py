"""Anthropic Claude provider.

Official authentication methods relevant to a third-party tool:

* **Claude Console API keys** (``sk-ant-api...``) - the only credential a
  third-party application may use to call the Claude API. Multiple keys from
  multiple organizations/workspaces are fine; each MultiAI account holds one.
* **Claude Code profiles** - Claude Pro/Max/Team subscriptions authenticate
  *Claude Code itself* via OAuth. Anthropic's terms do not allow other tools to
  use those OAuth tokens, so MultiAI never reads them. Instead, a ``cli-profile``
  account is an isolated ``CLAUDE_CONFIG_DIR`` in which the official ``claude``
  binary performs and stores its own login.

A Claude Pro/Max subscription does **not** include Claude API credits; API keys
are billed separately through the Claude Console.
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

API_BASE = "https://api.anthropic.com"
ANTHROPIC_VERSION = "2023-06-01"


class ClaudeProvider(BaseProvider):
    provider = Provider.CLAUDE
    api_key_env_var = "ANTHROPIC_API_KEY"
    cli_binary = "claude"
    cli_home_env_var = "CLAUDE_CONFIG_DIR"
    model_env_var = "ANTHROPIC_MODEL"
    cli_login_markers = (".credentials.json",)
    console_url = "https://platform.claude.com/settings/keys"
    usage_url = "https://platform.claude.com/usage"
    auth_methods = (
        AuthMethodInfo(
            AuthType.API_KEY,
            "Claude Console API key",
            "Pay-as-you-go Claude API access. Stored in your OS keychain.",
            "Yes - add one MultiAI account per key/organization/workspace.",
            "Create a key at https://platform.claude.com/settings/keys",
        ),
        AuthMethodInfo(
            AuthType.CLI_PROFILE,
            "Claude Code profile (Pro/Max/Team/Enterprise or Console login)",
            "An isolated CLAUDE_CONFIG_DIR for the official Claude Code CLI. "
            "Claude Code performs the login; MultiAI never sees the token.",
            "Yes - each profile directory holds its own independent Claude Code login.",
            "Install Claude Code, then run: multiai account login <name>",
        ),
    )
    extra_settings = (
        SettingSpec(
            "workspace_id",
            "Anthropic workspace id sent as 'anthropic-workspace-id' (multi-workspace keys)",
            (AuthType.API_KEY,),
        ),
    )

    def key_format_error(self, key: str) -> str | None:
        if key.startswith("sk-ant-oat"):
            return (
                "This is a Claude subscription OAuth token, not an API key. Anthropic's terms "
                "do not permit third-party tools to use subscription tokens, so MultiAI will "
                "not store it. Use a Claude Console API key, or add a 'cli-profile' account "
                "and let Claude Code log in itself."
            )
        return None

    def key_format_warning(self, key: str) -> str | None:
        if key.startswith("sk-ant-admin"):
            return "This looks like an Admin API key; it cannot call the Messages/Models API."
        if not key.startswith("sk-ant-"):
            return "Claude API keys normally start with 'sk-ant-'."
        return None

    def _headers(self, account: Account, secret: Secret) -> dict[str, str]:
        headers = {
            "x-api-key": secret.reveal(),
            "anthropic-version": ANTHROPIC_VERSION,
            "accept": "application/json",
        }
        workspace = account.settings.get("workspace_id")
        if workspace:
            headers["anthropic-workspace-id"] = str(workspace)
        return headers

    def _fetch_models(
        self, account: Account, secret: Secret, client: httpx.Client
    ) -> tuple[httpx.Response, list[ModelInfo]]:
        models: list[ModelInfo] = []
        params: dict[str, str | int] = {"limit": 1000}
        response: httpx.Response | None = None
        for _ in range(20):  # hard cap on pagination
            response = client.get(
                f"{API_BASE}/v1/models",
                headers=self._headers(account, secret),
                params=params,
                timeout=self.timeout,
            )
            if response.status_code != 200:
                return response, models
            body = response.json()
            for item in body.get("data", []):
                models.append(ModelInfo(item.get("id", ""), item.get("display_name", "")))
            if not body.get("has_more") or not body.get("last_id"):
                break
            params = {"limit": 1000, "after_id": body["last_id"]}
        assert response is not None
        return response, models

    def _verify_api_key(
        self, account: Account, secret: Secret, client: httpx.Client
    ) -> VerifyResult:
        try:
            response, models = self._fetch_models(account, secret, client)
        except httpx.HTTPError as exc:
            return VerifyResult(AuthStatus.ERROR, self._network_error_detail(exc, secret))
        limits = {
            k: v for k, v in response.headers.items() if k.lower().startswith("anthropic-ratelimit")
        }
        code = response.status_code
        if code == 200:
            return VerifyResult(
                AuthStatus.VALID,
                f"API key accepted; {len(models)} models available",
                models,
                limits,
            )
        detail = self._http_error_detail(response, secret)
        if code in (401, 403):
            return VerifyResult(AuthStatus.INVALID, detail)
        if code == 429:
            return VerifyResult(
                AuthStatus.VALID, "Key accepted but currently rate limited", [], limits
            )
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
