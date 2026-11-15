@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "SKIPCOL=-SkipCollections"

:parse_args
if "%~1"=="" goto run
if /I "%~1"=="--skip-collections" set "SKIPCOL=-SkipCollections"
if /I "%~1"=="-SkipCollections" set "SKIPCOL=-SkipCollections"
if /I "%~1"=="--with-collections" set "SKIPCOL="
if /I "%~1"=="-WithCollections" set "SKIPCOL="
shift
goto parse_args

:run
echo [启动] WeChat 双账号前置检查 (Preflight)...
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\Run_WeChat_Drafts.ps1" -Mode preflight %SKIPCOL%
set "EXITCODE=%ERRORLEVEL%"
if not defined EXITCODE set "EXITCODE=2"

echo.
if "%EXITCODE%"=="0" goto preflight_passed

:preflight_failed
echo [结束] 前置检查失败 (退出码: %EXITCODE%)。请查看 data\autonomous_runs\preflight_last.json 中的阻塞项。
goto preflight_pause

:preflight_passed
echo [结束] 前置检查通过 (PREFLIGHT PASSED)。未启动任何 Worker，未创建任何草稿。

:preflight_pause
echo 按任意键退出...
pause >nul
exit /b %EXITCODE%
