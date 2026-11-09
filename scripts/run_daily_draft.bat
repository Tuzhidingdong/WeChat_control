@echo off
chcp 65001 >nul
echo ========================================================
echo   WeChat Official Account Daily Draft Automation
echo ========================================================
cd /d "E:\Agent\WeChat"

:: Run end-to-end Python daily pipeline
python scripts\run_daily_draft.py --account guoke_lowcarbon

echo.
echo Daily draft job finished at %date% %time%.
