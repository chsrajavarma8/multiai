"""Application paths and the user configuration file (config.toml).

Environment overrides:

* ``MULTIAI_HOME`` - put config, database and profiles under one directory
  (useful for portable installs and tests).
* ``MULTIAI_CREDENTIAL_BACKEND`` - ``auto`` | ``keyring`` | ``encrypted-file``.
* ``MULTIAI_PASSPHRASE`` - passphrase for the encrypted-file backend
  (prefer the interactive prompt; env vars can leak via process listings).
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from platformdirs import user_config_dir, user_data_dir

from multiai.errors import ConfigError

APP_NAME = "multiai"
CONFIG_FILENAME = "config.toml"
DB_FILENAME = "accounts.db"
VAULT_FILENAME = "credentials.vault"

VALID_BACKENDS = ("auto", "keyring", "encrypted-file")


@dataclass(frozen=True)
class AppPaths:
    config_dir: Path
    data_dir: Path

    @property
    def config_file(self) -> Path:
        return self.config_dir / CONFIG_FILENAME

    @property
    def database(self) -> Path:
        return self.data_dir / DB_FILENAME

    @property
    def vault(self) -> Path:
        return self.data_dir / VAULT_FILENAME

    @property
    def profiles_dir(self) -> Path:
        return self.data_dir / "profiles"

    @classmethod
    def resolve(cls) -> AppPaths:
        home = os.environ.get("MULTIAI_HOME")
        if home:
            root = Path(home).expanduser().resolve()
            return cls(config_dir=root, data_dir=root)
        return cls(
            config_dir=Path(user_config_dir(APP_NAME, appauthor=False)),
            data_dir=Path(user_data_dir(APP_NAME, appauthor=False)),
        )

    def ensure(self) -> None:
        for directory in (self.config_dir, self.data_dir, self.profiles_dir):
            directory.mkdir(parents=True, exist_ok=True)
            _restrict_dir(directory)


def _restrict_dir(path: Path) -> None:
    """Make a directory private to the current user (no-op where unsupported)."""
    if os.name == "posix":
        try:
            path.chmod(0o700)
        except OSError:  # pragma: no cover - e.g. dirs we do not own
            pass


@dataclass
class Settings:
    credential_backend: str = "auto"
    http_timeout: float = 15.0
    verify_on_add: bool = True
    dashboard_models_limit: int = 8
    paths: AppPaths = field(default_factory=AppPaths.resolve)

    def to_toml_dict(self) -> dict[str, dict[str, Any]]:
        return {
            "credentials": {"backend": self.credential_backend},
            "network": {"timeout": self.http_timeout},
            "accounts": {"verify_on_add": self.verify_on_add},
            "dashboard": {"models_limit": self.dashboard_models_limit},
        }


def load_settings(paths: AppPaths | None = None) -> Settings:
    paths = paths or AppPaths.resolve()
    data: dict[str, Any] = {}
    if paths.config_file.exists():
        try:
            data = tomllib.loads(paths.config_file.read_text(encoding="utf-8"))
        except (tomllib.TOMLDecodeError, OSError) as exc:
            raise ConfigError(f"Could not read {paths.config_file}: {exc}") from exc

    settings = Settings(paths=paths)
    settings.credential_backend = str(
        _get(data, "credentials", "backend", settings.credential_backend)
    )
    settings.http_timeout = float(_get(data, "network", "timeout", settings.http_timeout))
    settings.verify_on_add = bool(_get(data, "accounts", "verify_on_add", settings.verify_on_add))
    settings.dashboard_models_limit = int(
        _get(data, "dashboard", "models_limit", settings.dashboard_models_limit)
    )

    env_backend = os.environ.get("MULTIAI_CREDENTIAL_BACKEND")
    if env_backend:
        settings.credential_backend = env_backend

    if settings.credential_backend not in VALID_BACKENDS:
        raise ConfigError(
            f"Unknown credential backend {settings.credential_backend!r}; "
            f"expected one of: {', '.join(VALID_BACKENDS)}"
        )
    if settings.http_timeout <= 0:
        raise ConfigError("network.timeout must be positive")
    return settings


def save_settings(settings: Settings) -> Path:
    settings.paths.ensure()
    path = settings.paths.config_file
    path.write_text(_dump_toml(settings.to_toml_dict()), encoding="utf-8")
    return path


def _get(data: dict[str, Any], section: str, key: str, default: Any) -> Any:
    value = data.get(section, {})
    if not isinstance(value, dict):
        raise ConfigError(f"[{section}] must be a table")
    return value.get(key, default)


def _dump_toml(data: dict[str, dict[str, Any]]) -> str:
    """Minimal TOML writer for our flat two-level config (avoids an extra dependency)."""
    lines = ["# MultiAI Account Manager configuration", "# Secrets are NEVER stored here.", ""]
    for section, values in data.items():
        lines.append(f"[{section}]")
        for key, value in values.items():
            lines.append(f"{key} = {_toml_value(value)}")
        lines.append("")
    return "\n".join(lines)


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return repr(value)
    if isinstance(value, str):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    raise ConfigError(f"Unsupported config value type: {type(value).__name__}")
