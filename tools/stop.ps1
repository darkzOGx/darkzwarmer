# Clean shutdown of the warmup. Use this instead of `schtasks /End`, which
# kills only the wrapper and leaves the python child orphaned.
#
# Reads warmup.pid (written by tools\run.ps1) and kills the python process
# directly. Falls back to a command-line filter for any stragglers.

param(
    [string]$TaskName = "Darkzwarmer Warmup"
)

$ErrorActionPreference = 'Continue'
$projectDir = Split-Path -Parent $PSScriptRoot
$pidFile    = Join-Path $projectDir "warmup.pid"

if (Test-Path $pidFile) {
    $childPid = (Get-Content $pidFile -ErrorAction SilentlyContinue | Select-Object -First 1).Trim()
    if ($childPid) {
        Write-Host "Stopping warmup python child PID $childPid..." -ForegroundColor Cyan
        Stop-Process -Id $childPid -Force -ErrorAction SilentlyContinue
    }
    Remove-Item $pidFile -ErrorAction SilentlyContinue
}

# Belt-and-suspenders: kill any leftover `python main.py` started from this project.
$orphans = Get-CimInstance Win32_Process |
    Where-Object { $_.Name -eq 'python.exe' -and $_.CommandLine -like '*main.py*' }
foreach ($p in $orphans) {
    Write-Host "Killing orphan PID $($p.ProcessId)..." -ForegroundColor Yellow
    Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
}

schtasks /End /TN $TaskName 2>&1 | Out-Null
Write-Host "Stopped." -ForegroundColor Green
