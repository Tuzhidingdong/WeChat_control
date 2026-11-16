from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_install_wechat_drafts_task_invokes_bat_scheduled() -> None:
    ps1 = (REPO_ROOT / "scripts" / "Install_WeChat_Drafts_Task.ps1").read_text(encoding="utf-8")
    assert "Run_WeChat_Drafts.bat" in ps1
    assert "--scheduled" in ps1
    assert "WeChat_Drafts_Autonomous_0100" in ps1
    assert "WeChat_Daily_Draft_Automation" in ps1


def test_install_and_uninstall_heartbeat_task_scripts_exist() -> None:
    install_ps1 = (REPO_ROOT / "scripts" / "Install_UCAS_WebVPN_Heartbeat_Task.ps1").read_text(encoding="utf-8")
    uninstall_ps1 = (REPO_ROOT / "scripts" / "Uninstall_UCAS_WebVPN_Heartbeat_Task.ps1").read_text(encoding="utf-8")
    assert "UCAS_WebVPN_Heartbeat" in install_ps1
    assert "vpn_heartbeat.py" in install_ps1
    assert "--service" in install_ps1
    assert "MultipleInstances IgnoreNew" in install_ps1
    assert "UCAS_WebVPN_Heartbeat" in uninstall_ps1
    assert "Unregister-ScheduledTask" in uninstall_ps1
