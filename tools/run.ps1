# Wrapper used by Task Scheduler / NSSM. Sets the working directory and launches
# main.py via Python. stdout/stderr are appended to startup.log so we can see any
# crash output that lands BEFORE Python's own logging is configured.
#
# We track the child python PID so a supervisor (schtasks /End) can kill the
# child too — otherwise an orphaned main.py keeps firing scheduled sends.

$ErrorActionPreference = 'Continue'
$projectDir = Split-Path -Parent $PSScriptRoot
Set-Location $projectDir

# Auto-detect Python on PATH (override by setting $env:DARKZWARMER_PYTHON).
$python = $env:DARKZWARMER_PYTHON
if (-not $python) { $python = (Get-Command python  -ErrorAction SilentlyContinue).Source }
if (-not $python) { $python = (Get-Command python3 -ErrorAction SilentlyContinue).Source }
if (-not $python) {
    "[$(Get-Date -Format o)] ERROR: Python not found on PATH" | Out-File -FilePath (Join-Path $projectDir "startup.log") -Append -Encoding utf8
    exit 1
}

$startupLog = Join-Path $projectDir "startup.log"
$stderrLog  = Join-Path $projectDir "startup.stderr.log"
$pidFile    = Join-Path $projectDir "warmup.pid"

"[$(Get-Date -Format o)] launching main.py with $python" | Out-File -FilePath $startupLog -Append -Encoding utf8

$proc = Start-Process -FilePath $python -ArgumentList 'main.py' `
    -WorkingDirectory $projectDir -NoNewWindow -PassThru `
    -RedirectStandardOutput $startupLog -RedirectStandardError $stderrLog
$proc.Id | Out-File -FilePath $pidFile -Encoding ascii

try {
    $proc.WaitForExit()
    $exitCode = $proc.ExitCode
} finally {
    if (-not $proc.HasExited) {
        "[$(Get-Date -Format o)] wrapper exiting - killing child PID $($proc.Id)" |
            Out-File -FilePath $startupLog -Append -Encoding utf8
        Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
    }
    Remove-Item $pidFile -ErrorAction SilentlyContinue
}

"[$(Get-Date -Format o)] exited with code $exitCode" | Out-File -FilePath $startupLog -Append -Encoding utf8
exit $exitCode
