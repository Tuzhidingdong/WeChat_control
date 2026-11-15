import os
import sys
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import opencode_cli_runner as cli
from translation_validator import validate_translation_chunk


def test_pid_running_handles_windows_errors():
    with patch("os.kill", return_value=None):
        assert cli._pid_running(12345) is True
    with patch("os.kill", side_effect=PermissionError()):
        assert cli._pid_running(12345) is True
    with patch("os.kill", side_effect=OSError(87, "invalid parameter")):
        assert cli._pid_running(12345) is False
    with patch("os.kill", side_effect=SystemError("kill returned with exception")):
        assert cli._pid_running(12345) is False
    assert cli._pid_running(0) is False
    assert cli._pid_running(-1) is False


def test_page_markers_stripped_but_prose_numbers_preserved():
    src = "[--- Page 14 ---]\nThe current is 14 mA cm-2.\n## --- Page 15 ---\n"
    zh_ok = "[--- 第14页 ---]\n电流为 14 mA cm-2。\n## --- 第15页 ---\n"
    res_ok = validate_translation_chunk(src, zh_ok)
    assert res_ok.is_valid, res_ok.reason_code

    # Prose number 14 missing in translation must still fail
    zh_missing = "[--- 第14页 ---]\n电流为 mA cm-2。\n## --- 第15页 ---\n"
    res_missing = validate_translation_chunk(src, zh_missing)
    assert not res_missing.is_valid
    assert res_missing.reason_code == "NUMERIC_MISMATCH"


def test_unit_validation_etx_mu_normalized_and_real_mismatch_blocked():
    # PyMuPDF \x03A -> μA is valid
    src_etx = "Current (\x03A) was measured at 10 mV."
    zh_mu = "在 10 mV 下测量了电流 (μA)。"
    assert validate_translation_chunk(src_etx, zh_mu).is_valid

    # Real unit change (10 A -> 10 μA) must still fail with UNIT_MISMATCH
    src_real = "The current was 10 A."
    zh_wrong = "电流为 10 μA。"
    res_wrong = validate_translation_chunk(src_real, zh_wrong)
    assert not res_wrong.is_valid
    assert res_wrong.reason_code == "UNIT_MISMATCH"
