"""Exception hierarchy. Messages must never contain secret values."""


class MultiAIError(Exception):
    """Base class for all expected, user-facing errors."""

    exit_code = 1


class ConfigError(MultiAIError):
    """Invalid configuration file or setting."""


class AccountNotFoundError(MultiAIError):
    """No account matches the given name/provider."""


class AmbiguousAccountError(MultiAIError):
    """A bare account name matches accounts from more than one provider."""


class AccountExistsError(MultiAIError):
    """An account with that name already exists for the provider."""


class InvalidNameError(MultiAIError):
    """Account name does not satisfy the naming rules."""


class CredentialError(MultiAIError):
    """Credential storage is unavailable or a credential could not be read/written."""


class CredentialBackendUnavailableError(CredentialError):
    """No secure credential backend is usable on this system."""


class AuthenticationFailedError(MultiAIError):
    """The provider rejected the credential."""


class ProviderError(MultiAIError):
    """The provider API returned an unexpected error or was unreachable."""


class UnsupportedOperationError(MultiAIError):
    """The operation is not supported for this provider/auth type."""
