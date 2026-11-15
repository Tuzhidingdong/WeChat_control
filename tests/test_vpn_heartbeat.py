from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import MagicMock

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import vpn_heartbeat  # noqa: E402


def _make_config(tmp_path: Path, cookie_file: Path | str) -> dict:
    return {
        "enabled": True,
        "cookie_file": str(cookie_file),
        "endpoint_url": "https://libywn.ucas.ac.cn/api/authentication/getCurrentUser",
        "interval_seconds": 300,
        "timeout_seconds": 5,
        "default_domain": "libywn.ucas.ac.cn",
        "user_agent": "TestAgent/1.0",
        "state_dir": str(tmp_path / "state"),
    }


def test_run_once_healthy_and_never_logs_cookie_value(tmp_path: Path) -> None:
    cookie_path = tmp_path / "cookies.json"
    secret_val = "SUPER_SECRET_COOKIE_VALUE_DO_NOT_LOG"
    cookie_path.write_text(
        json.dumps([{"name": "wengine_vpn_ticket", "value": secret_val, "domain": "libywn.ucas.ac.cn", "path": "/"}]),
        encoding="utf-8",
    )

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {"success": True, "data": {"username": "tester"}}

    mock_session = MagicMock()
    mock_session.headers = {}
    mock_session.get.return_value = mock_resp

    cfg = _make_config(tmp_path, cookie_path)
    res = vpn_heartbeat.run_once(cfg, session_factory=lambda: mock_session)

    assert res["state"] == vpn_heartbeat.STATE_HEALTHY
    assert res["success"] is True
    assert res["http_status"] == 200
    assert res["cookie_count"] == 1
    assert res["consecutive_failures"] == 0

    status_text = (tmp_path / "state" / "status.json").read_text(encoding="utf-8")
    log_text = (tmp_path / "state" / "heartbeat.log").read_text(encoding="utf-8")
    assert secret_val not in status_text
    assert secret_val not in log_text


def test_run_once_missing_cookie_file(tmp_path: Path) -> None:
    cfg = _make_config(tmp_path, tmp_path / "nonexistent.json")
    res = vpn_heartbeat.run_once(cfg)
    assert res["state"] == vpn_heartbeat.STATE_COOKIE_FILE_MISSING
    assert res["success"] is False
    assert res["consecutive_failures"] == 1


def test_run_once_invalid_cookie_json(tmp_path: Path) -> None:
    cookie_path = tmp_path / "bad_cookies.json"
    cookie_path.write_text("{not valid json", encoding="utf-8")
    cfg = _make_config(tmp_path, cookie_path)
    res = vpn_heartbeat.run_once(cfg)
    assert res["state"] == vpn_heartbeat.STATE_COOKIE_INVALID
    assert res["success"] is False


def test_run_once_auth_expired_401(tmp_path: Path) -> None:
    cookie_path = tmp_path / "cookies.json"
    cookie_path.write_text(json.dumps([{"name": "sid", "value": "abc"}]), encoding="utf-8")

    mock_resp = MagicMock()
    mock_resp.status_code = 401
    mock_session = MagicMock()
    mock_session.headers = {}
    mock_session.get.return_value = mock_resp

    cfg = _make_config(tmp_path, cookie_path)
    res = vpn_heartbeat.run_once(cfg, session_factory=lambda: mock_session)
    assert res["state"] == vpn_heartbeat.STATE_AUTH_EXPIRED
    assert res["http_status"] == 401
    assert res["consecutive_failures"] == 1


def test_run_once_network_error(tmp_path: Path) -> None:
    cookie_path = tmp_path / "cookies.json"
    cookie_path.write_text(json.dumps([{"name": "sid", "value": "abc"}]), encoding="utf-8")

    mock_session = MagicMock()
    mock_session.headers = {}
    mock_session.get.side_effect = requests.Timeout("timed out")

    cfg = _make_config(tmp_path, cookie_path)
    res = vpn_heartbeat.run_once(cfg, session_factory=lambda: mock_session)
    assert res["state"] == vpn_heartbeat.STATE_NETWORK_ERROR
    assert res["detail"] == "Timeout"
    assert res["consecutive_failures"] == 1
