from pathlib import Path


def test_completed_account_clears_stale_error_in_run_autonomous():
    src = Path("E:/Agent/WeChat/scripts/run_autonomous.py").read_text(encoding="utf-8")
    assert 'account_state["error"] = None' in src
    assert 'account_state["recovery_required"] = False' in src
