@echo off
chcp 65001 >nul
setlocal EnableExtensions EnableDelayedExpansion
cd /d "%~dp0.."
if not exist "data\logs" mkdir "data\logs"
set "LOGFILE=data\logs\scheduler.log"
set "FINAL_RC=0"

echo ======================================================== >> "%LOGFILE%"
echo   WeChat Official Account Daily Draft Automation >> "%LOGFILE%"
echo   Triggered at %date% %time% >> "%LOGFILE%"
echo ======================================================== >> "%LOGFILE%"

echo [*] Starting unified two-account daily draft workflow... >> "%LOGFILE%"
if defined WECHAT_PYTHON (
    "%WECHAT_PYTHON%" scripts\run_daily.py --workflow drafts --accounts all >> "%LOGFILE%" 2>&1
    set "FINAL_RC=!ERRORLEVEL!"
) else (
    where py >nul 2>&1
    if not errorlevel 1 (
        py -3 scripts\run_daily.py --workflow drafts --accounts all >> "%LOGFILE%" 2>&1
        set "FINAL_RC=!ERRORLEVEL!"
    ) else (
        python scripts\run_daily.py --workflow drafts --accounts all >> "%LOGFILE%" 2>&1
        set "FINAL_RC=!ERRORLEVEL!"
    )
)

echo. >> "%LOGFILE%"
echo ======================================================== >> "%LOGFILE%"
echo Daily draft job finished at %date% %time% [ExitCode=%FINAL_RC%] >> "%LOGFILE%"
echo ======================================================== >> "%LOGFILE%"
exit /b %FINAL_RC%
