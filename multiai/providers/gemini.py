"""Google Gemini provider.

Official authentication methods:

* **Gemini API key** (Google AI Studio / Gemini Developer API). Keys belong to
  Google Cloud projects; you can hold keys for many projects and Google
  accounts. Sent in the ``x-goog-api-key`` header (never in the URL, so keys do
  not end up in proxy or server logs).
* **Vertex AI** - Gemini on Google Cloud, authorised via IAM using Application
  Default Credentials or a service-account file. MultiAI stores only the
  project, location and (optionally) the *path* to a credentials file; Google's
  own libraries read the credential.
* **Gemini CLI profile** - an isolated ``GEMINI_CLI_HOME`` in which the official
  ``gemini`` CLI performs its own "Sign in with Google" / API key / Vertex login.

A consumer Google AI Pro/Ultra (formerly Gemini Advanced) subscription is **not**
an API credential; the Gemini API is billed per Cloud project.
"""

from __future__ import annotations

from pathlib import Path

import httpx

from multiai.accounts.models import Account, AuthStatus, AuthType, Provider
from multiai.errors import AuthenticationFailedError, ProviderError, UnsupportedOperationError
from multiai.providers.base import (
    AuthMethodInfo,
    BaseProvider,
    ModelInfo,
    SettingSpec,
    VerifyResult,
)
from multiai.security import Secret

API_BASE = "https://generativelanguage.googleapis.com/v1beta"


