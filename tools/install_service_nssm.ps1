# Install the warmup as a true Windows Service via NSSM.
#
# Advantages over the Task Scheduler approach in install.ps1:
#   - Runs without anyone logged in (survives reboots even on a locked screen)
#   - Auto-restart on crash is built into the service control manager itself
#   - Standard Services.msc / `sc query` / `nssm status` for monitoring
#
# REQUIRES: run from an ELEVATED PowerShell (Run as administrator).
# Downloads nssm.exe to tools\nssm.exe if not already present.

param(
    [string]$ServiceName = "darkzwarmer",
    [string]$NssmUrl     = "https://nssm.cc/release/nssm-2.24.zip"
)

$ErrorActionPreference = 'Stop'
# PS7+ otherwise turns nssm.exe's expected "Can't open service!" (first install)
# into a terminating error. We handle native exit codes ourselves.
$PSNativeCommandUseErrorActionPreference = $false

function Assert-Admin {
    $isAdmin = (New-Object Security.Principal.WindowsPrincipal(
        [Security.Principal.WindowsIdentity]::GetCurrent()
    )).IsInRole([Security.Principal.WindowsBuiltInRole]'Administrator')
    if (-not $isAdmin) {
        Write-Host "ERROR: must run as Administrator." -ForegroundColor Red
        Write-Host "Right-click PowerShell -> Run as administrator, then re-run." -ForegroundColor Yellow
        exit 1
    }
}

function Invoke-Quiet {
    param([scriptblock]$Block)
    try { & $Block *>&1 | Out-Null } catch { }
    $global:LASTEXITCODE = 0
}

Assert-Admin

$projectDir = Split-Path -Parent $PSScriptRoot
$toolsDir   = Join-Path $projectDir "tools"
$nssmPath   = Join-Path $toolsDir "nssm.exe"
$mainPy     = Join-Path $projectDir "main.py"

# Auto-detect Python (override with $env:DARKZWARMER_PYTHON).
$pythonExe = $env:DARKZWARMER_PYTHON
if (-not $pythonExe) { $pythonExe = (Get-Command python  -ErrorAction SilentlyContinue).Source }
if (-not $pythonExe) { $pythonExe = (Get-Command python3 -ErrorAction SilentlyContinue).Source }
if (-not $pythonExe) { Write-Host "ERROR: Python not found on PATH." -ForegroundColor Red; exit 1 }

if (-not (Test-Path $nssmPath)) {
    Write-Host "Downloading NSSM..." -ForegroundColor Cyan
    $zipPath = Join-Path $env:TEMP "nssm.zip"
    $extractDir = Join-Path $env:TEMP "nssm-extract"
    Invoke-WebRequest -Uri $NssmUrl -OutFile $zipPath -UseBasicParsing
    if (Test-Path $extractDir) { Remove-Item -Recurse -Force $extractDir }
    Expand-Archive -Path $zipPath -DestinationPath $extractDir
    $found = Get-ChildItem -Path $extractDir -Recurse -Filter "nssm.exe" |
             Where-Object { $_.FullName -match "win64" } |
             Select-Object -First 1
    if (-not $found) {
        Write-Host "Could not locate win64\nssm.exe in the archive." -ForegroundColor Red
        exit 2
    }
    Copy-Item $found.FullName $nssmPath
    Remove-Item $zipPath -Force
    Remove-Item $extractDir -Recurse -Force
    Write-Host "  installed at $nssmPath"
}

# Idempotent: stop + remove any existing service of the same name first.
Invoke-Quiet { & $nssmPath stop   $ServiceName }
Invoke-Quiet { & $nssmPath remove $ServiceName confirm }

Write-Host "Installing service '$ServiceName' (python: $pythonExe)..." -ForegroundColor Cyan
& $nssmPath install $ServiceName $pythonExe $mainPy
& $nssmPath set $ServiceName AppDirectory   $projectDir
& $nssmPath set $ServiceName AppStdout      (Join-Path $projectDir "service.stdout.log")
& $nssmPath set $ServiceName AppStderr      (Join-Path $projectDir "service.stderr.log")
& $nssmPath set $ServiceName AppRotateFiles  1
& $nssmPath set $ServiceName AppRotateOnline 1
& $nssmPath set $ServiceName AppRotateBytes  5000000
& $nssmPath set $ServiceName Start           SERVICE_AUTO_START
& $nssmPath set $ServiceName AppExit Default Restart
& $nssmPath set $ServiceName AppRestartDelay 60000

Write-Host "Starting service..." -ForegroundColor Cyan
& $nssmPath start $ServiceName

Write-Host ""
Write-Host "Service installed and running." -ForegroundColor Green
Write-Host "Status : & '$nssmPath' status $ServiceName"
Write-Host "Stop   : & '$nssmPath' stop   $ServiceName"
Write-Host "Remove : & '$nssmPath' remove $ServiceName confirm"
Write-Host "Logs   : $projectDir\service.stdout.log + warmup.log"
