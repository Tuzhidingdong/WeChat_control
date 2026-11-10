@echo off
chcp 65001 >nul
echo ========================================================
echo   WeChat Official Account Daily Draft Automation
echo ========================================================
cd /d "E:\Agent\WeChat"

echo [*] Starting daily multi-article draft generation for 【国科低碳视界】...
python scripts\run_daily_draft.py --account guoke_lowcarbon

echo.
echo [*] Starting daily multi-article draft generation for 【成核生长】...
python scripts\run_daily_draft.py --account research_subscription

echo.
echo ========================================================
echo Daily draft job for both accounts finished at %date% %time%.
echo ========================================================
