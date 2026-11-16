@echo off
setlocal
cd /d "%~dp0"
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\Run_WeChat_Drafts.ps1" -Mode collect
set "EXITCODE=%ERRORLEVEL%"
echo.
if "%EXITCODE%"=="0" (
    echo Diagnostic bundle created under logs\launcher.
) else (
    echo Could not create the diagnostic bundle. Check logs\launcher.
)
pause
exit /b %EXITCODE%
