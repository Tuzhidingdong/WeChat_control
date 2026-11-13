param(
    [string]$PythonExe = "",
    [string]$OpenCodeExe = ""
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$ConfigDir = Join-Path $RepoRoot "config"
$RuntimeConfig = Join-Path $ConfigDir "windows_runtime.json"
$TaskName = "WeChat_Drafts_Autonomous_0100"
$Runner = Join-Path $PSScriptRoot "Run_WeChat_Drafts.ps1"

if (-not $PythonExe) {
    if ($env:WECHAT_PYTHON_EXE) {
        $PythonExe = $env:WECHAT_PYTHON_EXE
    } else {
        $PythonCommand = Get-Command python -CommandType Application -ErrorAction SilentlyContinue |
            Select-Object -First 1
        if ($PythonCommand) { $PythonExe = $PythonCommand.Source }
    }
}
if (-not $PythonExe -or -not (Test-Path -LiteralPath $PythonExe -PathType Leaf)) {
    throw "Python was not found. Re-run with -PythonExe 'D:\path\to\python.exe'."
}

$VersionText = (& $PythonExe --version 2>&1 | Out-String).Trim()
if ($LASTEXITCODE -ne 0) { throw "Cannot execute Python: $VersionText" }
$VersionMatch = [regex]::Match($VersionText, "(\d+)\.(\d+)")
if (-not $VersionMatch.Success -or
    [int]$VersionMatch.Groups[1].Value -lt 3 -or
    ([int]$VersionMatch.Groups[1].Value -eq 3 -and [int]$VersionMatch.Groups[2].Value -lt 10)) {
    throw "Python 3.10 or newer is required. Detected: $VersionText"
}

if (-not $OpenCodeExe) {
    if ($env:OPENCODE_CLI_PATH) {
        $OpenCodeExe = $env:OPENCODE_CLI_PATH
    } else {
        $OpenCodeCommand = Get-Command opencode -CommandType Application -ErrorAction SilentlyContinue |
            Select-Object -First 1
        if ($OpenCodeCommand) { $OpenCodeExe = $OpenCodeCommand.Source }
    }
}
if (-not $OpenCodeExe -or -not (Test-Path -LiteralPath $OpenCodeExe -PathType Leaf)) {
    throw "OpenCode CLI was not found. Re-run with -OpenCodeExe 'C:\path\to\opencode.exe' or set OPENCODE_CLI_PATH."
}

New-Item -ItemType Directory -Force -Path $ConfigDir | Out-Null
$Runtime = [ordered]@{
    python_executable = (Resolve-Path -LiteralPath $PythonExe).Path
    python_version = $VersionText
    opencode_cli_path = (Resolve-Path -LiteralPath $OpenCodeExe).Path
    installed_at = (Get-Date).ToString("o")
    project_root = $RepoRoot
}
$Runtime | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $RuntimeConfig -Encoding UTF8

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
Write-Host "Configured Python: $PythonExe" -ForegroundColor Green
Write-Host "Configured OpenCode CLI: $OpenCodeExe" -ForegroundColor Green
Write-Host "Registered task: $TaskName (daily 01:00, current user interactive session)." -ForegroundColor Green
Write-Host "Screen lock is fine while the user remains signed in. A fully signed-out user session is not supported."
Write-Host "This script changes only the new WeChat_Drafts_Autonomous_0100 task; existing tasks are untouched."
