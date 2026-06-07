# Reverses tools\install.ps1:
#   - removes the Task Scheduler entry
#   - restores default sleep timeouts (30 min) — comment that section out if you
#     want to keep sleep disabled regardless

param(
    [string]$TaskName = "Darkzwarmer Warmup"
)

$ErrorActionPreference = 'Continue'

Write-Host "1/2  Removing Task Scheduler entry '$TaskName'..." -ForegroundColor Cyan
schtasks /Delete /TN $TaskName /F 2>&1 | Out-Null
if ($LASTEXITCODE -eq 0) {
    Write-Host "     removed."
} else {
    Write-Host "     not present (already removed?)" -ForegroundColor Yellow
}

Write-Host "2/2  Restoring default sleep timeouts (30 min on AC)..." -ForegroundColor Cyan
powercfg /change standby-timeout-ac 30   | Out-Null
powercfg /change hibernate-timeout-ac 30 | Out-Null
powercfg /change monitor-timeout-ac 15   | Out-Null
Write-Host "     done."

Write-Host ""
Write-Host "Uninstalled." -ForegroundColor Green
