import json
import sys
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.literature_typesetter import verify_grounding_assertions

BUNDLE_PATH = Path("E:/Agent/WeChat/data/literature_cache/10_1038_s41467-026-78208-2/pdf_extracted/full_paper_bundle.json")


def _make_md_for_figures(figures, cap_override=None):
    parts = []
    for f in figures:
        fid = f["fig_id"]
        cap = (cap_override or {}).get(fid)
        if cap is None:
            subs = f.get("subpanels_detected") or list((f.get("subpanel_clauses") or {}).keys())
            sub_txt = " ".join(f"{s} 测试子图。" for s in subs)
            cap = f"图 {fid} ｜ 测试标题。{sub_txt}"
        parts.append(f"![{cap}](https://example.com/fig_{fid}.png)")
    return "\n\n".join(parts)


def test_figure3_real_bundle_recovers_ef_subpanels():
    bundle = json.loads(BUNDLE_PATH.read_text(encoding="utf-8"))
    figures = bundle["figures"]
    fig3_cap = (
        "图 3 ｜ 用于监测Fe3+浓度影响的原位电化学表征。e 不同Fe3+浓度下的循环伏安（CV）曲线。"
        "蓝色箭头：Fe3+氧化为Fe(H)的氧化峰随Fe3+浓度升高而增强。"
        "f Fe3+调控BDD阳极双电层（EDL）机制示意图（IHP：内亥姆霍兹层，OHP：外亥姆霍兹层）。"
    )
    md = _make_md_for_figures(figures, cap_override={3: fig3_cap})
    verify_grounding_assertions(bundle, md)


def test_fabricated_subpanels_still_blocked_when_no_clauses():
    bundle = {
        "figures": [
            {
                "fig_id": 1,
                "full_caption": "Fig. 1 | Simple schematic.",
                "subpanels_detected": [],
                "subpanel_clauses": {},
            }
        ]
    }
    md = "![图 1 ｜ 示意图。a 虚构子图。](https://example.com/fig_1.png)"
    with pytest.raises(AssertionError, match="SUBPANEL_HALLUCINATION_VIOLATION"):
        verify_grounding_assertions(bundle, md)
