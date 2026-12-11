# MultiAI Account Manager installer for Windows (PowerShell).
#
# One line, from anywhere:
#   irm https://raw.githubusercontent.com/chsrajavarma8/multiai/main/scripts/install.ps1 | iex
#
# From a downloaded copy of the repository:
#   .\scripts\install.ps1
#
# Optional:  $env:MULTIAI_SOURCE = "<pip requirement or path>"  to install something else.
& {
    $ErrorActionPreference = "Stop"
    $Repo = "chsrajavarma8/multiai"

    # What to install: this checkout if run from one, otherwise the latest code on GitHub
    # (a zip download, so git is not required).
    $local = if ($PSScriptRoot) { Split-Path -Parent $PSScriptRoot } else { $null }
    if ($env:MULTIAI_SOURCE) {
        $target = $env:MULTIAI_SOURCE
    } elseif ($local -and (Test-Path (Join-Path $local "pyproject.toml"))) {
        $target = $local
    } else {
        $target = "https://github.com/$Repo/archive/refs/heads/main.zip"
    }

    # Find Python 3.12+ (py launcher first, then python on PATH).
    $python = $null
    $candidates = New-Object System.Collections.Generic.List[object]
    if (Get-Command py -ErrorAction SilentlyContinue) {
        foreach ($v in "-3.14", "-3.13", "-3.12", "-3") { $candidates.Add(@("py", $v)) }
    }
    if (Get-Command python -ErrorAction SilentlyContinue) { $candidates.Add(@("python")) }
    foreach ($c in $candidates) {
        $exe = $c[0]; $rest = @($c | Select-Object -Skip 1)
        # A missing version makes py.exe write to stderr; in Windows PowerShell that is an
        # error record, so probe with errors non-fatal and judge by the exit code only.
        $ErrorActionPreference = "Continue"
        try {
            & $exe @rest -c "import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)" 2>&1 |
                Out-Null
            $ok = ($LASTEXITCODE -eq 0)
        } catch {
            $ok = $false
        }
        $ErrorActionPreference = "Stop"
        if ($ok) { $python = $c; break }
    }
    if (-not $python) {
        Write-Host "Python 3.12 or newer is required." -ForegroundColor Red
        Write-Host "Install it with:  winget install Python.Python.3.13"
        Write-Host "or from https://www.python.org/downloads/  (tick 'Add python.exe to PATH'),"
        Write-Host "then open a new terminal and run this installer again."
        return
    }
    $pyExe = $python[0]; $pyArgs = @($python | Select-Object -Skip 1)

    Write-Host "Installing MultiAI Account Manager from: $target"
    if (Get-Command pipx -ErrorAction SilentlyContinue) {
        pipx install --force $target
        if ($LASTEXITCODE -ne 0) { throw "pipx install failed." }
    } else {
        $venv = Join-Path $env:LOCALAPPDATA "multiai-manager\venv"
        if (-not (Test-Path "$venv\Scripts\python.exe")) { & $pyExe @pyArgs -m venv $venv }
        # If multiai is open in another terminal its .exe is locked: Windows refuses to
        # overwrite it but allows renaming, so move it aside and clean up old ones.
        Get-ChildItem "$venv\Scripts" -Filter "multiai*.exe.old-*" -ErrorAction SilentlyContinue |
            ForEach-Object { Remove-Item $_.FullName -Force -ErrorAction SilentlyContinue }
        $stamp = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
        $locked = 0
        foreach ($exeFile in @(Get-ChildItem "$venv\Scripts" -Filter "multiai*.exe" -ErrorAction SilentlyContinue)) {
            try { Rename-Item $exeFile.FullName "$($exeFile.Name).old-$stamp" -ErrorAction Stop }
            catch { $locked++ }
        }
        if ($locked -gt 0) {
            # Undo the renames that did succeed, then explain instead of letting pip fail.
            Get-ChildItem "$venv\Scripts" -Filter "*.old-$stamp" -ErrorAction SilentlyContinue |
                ForEach-Object { Rename-Item $_.FullName ($_.Name -replace "\.old-$stamp$", "") }
            Write-Host ""
            Write-Host "MultiAI is still running in another window, so it can't be updated." -ForegroundColor Yellow
            Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
                Where-Object { $_.Name -eq "multiai.exe" } |
                ForEach-Object { Write-Host "  running: $($_.CommandLine.Trim()) (process $($_.ProcessId))" }
            Write-Host "Finish or close that command (Ctrl+C), then run this installer again."
            return
        }
        & "$venv\Scripts\python.exe" -m pip install --quiet --disable-pip-version-check --upgrade pip
        & "$venv\Scripts\python.exe" -m pip install --quiet --disable-pip-version-check --upgrade $target
        $pipFailed = ($LASTEXITCODE -ne 0)
        # Put back any launcher pip did not replace (e.g. when the install failed).
        Get-ChildItem "$venv\Scripts" -Filter "multiai*.exe.old-$stamp" -ErrorAction SilentlyContinue |
            ForEach-Object {
                $orig = Join-Path $_.DirectoryName ($_.Name -replace "\.old-$stamp$", "")
                if (-not (Test-Path $orig)) { Rename-Item $_.FullName (Split-Path $orig -Leaf) }
            }
        if ($pipFailed) { throw "pip install failed." }
        $bin = "$venv\Scripts"
        $userPath = [Environment]::GetEnvironmentVariable("Path", "User")
        if (($userPath -split ";") -notcontains $bin) {
            [Environment]::SetEnvironmentVariable("Path", (($userPath.TrimEnd(';'), $bin) -join ";"), "User")
        }
        if (($env:Path -split ";") -notcontains $bin) { $env:Path = "$env:Path;$bin" }
    }

    Write-Host ""
    Write-Host "MultiAI installed." -ForegroundColor Green
    Write-Host "Next steps (in a NEW terminal):"
    Write-Host "  multiai init                 # set up secure key storage"
    Write-Host "  multiai add claude           # add an account"
    Write-Host "  multiai shell install        # optional: a different account per terminal"
    Write-Host ""
    Write-Host "Update later by running the same install command again."
}
