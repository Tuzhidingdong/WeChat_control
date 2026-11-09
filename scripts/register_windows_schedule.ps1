# PowerShell script to register daily 08:00 AM scheduled task for WeChat Automation
$TaskName = "WeChat_Daily_Draft_Automation"
$Action = New-ScheduledTaskAction -Execute "E:\Agent\WeChat\scripts\run_daily_draft.bat" -WorkingDirectory "E:\Agent\WeChat"
$Trigger = New-ScheduledTaskTrigger -Daily -At 08:00AM
$Settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable

try {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Settings $Settings -Description "Daily 08:00 AM WeChat Multi-Article Draft Generator"
    Write-Host "[SUCCESS] Task '$TaskName' successfully registered to run daily at 08:00 AM!" -ForegroundColor Green
} catch {
    Write-Host "[ERROR] Failed to register task: $_" -ForegroundColor Red
}
