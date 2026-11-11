@echo off
chcp 65001 >nul
cd /d "E:\Agent\WeChat"
if not exist "data\logs" mkdir "data\logs"
set "LOGFILE=data\logs\analytics_scheduler.log"
set "FINAL_RC=0"
echo ======================================================== >> "%LOGFILE%"
echo   WeChat Weekly Analytics Scraper ^& UCB Model Updater >> "%LOGFILE%"
echo   Triggered at %date% %time% >> "%LOGFILE%"
echo ======================================================== >> "%LOGFILE%"
python scripts\analytics_collector.py --account all --days 14 >> "%LOGFILE%" 2>&1
if errorlevel 1 set "FINAL_RC=1"
echo. >> "%LOGFILE%"
echo ======================================================== >> "%LOGFILE%"
echo Weekly analytics job finished at %date% %time% [ExitCode=%FINAL_RC%] >> "%LOGFILE%"
echo ======================================================== >> "%LOGFILE%"
exit /b %FINAL_RC%
