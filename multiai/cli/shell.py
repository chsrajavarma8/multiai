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

import contextlib
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from multiai.errors import ConfigError

MARK_BEGIN = "# >>> multiai shell integration >>>"
MARK_END = "# <<< multiai shell integration <<<"
SUPPORTED_SHELLS = ("powershell", "cmd", "bash", "zsh")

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
        foreach ($v in 'GEMINI', 'CLAUDE', 'CODEX') {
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
                "${MULTIAI_GEMINI_ACCOUNT:+gemini=$MULTIAI_GEMINI_ACCOUNT }${MULTIAI_CLAUDE_ACCOUNT:+claude=$MULTIAI_CLAUDE_ACCOUNT }${MULTIAI_CODEX_ACCOUNT:+codex=$MULTIAI_CODEX_ACCOUNT}"
            command multiai current
            ;;
        *) command multiai "$@" ;;
    esac
}
""".strip()


# Windows Command Prompt: a batch file run through a doskey macro executes inside the
# user's own cmd.exe, so it can change that window's environment. Values are assigned
# with quoted `set "VAR=value"` and shown via delayed expansion, so even a malicious
# value could not inject commands; only the two known variable names are accepted.
CMD_SCRIPT = r"""@echo off
rem Managed by `multiai shell install`. Remove with `multiai shell uninstall`.
if /i "%~1"=="use" goto multiai_apply
if /i "%~1"=="unuse" goto multiai_apply
multiai.exe %*
exit /b %errorlevel%
:multiai_apply
set "MULTIAI_SHELL_HOOK=1"
set "multiai_applied="
for /f "usebackq tokens=1-3" %%a in (`multiai.exe %* --emit`) do (
  if /i "%%a"=="set" if /i "%%b"=="MULTIAI_CLAUDE_ACCOUNT" set "MULTIAI_CLAUDE_ACCOUNT=%%c" & set "multiai_applied=1"
  if /i "%%a"=="set" if /i "%%b"=="MULTIAI_GEMINI_ACCOUNT" set "MULTIAI_GEMINI_ACCOUNT=%%c" & set "multiai_applied=1"
  if /i "%%a"=="unset" if /i "%%b"=="MULTIAI_CLAUDE_ACCOUNT" set "MULTIAI_CLAUDE_ACCOUNT=" & set "multiai_applied=1"
  if /i "%%a"=="unset" if /i "%%b"=="MULTIAI_GEMINI_ACCOUNT" set "MULTIAI_GEMINI_ACCOUNT=" & set "multiai_applied=1"
  if /i "%%a"=="set" if /i "%%b"=="MULTIAI_CODEX_ACCOUNT" set "MULTIAI_CODEX_ACCOUNT=%%c" & set "multiai_applied=1"
  if /i "%%a"=="unset" if /i "%%b"=="MULTIAI_CODEX_ACCOUNT" set "MULTIAI_CODEX_ACCOUNT=" & set "multiai_applied=1"
)
if not defined multiai_applied exit /b 1
set "multiai_applied="
call :multiai_title
multiai.exe current
exit /b 0
:multiai_title
setlocal EnableDelayedExpansion
title multiai: claude=!MULTIAI_CLAUDE_ACCOUNT! gemini=!MULTIAI_GEMINI_ACCOUNT! codex=!MULTIAI_CODEX_ACCOUNT!
endlocal
exit /b 0
"""

CMD_HOOK_NAME = "multiai_cmd_hook.cmd"
_AUTORUN_KEY = r"Software\Microsoft\Command Processor"


def script_for(shell: str) -> str:
    if shell == "cmd":
        return CMD_SCRIPT
    if shell == "powershell":
        return POWERSHELL_SCRIPT
    if shell in ("bash", "zsh"):
        return POSIX_SCRIPT
    raise ConfigError(f"Unsupported shell {shell!r}. Supported: {', '.join(SUPPORTED_SHELLS)}")


def _windows_parent_shell() -> str | None:
    """Name of the shell that started us on Windows: walk up past multiai.exe/python.exe."""
    try:
        import ctypes
        from ctypes import wintypes

        class PROCESSENTRY32W(ctypes.Structure):
            _fields_ = [
                ("dwSize", wintypes.DWORD),
                ("cntUsage", wintypes.DWORD),
                ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t),
                ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", ctypes.c_long),
                ("dwFlags", wintypes.DWORD),
                ("szExeFile", ctypes.c_wchar * 260),
            ]

        k32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        snap = k32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
        if not snap or snap == wintypes.HANDLE(-1).value:
            return None
        procs: dict[int, tuple[int, str]] = {}
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(entry)
        more = k32.Process32FirstW(snap, ctypes.byref(entry))
        while more:
            procs[entry.th32ProcessID] = (entry.th32ParentProcessID, entry.szExeFile.lower())
            more = k32.Process32NextW(snap, ctypes.byref(entry))
        k32.CloseHandle(snap)
    except Exception:
        return None
    pid = os.getpid()
    for _ in range(10):
        parent = procs.get(pid)
        if parent is None:
            return None
        pid = parent[0]
        name = procs.get(pid, (0, ""))[1]
        if name == "cmd.exe":
            return "cmd"
        if name in ("powershell.exe", "pwsh.exe"):
            return "powershell"
        if name in ("bash.exe", "sh.exe"):
            return "bash"
        if name == "zsh.exe":
            return "zsh"
    return None


def detect_shell() -> str:
    if os.name == "nt":
        return _windows_parent_shell() or "powershell"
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


# ----------------------------------------------------------------------------- cmd.exe
def _autorun_entry(hook: Path) -> str:
    return f'doskey multiai="{hook}" $*'


def _read_autorun() -> str:
    import winreg  # type: ignore[import-not-found]

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _AUTORUN_KEY) as key:
            value, _kind = winreg.QueryValueEx(key, "AutoRun")
            return str(value)
    except OSError:
        return ""


def _write_autorun(value: str) -> None:
    import winreg  # type: ignore[import-not-found]

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _AUTORUN_KEY) as key:
        if value:
            winreg.SetValueEx(key, "AutoRun", 0, winreg.REG_SZ, value)
        else:
            with contextlib.suppress(OSError):
                winreg.DeleteValue(key, "AutoRun")


def _without_our_entry(autorun: str) -> str:
    parts = [p.strip() for p in autorun.split("&")]
    return " & ".join(p for p in parts if p and CMD_HOOK_NAME not in p)


def cmd_install(hook_dir: Path) -> tuple[str, Path]:
    """Write the hook batch file and register it via the cmd AutoRun doskey macro."""
    if os.name != "nt":
        raise ConfigError("Command Prompt integration is only available on Windows.")
    hook_dir.mkdir(parents=True, exist_ok=True)
    hook = hook_dir / CMD_HOOK_NAME
    # Batch files need CRLF line endings.
    hook.write_text(CMD_SCRIPT.replace("\n", "\r\n"), encoding="ascii", newline="")
    current = _read_autorun()
    action = "updated" if CMD_HOOK_NAME in current else "installed"
    rest = _without_our_entry(current)
    _write_autorun(" & ".join(x for x in (rest, _autorun_entry(hook)) if x))
    return action, hook


def cmd_uninstall(hook_dir: Path) -> bool:
    if os.name != "nt":
        return False
    current = _read_autorun()
    removed = CMD_HOOK_NAME in current
    if removed:
        _write_autorun(_without_our_entry(current))
    with contextlib.suppress(OSError):
        (hook_dir / CMD_HOOK_NAME).unlink()
    return removed


def cmd_activate_here(hook: Path) -> bool:
    """Define the doskey macro in the *current* console so this cmd window works right away.

    Doskey macros belong to the console window, so a child process (us) can add one for
    the cmd.exe that started it. The command line is passed verbatim (no re-quoting).
    """
    if os.name != "nt" or not hook.is_file():
        return False
    try:
        result = subprocess.run(
            f'doskey /exename=cmd.exe multiai="{hook}" $*',
            capture_output=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


def cmd_hook_path(data_dir: Path) -> Path:
    return data_dir / "shell" / CMD_HOOK_NAME


def cmd_installed() -> bool:
    return os.name == "nt" and CMD_HOOK_NAME in _read_autorun()
