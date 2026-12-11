"""Open a new terminal window pinned to specific accounts (``multiai open``).

The new window inherits ``MULTIAI_<PROVIDER>_ACCOUNT`` variables, so every
``multiai`` command typed in it uses those accounts, independently of any other
terminal. No secrets are placed in the new window's environment or command
line; ``multiai`` resolves them from the credential store when needed.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from collections.abc import Mapping

from multiai.errors import UnsupportedOperationError

_LINUX_TERMINALS = (
    ("x-terminal-emulator", "-e"),
    ("gnome-terminal", "--"),
    ("konsole", "-e"),
    ("xfce4-terminal", "-x"),
    ("kitty", ""),
    ("alacritty", "-e"),
    ("wezterm", "start"),
    ("xterm", "-e"),
)


def open_terminal(env_vars: Mapping[str, str], title: str, command: list[str] | None = None) -> str:
    """Launch a new terminal window. Returns a short description of what was opened.

    *env_vars*, *title* and *command* must only contain validated, shell-safe
    tokens (account names, provider names, fixed sub-commands).
    """
    env = {**os.environ, **env_vars}
    cmd_text = " ".join(command) if command else ""

    if sys.platform == "win32":
        shell = shutil.which("pwsh") or shutil.which("powershell")
        if not shell:
            raise UnsupportedOperationError("PowerShell was not found.")
        script = f"$Host.UI.RawUI.WindowTitle = '{title}'; multiai current"
        if cmd_text:
            script += f"; {cmd_text}"
        subprocess.Popen(
            [shell, "-NoExit", "-NoLogo", "-Command", script],
            env=env,
            creationflags=subprocess.CREATE_NEW_CONSOLE,  # type: ignore[attr-defined]
        )
        return f"new {os.path.basename(shell)} window"

    exports = " ".join(f"export {k}={v};" for k, v in env_vars.items())
    inner = f"printf '\\033]0;{title}\\007'; multiai current; {cmd_text}".rstrip("; ")

    if sys.platform == "darwin":
        apple = f"{exports} {inner}".replace("\\", "\\\\").replace('"', '\\"')
        subprocess.Popen(
            [
                "osascript",
                "-e",
                f'tell application "Terminal" to do script "{apple}"',
                "-e",
                'tell application "Terminal" to activate',
            ]
        )
        return "new Terminal.app window"

    user_shell = os.environ.get("SHELL") or "/bin/sh"
    script = f"{inner}; exec {user_shell}"
    for name, flag in _LINUX_TERMINALS:
        exe = shutil.which(name)
        if not exe:
            continue
        argv = [exe]
        if flag:
            argv.append(flag)
        argv += [user_shell, "-c", script]
        subprocess.Popen(argv, env=env, start_new_session=True)
        return f"new {name} window"
    raise UnsupportedOperationError(
        "No supported terminal emulator found. In any terminal run:  "
        + " ".join(f"export {k}={v}" for k, v in env_vars.items())
    )
