import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

from render_wechat import RENDERER_VERSION, format_scientific_symbols, render


def test_caption_and_body_share_scientific_formatting():
    md = (
        "正文中包含 Fe3+、H2O2、H2O、Na2SO4、[Fe3+]、[Fe(OH)(H2O)5]2+、kobs、cm−2、cm−1 和 mA cm−2。\n\n"
        "![图 3 ｜ 用于监测Fe3+浓度及H2O2转化的原位表征。a 在Na2SO4中[Fe(OH)(H2O)5]2+与[Fe3+]的kobs对比，电流密度为10 mA cm−2，波数cm−1。](https://example.com/fig3.png)\n"
    )
    html_out = render(md)

    expected_fragments = [
        "Fe<sup>3+</sup>",
        "H<sub>2</sub>O<sub>2</sub>",
        "H<sub>2</sub>O",
        "Na<sub>2</sub>SO<sub>4</sub>",
        "[Fe<sup>3+</sup>]",
        "[Fe(OH)(H<sub>2</sub>O)<sub>5</sub>]<sup>2+</sup>",
        "k<sub>obs</sub>",
        "cm<sup>−2</sup>",
        "cm<sup>−1</sup>",
    ]
    for frag in expected_fragments:
        assert html_out.count(frag) >= 2, f"Expected {frag!r} in both body and caption"

    # Preserve Figure Caption container styling
    assert "font-size:14px;font-weight:700;color:#1e293b;line-height:1.55;margin-bottom:6px;" in html_out
    assert "font-size:13px;line-height:1.7;color:#475569;text-align:justify;text-justify:inter-ideograph;" in html_out


def test_false_positives_and_existing_tags_preserved():
    raw = "H-bond interaction in I, II, and III (2024, Figure 3, 图 3) with <sub>already</sub> and <sup>done</sup>."
    formatted = format_scientific_symbols(raw)
    assert formatted == raw


def test_renderer_version_bumped_for_cache_invalidation():
    assert RENDERER_VERSION != "render_wechat-v1"
    run_daily_text = (ROOT / "scripts" / "run_daily_draft.py").read_text(encoding="utf-8")
    assert '"renderer": "render_wechat-v2"' in run_daily_text
