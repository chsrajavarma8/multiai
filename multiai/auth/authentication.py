"""Credential intake and official-CLI login flows.

Rules enforced here:

* Secrets are read from a hidden prompt, from stdin, or from a named
  environment variable - never from a command-line argument (which would land
  in shell history and process listings).
* Interactive logins for ``cli-profile`` accounts are delegated to the
  provider's official CLI, run with an isolated config directory. MultiAI does
  not intercept, read or copy the resulting tokens.
"""

from __future__ import annotations

import getpass
import os
import shutil
import subprocess
import sys
from collections.abc import Mapping
from enum import StrEnum
from pathlib import Path
from typing import TextIO

from multiai.errors import CredentialError, UnsupportedOperationError
from multiai.security import Secret


class SecretSource(StrEnum):
    PROMPT = "prompt"
    STDIN = "stdin"
    ENV = "env"


MAX_SECRET_LENGTH = 4096


def _clean(value: str) -> str:
    # Windows PowerShell 5.1 prepends a UTF-8 byte-order mark when piping text to a
    # program ("key" | multiai add ... --key-stdin); strip it or the key is corrupted.
    value = value.strip().lstrip("﻿").strip()
    if not value:
        raise CredentialError("No credential was provided.")
    if not value.isprintable():
        raise CredentialError(
            "Credential contains invisible/control characters; check that you pasted only the key."
        )
    if len(value) > MAX_SECRET_LENGTH:
        raise CredentialError("Credential is unexpectedly long; refusing to store it.")
    if any(ch.isspace() for ch in value):
        raise CredentialError("Credential contains whitespace; check that you pasted only the key.")
    return value


def read_secret(
    source: SecretSource,
    *,
    prompt: str = "API key",
    env_var: str | None = None,
    stdin: TextIO | None = None,
    environ: Mapping[str, str] | None = None,
) -> Secret:
    """Obtain a secret from the requested source without echoing it."""
    if source is SecretSource.PROMPT:
        if not sys.stdin.isatty():
            raise CredentialError(
                "No interactive terminal for a hidden prompt. Use --key-stdin or --key-env."
            )
        return Secret(_clean(getpass.getpass(f"{prompt} (input hidden): ")))
    if source is SecretSource.STDIN:
        stream = stdin or sys.stdin
        return Secret(_clean(stream.readline()))
    if source is SecretSource.ENV:
        if not env_var:
            raise CredentialError("An environment variable name is required.")
        env = environ if environ is not None else os.environ
        value = env.get(env_var)
        if not value:
            raise CredentialError(f"Environment variable {env_var} is not set or empty.")
        return Secret(_clean(value))
    raise CredentialError(f"Unknown secret source {source!r}")  # pragma: no cover


def child_environment(extra: Mapping[str, str], *, scrub: tuple[str, ...] = ()) -> dict[str, str]:
    """Build an environment for a child process.

    Variables in *scrub* are removed first, so a key from one account (or from
    the parent shell) can never leak into a process launched for another.
    """
    env = {k: v for k, v in os.environ.items() if k not in scrub}
    env.update(extra)
    return env


def run_official_cli(
    binary: str,
    env: Mapping[str, str],
    args: list[str] | None = None,
    cwd: Path | None = None,
) -> int:
    """Run a provider's official CLI interactively with the given environment."""
    path = shutil.which(binary)
    if not path:
        raise UnsupportedOperationError(
            f"The official '{binary}' CLI was not found on PATH. Install it first:\n"
            + {
                "claude": "  https://code.claude.com/docs/en/setup",
                "gemini": "  npm install -g @google/gemini-cli",
                "codex": "  npm install -g @openai/codex",
            }.get(binary, "")
        )
    completed = subprocess.run([path, *(args or [])], env=dict(env), cwd=cwd, check=False)
    return completed.returncode
