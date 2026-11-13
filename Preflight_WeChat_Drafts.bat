@echo off
setlocal
cd /d "%~dp0"
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\Run_WeChat_Drafts.ps1" -Mode preflight
set "EXITCODE=%ERRORLEVEL%"
echo.
if "%EXITCODE%"=="0" (
    echo PREFLIGHT PASSED. No Worker was started and no draft was created.
) else (
    echo PREFLIGHT FAILED. Read data\autonomous_runs\preflight_last.json for the blocking item.
)
pause
exit /b %EXITCODE%
