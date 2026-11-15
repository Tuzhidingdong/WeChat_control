import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import render_wechat


def test_renderer_version_is_v3():
    assert render_wechat.RENDERER_VERSION == "render_wechat-v3"


def test_figure_caption_dedup_and_no_decimal_split():
    md = (
        "![图 1 ｜ 图 1 | 0.5 M 硫酸与 0.2 M 磷酸盐缓冲液中的电化学性能。"
        "a 极化曲线；b 塔菲尔斜率；c 稳定性测试。](https://example.com/fig1.png)"
    )
    html_out = render_wechat.render(md)
    assert html_out.count("图 1") == 1
    assert "0.5 M" in html_out
    assert "0.2 M" in html_out
    assert "a 极化曲线" in html_out
    assert "b 塔菲尔斜率" in html_out
    assert "c 稳定性测试" in html_out


def test_figure_caption_strips_english_figure_and_fig_prefixes():
    md2 = "![图 2 | Figure 2. 原位拉曼光谱表征。](https://example.com/fig2.png)"
    html2 = render_wechat.render(md2)
    assert html2.count("图 2") == 1
    assert "Figure 2" not in html2
    assert "原位拉曼光谱表征" in html2

    md3 = "![图 3 ｜ Fig. 3 催化反应路径示意图。](https://example.com/fig3.png)"
    html3 = render_wechat.render(md3)
    assert html3.count("图 3") == 1
    assert "Fig. 3" not in html3
    assert "催化反应路径示意图" in html3


def test_abnormal_chinese_spaces_cleaned_and_scientific_spaces_preserved():
    text = (
        "催化剂的 多样性 与配体效应 需要 合理 匹配 ，"
        "在 1 M KOH 中以 10 mA cm-2 测试 Ru ALNs 的 X-ray absorption 与 DFT calculation。"
    )
    out = render_wechat.inline(text)
    assert "催化剂的多样性与配体效应" in out
    assert "需要合理匹配，" in out
    assert "1 M KOH" in out
    assert "10 mA cm<sup>-2</sup>" in out
    assert "Ru ALNs" in out
    assert "X-ray absorption" in out
    assert "DFT calculation" in out


def test_latex_escape_residuals_cleaned_without_breaking_code_or_math():
    text = (
        r"电荷密度为 4.75\ pm μC-1，杂质浓度低于 1\ ppm，"
        r"公式 $\frac{1}{2} mv^2$，代码 `C:\Users\test\ file.py`。"
    )
    out = render_wechat.inline(text)
    assert "4.75 pm" in out
    assert "1 ppm" in out
    assert r"\ pm" not in out
    assert r"\ ppm" not in out
    assert r"C:\Users\test\ file.py" in out
    assert "frac" not in out  # rendered as math HTML


def test_render_idempotency():
    sample = "![图 1 ｜ 图 1 | 0.5 M KOH 中 Fe3+ 与 H2O2 的反应，多样性 与配体效应。](https://example.com/f1.png)"
    once = render_wechat.render(sample)
    twice = render_wechat.render(sample)
    assert once == twice
    assert render_wechat._clean_inline_typography(once) == once
    assert render_wechat.format_scientific_symbols(once) == once
