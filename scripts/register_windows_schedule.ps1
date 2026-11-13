# PowerShell script to register:
# 1. Daily 01:00 AM scheduled task for WeChat Multi-Article Draft Automation (`WeChat_Daily_Draft_Automation`)
# 2. Weekly Sunday 11:30 PM (23:30) scheduled task for WeChat Analytics Scraping & UCB Update (`WeChat_Weekly_Analytics_Sync`)

$RepoRoot = Split-Path -Parent $PSScriptRoot
# The legacy daily draft scheduler has been retired.
# Use Install_WeChat_Drafts_Task.ps1 to install the independent OpenCode CLI workflow.
# This legacy helper deliberately does not register or modify any daily draft task.
Write-Host "Daily draft scheduling is now managed by Install_WeChat_Drafts_Task.ps1." -ForegroundColor Yellow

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