class GeminiProvider(BaseProvider):
    provider = Provider.GEMINI
    api_key_env_var = "GEMINI_API_KEY"
    cli_binary = "gemini"
    cli_home_env_var = "GEMINI_CLI_HOME"
    model_env_var = "GEMINI_MODEL"
    cli_login_markers = (".gemini/oauth_creds.json",)
    console_url = "https://aistudio.google.com/apikey"
    usage_url = "https://aistudio.google.com/usage"
    auth_methods = (
        AuthMethodInfo(
            AuthType.API_KEY,
            "Gemini API key (Google AI Studio)",
            "Gemini Developer API access billed to a Google Cloud project. Stored in "
            "your OS keychain.",
            "Yes - add one MultiAI account per key / Cloud project / Google account.",
            "Create a key at https://aistudio.google.com/apikey",
        ),
        AuthMethodInfo(
            AuthType.VERTEX,
            "Vertex AI (Google Cloud IAM)",
            "Uses Application Default Credentials or a service-account file. MultiAI stores "
            "only the project, location and credentials *path* - no secret.",
            "Yes - one account per project/service account.",
            "gcloud auth application-default login  (or create a service account key)",
        ),
        AuthMethodInfo(
            AuthType.CLI_PROFILE,
            "Gemini CLI profile (Sign in with Google - work/school licences)",
            "An isolated GEMINI_CLI_HOME for the official Gemini CLI, which performs the "
            "Google sign-in. Since 18 June 2026 this only works for Gemini Code Assist "
            "Standard/Enterprise (Workspace) accounts - not personal accounts or Google AI "
            "Pro/Ultra; use an API key for those. MultiAI never sees the token.",
            "Yes - each profile directory holds its own independent Gemini CLI login.",
            "Install Gemini CLI, then run: multiai account login <name>",
        ),
    )
    extra_settings = (
        SettingSpec("project", "Google Cloud project id", (AuthType.VERTEX,)),
        SettingSpec("location", "Vertex AI region, e.g. us-central1 or global", (AuthType.VERTEX,)),
        SettingSpec(
            "credentials_file",
            "Path to a service-account JSON file (omit to use Application Default Credentials)",
            (AuthType.VERTEX,),
        ),
    )

    def required_settings(self, auth_type: AuthType) -> list[str]:
        if auth_type is AuthType.VERTEX:
            return ["project", "location"]
        return []

    def key_format_error(self, key: str) -> str | None:
        if key.startswith("ya29.") or key.startswith("1//"):
            return (
                "This is a Google OAuth token, not a Gemini API key. MultiAI does not store "
                "OAuth tokens. Use an AI Studio API key, a 'vertex' account, or a "
                "'cli-profile' account and let Gemini CLI sign in itself."
            )
        return None

    def key_format_warning(self, key: str) -> str | None:
        if not key.startswith("AIza") and not key.startswith("AQ."):
            return "Gemini API keys normally start with 'AIza'."
        return None

    # -- API key -------------------------------------------------------------------
    def _fetch_models(
        self, secret: Secret, client: httpx.Client
    ) -> tuple[httpx.Response, list[ModelInfo]]:
        models: list[ModelInfo] = []
        params: dict[str, str | int] = {"pageSize": 1000}
        response: httpx.Response | None = None
        for _ in range(20):
            response = client.get(
                f"{API_BASE}/models",
                headers={"x-goog-api-key": secret.reveal(), "accept": "application/json"},
                params=params,
                timeout=self.timeout,
            )
            if response.status_code != 200:
                return response, models
            body = response.json()
            for item in body.get("models", []):
                methods = item.get("supportedGenerationMethods", [])
                if "generateContent" not in methods:
                    continue
                model_id = str(item.get("name", "")).removeprefix("models/")
                models.append(ModelInfo(model_id, item.get("displayName", "")))
            token = body.get("nextPageToken")
            if not token:
                break
            params = {"pageSize": 1000, "pageToken": token}
        assert response is not None
        return response, models

    @staticmethod
    def _is_invalid_key(response: httpx.Response) -> bool:
        if response.status_code in (401, 403):
            return True
        if response.status_code == 400:
            text = response.text
            return "API_KEY_INVALID" in text or "API key not valid" in text
        return False

    def _verify_api_key(
        self, account: Account, secret: Secret, client: httpx.Client
    ) -> VerifyResult:
        try:
            response, models = self._fetch_models(secret, client)
        except httpx.HTTPError as exc:
            return VerifyResult(AuthStatus.ERROR, self._network_error_detail(exc, secret))
        if response.status_code == 200:
            return VerifyResult(
                AuthStatus.VALID, f"API key accepted; {len(models)} models available", models
            )
        detail = self._http_error_detail(response, secret)
        if self._is_invalid_key(response):
            return VerifyResult(AuthStatus.INVALID, detail)
        if response.status_code == 429:
            return VerifyResult(AuthStatus.VALID, "Key accepted but currently rate limited")
        return VerifyResult(AuthStatus.ERROR, detail)

    def _list_models_api_key(
        self, account: Account, secret: Secret, client: httpx.Client
    ) -> list[ModelInfo]:
        try:
            response, models = self._fetch_models(secret, client)
        except httpx.HTTPError as exc:
            raise ProviderError(self._network_error_detail(exc, secret)) from None
        if self._is_invalid_key(response):
            raise AuthenticationFailedError(self._http_error_detail(response, secret))
        if response.status_code != 200:
            raise ProviderError(self._http_error_detail(response, secret))
        return models

    # -- Vertex AI -----------------------------------------------------------------
    def _verify_other(self, account: Account, client: httpx.Client) -> VerifyResult:
        if account.auth_type is not AuthType.VERTEX:
            return super()._verify_other(account, client)
        missing = [
            k for k in self.required_settings(AuthType.VERTEX) if not account.settings.get(k)
        ]
        if missing:
            return VerifyResult(
                AuthStatus.MISSING_CREDENTIAL, f"Missing settings: {', '.join(missing)}"
            )
        cred_file = account.settings.get("credentials_file")
        if cred_file and not Path(str(cred_file)).expanduser().is_file():
            return VerifyResult(AuthStatus.MISSING_CREDENTIAL, f"File not found: {cred_file}")
        try:
            import google.auth  # type: ignore[import-not-found]
            import google.auth.transport.requests  # type: ignore[import-not-found]
        except ImportError:
            return VerifyResult(
                AuthStatus.UNVERIFIED,
                "Install the optional extra to verify Vertex credentials: "
                "pip install 'multiai-manager[vertex]'",
            )
        try:
            scopes = ["https://www.googleapis.com/auth/cloud-platform"]
            if cred_file:
                from google.oauth2 import service_account  # type: ignore[import-not-found]

                creds = service_account.Credentials.from_service_account_file(
                    str(Path(str(cred_file)).expanduser()), scopes=scopes
                )
            else:
                creds, _ = google.auth.default(scopes=scopes)
            creds.refresh(google.auth.transport.requests.Request())
        except Exception as exc:
            return VerifyResult(
                AuthStatus.INVALID, f"Could not obtain Google credentials: {type(exc).__name__}"
            )
        return VerifyResult(
            AuthStatus.VALID,
            "Google Cloud credentials resolved (Vertex AI API access depends on IAM roles)",
        )

    def _list_models_other(self, account: Account, client: httpx.Client) -> list[ModelInfo]:
        raise UnsupportedOperationError(
            "Model listing for Vertex AI accounts is not implemented; see "
            "https://cloud.google.com/vertex-ai/generative-ai/docs/models"
        )

    def _extra_env(self, account: Account) -> dict[str, str]:
        if account.auth_type is not AuthType.VERTEX:
            return {}
        env = {
            "GOOGLE_GENAI_USE_VERTEXAI": "true",
            "GOOGLE_CLOUD_PROJECT": str(account.settings.get("project", "")),
            "GOOGLE_CLOUD_LOCATION": str(account.settings.get("location", "")),
        }
        cred_file = account.settings.get("credentials_file")
        if cred_file:
            env["GOOGLE_APPLICATION_CREDENTIALS"] = str(Path(str(cred_file)).expanduser())
        return {k: v for k, v in env.items() if v}
