from __future__ import annotations

import pathlib
import re
import sys

import fitz
import pytest
from PIL import Image

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import render_wechat
from literature_pdf_extractor import LiteraturePdfExtractor


def _cjk_italic_matches(html_text: str) -> list[str]:
    ems = re.findall(r"<(?:em|i)\b[^>]*>.*?</(?:em|i)>", html_text, flags=re.S | re.I)
    return [m for m in ems if re.search(r"[\u4e00-\u9fff]", m)]


def test_chinese_prose_with_chemical_asterisks_not_italicized():
    samples = [
        "围绕 CO 向乙醇/乙烯的关键分支，中间体演化显示：例如 *CH2CHOH 向 *CH2CH 的转化在热力学上可能优于继续保氧加氢。",
        "原位表面增强拉曼光谱识别出 Cu–*CO、Cu–*OH 特征，在高频区与 *C–C–O、*CH2CHO 及 *CO 相关。",
        "引入 N-甲基咪唑促进 *OH 从电极–电解质界面脱附后，乙醇选择性受界面 *OH 组织调控。",
        "在*CO吸附与*OH脱附过程中，反应路径发生显著分化。",
        "电荷密度差定义为 Δρ = ρ*CxHyO(H) – ρ* – ρCxHyO(H)，其中各符号代表对应吸附态。",
    ]
    for sample in samples:
        out = render_wechat.inline(sample)
        assert _cjk_italic_matches(out) == [], f"Unexpected CJK italic in: {out}"
        assert "<em>" not in out and "<i>" not in out


def test_real_run_slot1_markdown_produces_zero_cjk_italics():
    slot1_path = (
        REPO_ROOT
        / "data"
        / "daily_runs"
        / "2026-11-26"
        / "guoke_lowcarbon"
        / "20261126T230419-4a4bedf1"
        / "slot1.md"
    )
    if not slot1_path.exists():
        pytest.skip("Real run slot1.md not present")
    md_text = slot1_path.read_text(encoding="utf-8")
    cjk_italics: list[str] = []
    for line in md_text.splitlines():
        out = render_wechat.inline(line)
        cjk_italics.extend(_cjk_italic_matches(out))
    assert cjk_italics == []


def test_intentional_english_italics_and_adjacent_styles_preserved():
    mixed = (
        "**核心发现**：杭州团队发表于 *Nature Communications*，"
        "结合 *in situ* 光谱与 *k* = 1.2 的动力学分析，在 H2O 中实现 CO2 还原"
        "（详见 [原文](https://doi.org/10.1038/s41467-026-79510-9)）。"
    )
    out = render_wechat.inline(mixed)
    assert "<strong>核心发现：</strong>" in out
    assert "<em>Nature Communications</em>" in out
    assert "<em>in situ</em>" in out
    assert "<em>k</em>" in out
    assert "H<sub>2</sub>O" in out
    assert "CO<sub>2</sub>" in out
    assert '<a href="https://doi.org/10.1038/s41467-026-79510-9"' in out
    assert _cjk_italic_matches(out) == []


def test_img_tag_uses_unclipped_responsive_style():
    out = render_wechat.render("![图3 ｜ 原位拉曼光谱](https://example.com/fig3.png)")
    assert "max-width:100%;height:auto;" in out
    assert "object-fit:cover" not in out
    assert "overflow:hidden" not in out


def test_synthetic_top_tick_and_wide_panel_gap_not_clipped(tmp_path: pathlib.Path):
    doc = fitz.open()
    page = doc.new_page(width=595, height=790)
    # Left panel at x=50..355, y=45..300
    page.draw_rect(fitz.Rect(50, 45, 355, 300), color=(0, 0, 0), width=1.2)
    # Top y-axis tick '100' inside top of figure (y < 60, near_vis=True)
    page.insert_text((56, 56), "100", fontsize=7)
    # Right panel separated by 36pt horizontal gap (x=391..545, y=45..300)
    page.draw_rect(fitz.Rect(391, 45, 545, 300), color=(0, 0, 1), fill=(0.2, 0.4, 0.8), width=1.2)
    cap_rect = fitz.Rect(40, 320, 295, 360)
    page.insert_text((40, 335), "Fig. 1 | Synthetic multi-panel test.", fontsize=8)

    ext = LiteraturePdfExtractor()
    raw_vis = ext._collect_page_visual_rects(page)
    cls = ext._classify_page_lines(page, [cap_rect], raw_vis)
    assert all(ln["text"].strip() != "100" for ln in cls["lines"] if ln["role"] == "MARGINALIA")

    crop_box, ex, prot = ext._infer_figure_bbox_details(page, cap_rect, 0.0, [cap_rect], cls)
    assert crop_box is not None
    assert crop_box[1] <= 46.0, f"Top edge clipped: {crop_box}"
    assert crop_box[2] >= 540.0, f"Right panel clipped: {crop_box}"

    out_png = tmp_path / "synthetic_fig.png"
    ext._render_clean_figure(page, crop_box, ex, out_png, 200, protected_visual_rects=prot)
    with Image.open(out_png) as im:
        expected_ratio = (crop_box[2] - crop_box[0]) / (crop_box[3] - crop_box[1])
        actual_ratio = im.width / im.height
        assert abs(actual_ratio - expected_ratio) < 0.08
        # Verify right-panel blue pixels exist in the rendered image
        right_crop = im.crop((int(im.width * 0.75), int(im.height * 0.2), im.width - 5, int(im.height * 0.8)))
        extrema = right_crop.getextrema()
        assert extrema[0][0] < 200  # non-white content present on right side


def test_real_paper_fig3_and_fig4_not_truncated(tmp_path: pathlib.Path):
    paper_pdf = (
        REPO_ROOT
        / "data"
        / "literature_cache"
        / "10_1038_s41467-026-79510-9"
        / "paper.pdf"
    )
    if not paper_pdf.exists():
        pytest.skip("Real paper.pdf not present")

    doc = fitz.open(str(paper_pdf))
    ext = LiteraturePdfExtractor()

    # Fig. 3 (Page 5): previously clipped to [50.6, 62.84, 421.43, 355.17]
    p5 = doc[4]
    cap3 = fitz.Rect(39.69, 357.45, 295.94, 416.0)
    box3, ex3, prot3 = ext._infer_figure_bbox_details(p5, cap3, 0.0, [cap3])
    assert box3 is not None
    assert box3[1] <= 42.0
    assert box3[2] >= 540.0
    out3 = tmp_path / "fig3.png"
    ext._render_clean_figure(p5, box3, ex3, out3, 250, protected_visual_rects=prot3)
    with Image.open(out3) as im3:
        assert im3.width >= 1650
        assert im3.height >= 1050

    # Fig. 4 (Page 6): previously clipped to [50.49, 65.39, 550.49, 315.85]
    p6 = doc[5]
    cap4 = fitz.Rect(39.69, 318.04, 295.99, 376.54)
    box4, ex4, prot4 = ext._infer_figure_bbox_details(p6, cap4, 0.0, [cap4])
    assert box4 is not None
    assert box4[1] <= 42.0
    assert box4[2] >= 540.0
    out4 = tmp_path / "fig4.png"
    ext._render_clean_figure(p6, box4, ex4, out4, 250, protected_visual_rects=prot4)
    with Image.open(out4) as im4:
        assert im4.width >= 1650
        assert im4.height >= 930
