# PowerShell script to register:
# 1. Daily 01:00 AM scheduled task for WeChat Multi-Article Draft Automation (`WeChat_Daily_Draft_Automation`)
# 2. Weekly Sunday 11:30 PM (23:30) scheduled task for WeChat Analytics Scraping & UCB Update (`WeChat_Weekly_Analytics_Sync`)

$RepoRoot = Split-Path -Parent $PSScriptRoot
$DailyTaskName = "WeChat_Daily_Draft_Automation"
$DailyAction = New-ScheduledTaskAction -Execute (Join-Path $PSScriptRoot "run_daily_draft.bat") -WorkingDirectory $RepoRoot
$DailyTrigger = New-ScheduledTaskTrigger -Daily -At 01:00AM
$Settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -RestartCount 3 `
    -RestartInterval (New-TimeSpan -Minutes 15) `
    -ExecutionTimeLimit (New-TimeSpan -Hours 6) `
    -MultipleInstances IgnoreNew

try {
    Unregister-ScheduledTask -TaskName $DailyTaskName -Confirm:$false -ErrorAction SilentlyContinue
    Register-ScheduledTask -TaskName $DailyTaskName -Action $DailyAction -Trigger $DailyTrigger -Settings $Settings -Description "Daily 01:00 AM WeChat Multi-Article Draft Generator with bounded retry (v3.1)" | Out-Null
    Write-Host "[SUCCESS] Task '$DailyTaskName' registered to run daily at 01:00 AM!" -ForegroundColor Green
} catch {
    Write-Host "[ERROR] Failed to register daily task: $_" -ForegroundColor Red
}

$WeeklyTaskName = "WeChat_Weekly_Analytics_Sync"
$WeeklyAction = New-ScheduledTaskAction -Execute (Join-Path $PSScriptRoot "run_weekly_analytics.bat") -WorkingDirectory $RepoRoot
$WeeklyTrigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Sunday -At 11:30PM

try {
    Unregister-ScheduledTask -TaskName $WeeklyTaskName -Confirm:$false -ErrorAction SilentlyContinue
    Register-ScheduledTask -TaskName $WeeklyTaskName -Action $WeeklyAction -Trigger $WeeklyTrigger -Settings $Settings -Description "Weekly Sunday 23:30 WeChat Backend Readership Scraper & UCB Bandit Updater" | Out-Null
    Write-Host "[SUCCESS] Task '$WeeklyTaskName' registered to run every Sunday at 11:30 PM (23:30)!" -ForegroundColor Green
} catch {
    Write-Host "[ERROR] Failed to register weekly analytics task: $_" -ForegroundColor Red
}
