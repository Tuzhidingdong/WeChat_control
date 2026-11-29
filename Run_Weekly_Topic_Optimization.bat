@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
echo ========================================================
echo   WeChat Weekly Topic Optimization (Independent BAT)
echo ========================================================
call "%~dp0scripts\run_weekly_analytics.bat"
set "EXIT_CODE=%ERRORLEVEL%"
echo.
echo ========================================================
echo   Weekly Topic Optimization finished [ExitCode=%EXIT_CODE%]
echo   Log: data\logs\analytics_scheduler.log
echo   Shared Plan: data\strategy\weekly_topic_plan.json
echo ========================================================
pause
exit /b %EXIT_CODE%
