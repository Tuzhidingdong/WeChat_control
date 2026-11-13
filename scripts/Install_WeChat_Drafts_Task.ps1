param(
    [string]$PythonExe = "",
    [string]$OpenCodeExe = ""
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$RuntimeConfig = Join-Path $RepoRoot "config\windows_runtime.json"
$Initializer = Join-Path $PSScriptRoot "Initialize_WeChat_Drafts.ps1"
$TaskName = "WeChat_Drafts_Autonomous_0100"
$Runner = Join-Path $PSScriptRoot "Run_WeChat_Drafts.ps1"

if (-not (Test-Path -LiteralPath $Initializer -PathType Leaf)) {
    throw "Runtime initializer is missing: $Initializer"
}
# Reuse the same runtime validation as manual launch, then install the task only
# because this installer was explicitly invoked by the operator.
& $Initializer -PythonExe $PythonExe -OpenCodeExe $OpenCodeExe
if (-not (Test-Path -LiteralPath $RuntimeConfig -PathType Leaf)) {
    throw "Runtime initialization did not produce: $RuntimeConfig"
}
$Runtime = Get-Content -LiteralPath $RuntimeConfig -Raw -Encoding UTF8 | ConvertFrom-Json

$PowerShellExe = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"
$Arguments = '-NoLogo -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "' + $Runner + '" -Mode scheduled'
$Action = New-ScheduledTaskAction -Execute $PowerShellExe -Argument $Arguments -WorkingDirectory $RepoRoot
$Trigger = New-ScheduledTaskTrigger -Daily -At "01:00"
$Settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -WakeToRun -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 8)
$UserId = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$Principal = New-ScheduledTaskPrincipal -UserId $UserId -LogonType Interactive -RunLevel Limited
$Task = New-ScheduledTask -Action $Action -Trigger $Trigger -Settings $Settings -Principal $Principal -Description "Runs the WeChat dual-account draft-only workflow daily at 01:00 local time. Never publishes or mass-sends."

Register-ScheduledTask -TaskName $TaskName -InputObject $Task -Force | Out-Null

# Disable only the legacy daily draft task, if it exists. Keep the unrelated
# weekly analytics task and all other Windows tasks untouched.
$LegacyDailyTaskName = "WeChat_Daily_Draft_Automation"
$LegacyDailyTask = Get-ScheduledTask -TaskName $LegacyDailyTaskName -ErrorAction SilentlyContinue
if ($LegacyDailyTask) {
    Disable-ScheduledTask -TaskName $LegacyDailyTaskName | Out-Null
    Write-Host "Disabled legacy duplicate task: $LegacyDailyTaskName" -ForegroundColor Yellow
}
Write-Host "Configured Python: $($Runtime.python_executable) ($($Runtime.python_version))" -ForegroundColor Green
Write-Host "Configured OpenCode CLI: $($Runtime.opencode_cli_path) ($($Runtime.opencode_cli_version))" -ForegroundColor Green
Write-Host "Registered task: $TaskName (daily 01:00, current user interactive session)." -ForegroundColor Green
Write-Host "Screen lock is fine while the user remains signed in. A fully signed-out user session is not supported."
Write-Host "This script changes only the new WeChat_Drafts_Autonomous_0100 task; existing tasks are untouched."
