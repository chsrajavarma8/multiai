from multiai.accounts.models import Provider
from multiai.providers.base import BaseProvider, ModelInfo, VerifyResult
from multiai.providers.claude import ClaudeProvider
from multiai.providers.codex import CodexProvider
from multiai.providers.gemini import GeminiProvider

PROVIDER_CLASSES: dict[Provider, type[BaseProvider]] = {
    Provider.GEMINI: GeminiProvider,
    Provider.CLAUDE: ClaudeProvider,
    Provider.CODEX: CodexProvider,
}


def build_providers(timeout: float = 15.0) -> dict[Provider, BaseProvider]:
    return {p: cls(timeout=timeout) for p, cls in PROVIDER_CLASSES.items()}


__all__ = [
    "PROVIDER_CLASSES",
    "BaseProvider",
    "ClaudeProvider",
    "CodexProvider",
    "GeminiProvider",
    "ModelInfo",
    "VerifyResult",
    "build_providers",
]
