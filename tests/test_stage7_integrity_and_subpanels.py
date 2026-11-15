import sys
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.literature_typesetter import verify_grounding_assertions


def test_figure5_missing_middle_subpanel_h_blocked():
    bundle = {
        "figures": [
            {
                "fig_id": 5,
                "full_caption": "Fig. 5 | AIMD simulation.",
                "subpanels_detected": ["a", "b", "c", "d", "e", "f", "g", "h", "i"],
                "subpanel_clauses": {},
            }
        ]
    }
    md = (
        "![图 5 ｜ AIMD模拟。a 图a。b 图b。c 图c。d 图d。e 图e。f 图f。g 图g。i 图i。]"
        "(https://example.com/fig_5.png)"
    )
    with pytest.raises(AssertionError, match="SUBPANEL_TRUNCATION_VIOLATION"):
        verify_grounding_assertions(bundle, md)


def test_multi_draft_builder_has_no_stage7_duplicate_veto():
    src = Path("E:/Agent/WeChat/scripts/multi_draft_builder.py").read_text(encoding="utf-8")
    assert "DUPLICATE / HISTORICAL DATA REUSE VIOLATION" not in src
    assert "UPSTREAM_SELECTION_INTEGRITY_VIOLATION" in src
