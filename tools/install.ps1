# One-shot installer (Task Scheduler approach):
#   1. Disable sleep / hibernate on AC power (so the warmup keeps running)
#   2. Register a Task Scheduler entry that auto-launches main.py at logon and
#      restarts it on failure
#
# The task XML is generated here from a template so nothing machine-specific is
# committed to the repo. Re-runnable: registering the same task replaces it.

param(
    [string]$TaskName = "Darkzwarmer Warmup"
)

$ErrorActionPreference = 'Stop'
$projectDir  = Split-Path -Parent $PSScriptRoot
$runPs1      = Join-Path $projectDir "tools\run.ps1"
$generatedXml = Join-Path $projectDir "tools\task.generated.xml"
$currentUser = "$env:USERDOMAIN\$env:USERNAME"

Write-Host "1/2  Disabling sleep / hibernate on AC power..." -ForegroundColor Cyan
powercfg /change standby-timeout-ac 0   | Out-Null
powercfg /change hibernate-timeout-ac 0 | Out-Null
powercfg /change monitor-timeout-ac 0   | Out-Null
Write-Host "     done."

Write-Host "2/2  Registering Task Scheduler entry '$TaskName'..." -ForegroundColor Cyan

$xml = @"
<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.4" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>darkzwarmer email warmup runtime. Auto-starts on logon and restarts on failure.</Description>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
      <UserId>$currentUser</UserId>
    </LogonTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>$currentUser</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>true</RunOnlyIfNetworkAvailable>
    <IdleSettings>
      <StopOnIdleEnd>false</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>7</Priority>
    <RestartOnFailure>
      <Interval>PT1M</Interval>
      <Count>99</Count>
    </RestartOnFailure>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>powershell.exe</Command>
      <Arguments>-NoProfile -ExecutionPolicy Bypass -File "$runPs1"</Arguments>
      <WorkingDirectory>$projectDir</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"@

# Task Scheduler XML must be UTF-16 to match the declared encoding.
$xml | Out-File -FilePath $generatedXml -Encoding unicode

schtasks /Create /TN $TaskName /XML $generatedXml /F | Out-Null
if ($LASTEXITCODE -ne 0) {
    Write-Host "schtasks failed with exit code $LASTEXITCODE" -ForegroundColor Red
    exit $LASTEXITCODE
}
Write-Host "     done."

Write-Host ""
Write-Host "Installed. The warmup will:" -ForegroundColor Green
Write-Host "  - launch automatically when '$currentUser' logs in"
Write-Host "  - restart itself every 1 minute if it crashes, up to 99 times"
Write-Host "  - keep running while the PC is on AC (sleep disabled)"
Write-Host ""
Write-Host "Start now (without rebooting):  schtasks /Run /TN '$TaskName'" -ForegroundColor Yellow
Write-Host "Check status:                   schtasks /Query /TN '$TaskName' /V /FO LIST" -ForegroundColor Yellow
Write-Host "Uninstall:                      powershell -ExecutionPolicy Bypass -File `"$projectDir\tools\uninstall.ps1`"" -ForegroundColor Yellow
