from pathlib import Path


def test_stage7_has_no_verify_grounding_assertions_call():
    src = Path("E:/Agent/WeChat/scripts/multi_draft_builder.py").read_text(encoding="utf-8")
    assert "verify_grounding_assertions" not in src
    assert "UPSTREAM_GROUNDING_LOCK_MISSING" in src
