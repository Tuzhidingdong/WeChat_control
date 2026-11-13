@echo off
setlocal
cd /d "%~dp0"
set "MODE=manual"
if /I "%~1"=="--scheduled" set "MODE=scheduled"
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\Run_WeChat_Drafts.ps1" -Mode %MODE%
set "EXITCODE=%ERRORLEVEL%"
if /I "%MODE%"=="manual" (
    echo.
    if "%EXITCODE%"=="0" (
        echo WeChat draft workflow completed successfully.
    ) else (
        echo WeChat draft workflow failed. Check logs\launcher\latest_error.txt
    )
    pause
)
exit /b %EXITCODE%
