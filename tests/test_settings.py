import pytest

from multiai.config.settings import AppPaths, load_settings, save_settings
from multiai.errors import ConfigError


def test_defaults_without_config(home):
    s = load_settings()
    assert s.credential_backend == "auto"
    assert s.http_timeout == 15.0
    assert s.paths.config_dir == home.resolve()


def test_roundtrip_config(home):
    s = load_settings()
    s.credential_backend = "encrypted-file"
    s.http_timeout = 7.5
    s.verify_on_add = False
    path = save_settings(s)
    text = path.read_text(encoding="utf-8")
    assert "Secrets are NEVER stored here" in text
    loaded = load_settings()
    assert loaded.credential_backend == "encrypted-file"
    assert loaded.http_timeout == 7.5
    assert loaded.verify_on_add is False


def test_env_backend_override(home, monkeypatch):
    monkeypatch.setenv("MULTIAI_CREDENTIAL_BACKEND", "keyring")
    assert load_settings().credential_backend == "keyring"


def test_invalid_backend_rejected(home, monkeypatch):
    monkeypatch.setenv("MULTIAI_CREDENTIAL_BACKEND", "plaintext")
    with pytest.raises(ConfigError):
        load_settings()


def test_corrupt_config(home):
    paths = AppPaths.resolve()
    paths.ensure()
    paths.config_file.write_text("[credentials\nbackend=", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_settings()


def test_example_config_is_valid(home):
    from pathlib import Path

    example = Path(__file__).parent.parent / "examples" / "config.example.toml"
    paths = AppPaths.resolve()
    paths.ensure()
    paths.config_file.write_text(example.read_text(encoding="utf-8"), encoding="utf-8")
    s = load_settings()
    assert s.credential_backend in ("auto", "keyring", "encrypted-file")
