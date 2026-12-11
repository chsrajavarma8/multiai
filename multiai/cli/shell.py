"""Shell integration: per-terminal accounts.

A program cannot change its parent shell's environment, so ``multiai use`` needs
a tiny shell function (like nvm/pyenv/conda). The function forwards every
command to the real ``multiai`` executable, except ``use``/``unuse``, whose
output it applies to the *current* terminal only:

    set MULTIAI_CLAUDE_ACCOUNT work
    unset MULTIAI_GEMINI_ACCOUNT

The scripts accept only variables named ``MULTIAI_<PROVIDER>_ACCOUNT`` and the
values are validated account names, so the output cannot inject shell code.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from multiai.errors import ConfigError

MARK_BEGIN = "# >>> multiai shell integration >>>"
MARK_END = "# <<< multiai shell integration <<<"
SUPPORTED_SHELLS = ("powershell", "bash", "zsh")

POWERSHELL_SCRIPT = r"""
$env:MULTIAI_SHELL_HOOK = '1'
function global:multiai {
    $exe = Get-Command multiai -CommandType Application -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if (-not $exe) { Write-Error "multiai executable not found on PATH"; return }
    if ($args.Count -ge 1 -and ($args[0] -eq 'use' -or $args[0] -eq 'unuse')) {
        $rest = @()
        if ($args.Count -gt 1) { $rest = $args[1..($args.Count - 1)] }
        $out = & $exe.Source $args[0] --emit @rest
        if ($LASTEXITCODE -ne 0) { return }
        foreach ($line in @($out)) {
            $p = "$line".Trim() -split '\s+', 3
            if ($p.Count -lt 2 -or $p[1] -notmatch '^MULTIAI_[A-Z]+_ACCOUNT$') { continue }
            if ($p[0] -eq 'set' -and $p.Count -eq 3 -and $p[2] -match '^[A-Za-z0-9._-]+$') {
                Set-Item -Path "Env:$($p[1])" -Value $p[2]
            } elseif ($p[0] -eq 'unset') {
                Remove-Item -Path "Env:$($p[1])" -ErrorAction SilentlyContinue
            }
        }
        $tags = @()
        foreach ($v in 'GEMINI', 'CLAUDE') {
            $val = [Environment]::GetEnvironmentVariable("MULTIAI_${v}_ACCOUNT")
            if ($val) { $tags += "$($v.ToLower())=$val" }
        }
        try {
            $Host.UI.RawUI.WindowTitle = if ($tags) { "multiai: " + ($tags -join ' ') } else { "multiai" }
        } catch {}
        & $exe.Source current
    } else {
        & $exe.Source @args
    }
}
""".strip()

POSIX_SCRIPT = r"""
export MULTIAI_SHELL_HOOK=1
multiai() {
    case "$1" in
        use|unuse)
            __multiai_cmd="$1"; shift
            __multiai_out="$(command multiai "$__multiai_cmd" --emit "$@")" || return $?
            while IFS=' ' read -r __op __var __val; do
                case "$__var" in MULTIAI_*_ACCOUNT) ;; *) continue ;; esac
                case "$__op" in
                    set)
                        case "$__val" in ''|*[!A-Za-z0-9._-]*) continue ;; esac
                        export "$__var=$__val" ;;
                    unset) unset "$__var" ;;
                esac
            done <<EOF
$__multiai_out
EOF
            unset __multiai_cmd __multiai_out __op __var __val
            printf '\033]0;multiai: %s\007' \
                "${MULTIAI_GEMINI_ACCOUNT:+gemini=$MULTIAI_GEMINI_ACCOUNT }${MULTIAI_CLAUDE_ACCOUNT:+claude=$MULTIAI_CLAUDE_ACCOUNT}"
            command multiai current
            ;;
        *) command multiai "$@" ;;
    esac
}
""".strip()


def script_for(shell: str) -> str:
    if shell == "powershell":
        return POWERSHELL_SCRIPT
    if shell in ("bash", "zsh"):
        return POSIX_SCRIPT
    raise ConfigError(f"Unsupported shell {shell!r}. Supported: {', '.join(SUPPORTED_SHELLS)}")


def detect_shell() -> str:
    if os.name == "nt":
        return "powershell"
    shell = Path(os.environ.get("SHELL", "")).name
    if shell in ("bash", "zsh"):
        return shell
    if shell in ("pwsh", "powershell"):
        return "powershell"
    return "bash"


@dataclass
class ProfileTarget:
    shell: str
    path: Path


def profile_targets(shell: str) -> list[ProfileTarget]:
    """Profile files the integration block should be written to."""
    if shell == "bash":
        return [ProfileTarget("bash", Path.home() / ".bashrc")]
    if shell == "zsh":
        zdot = Path(os.environ.get("ZDOTDIR", str(Path.home())))
        return [ProfileTarget("zsh", zdot / ".zshrc")]
    if shell == "powershell":
        targets: list[ProfileTarget] = []
        for exe in ("powershell", "pwsh"):
            path = shutil.which(exe)
            if not path:
                continue
            try:
                result = subprocess.run(
                    [
                        path,
                        "-NoProfile",
                        "-NonInteractive",
                        "-Command",
                        "$PROFILE.CurrentUserAllHosts",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=30,
                    check=False,
                )
            except (OSError, subprocess.TimeoutExpired):
                continue
            line = result.stdout.strip().splitlines()[-1] if result.stdout.strip() else ""
            if line:
                targets.append(ProfileTarget("powershell", Path(line)))
        if not targets:
            raise ConfigError("Could not locate a PowerShell profile path.")
        # Windows PowerShell and pwsh may share nothing; de-duplicate anyway.
        unique = {t.path: t for t in targets}
        return list(unique.values())
    raise ConfigError(f"Unsupported shell {shell!r}. Supported: {', '.join(SUPPORTED_SHELLS)}")


_BLOCK_RE = re.compile(re.escape(MARK_BEGIN) + r".*?" + re.escape(MARK_END) + r"\r?\n?", re.DOTALL)


def _block(shell: str) -> str:
    return f"{MARK_BEGIN}\n# Managed by `multiai shell install`. Remove with `multiai shell uninstall`.\n{script_for(shell)}\n{MARK_END}\n"


def install_into(target: ProfileTarget) -> str:
    """Add or update the integration block. Returns 'installed' or 'updated'."""
    target.path.parent.mkdir(parents=True, exist_ok=True)
    text = target.path.read_text(encoding="utf-8-sig") if target.path.exists() else ""
    block = _block(target.shell)
    if _BLOCK_RE.search(text):
        new_text, action = _BLOCK_RE.sub(lambda _m: block, text, count=1), "updated"
    else:
        sep = "" if not text or text.endswith("\n") else "\n"
        new_text, action = f"{text}{sep}\n{block}" if text else block, "installed"
    if new_text != text:
        if target.path.exists():
            backup = target.path.with_name(target.path.name + ".multiai-backup")
            if not backup.exists():
                backup.write_text(text, encoding="utf-8")
        target.path.write_text(new_text, encoding="utf-8")
    return action


def uninstall_from(target: ProfileTarget) -> bool:
    if not target.path.exists():
        return False
    text = target.path.read_text(encoding="utf-8-sig")
    new_text = _BLOCK_RE.sub("", text)
    if new_text == text:
        return False
    target.path.write_text(new_text, encoding="utf-8")
    return True


def is_installed(target: ProfileTarget) -> bool:
    return target.path.exists() and MARK_BEGIN in target.path.read_text(encoding="utf-8-sig")
