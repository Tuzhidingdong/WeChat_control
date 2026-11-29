import pathlib
import re

from scripts.render_wechat import format_math_latex, render


def test_real_guoke_paragraph_renders_clean_units_without_backslashes():
    md = (
        "相比之下，C–SFM与SFM在850℃、1.5 V下分别仅为$1.74$和"
        r"$1.46\ \mathrm{A\ cm^{-2}}$，"
        "5CC–SFM的性能达到C–SFM的2.38倍；而因预先形成CuO团聚导致分散受限的10CC–SFM降至"
        r"$2.77\ \mathrm{A\ cm^{-2}}$。"
    )
    html_out = render(md)
    assert "\\" not in html_out
    assert "mathrm" not in html_out
    assert "$" not in html_out
    assert "1.74" in html_out
    assert '1.46 <span style="font-style:normal;">A cm<sup style="font-size:.72em;line-height:0;">-2</sup></span>' in html_out
    assert '2.77 <span style="font-style:normal;">A cm<sup style="font-size:.72em;line-height:0;">-2</sup></span>' in html_out


def test_latex_spacing_units_greek_and_sub_sup():
    cases = [
        (r"1.46\,\mathrm{A\,cm^{-2}}", "1.46 ", "A cm", "-2", "<sup"),
        (r"601.2\ \mathrm{Wh\ kg^{-1}}", "601.2 ", "Wh kg", "-1", "<sup"),
        (r"\alpha\;\mathrm{Sr_2Fe_{1.5}Mo_{0.5}O_{6-\delta}}", "<i>α</i> ", "Sr", "<sub", "δ"),
        (r"E_a \approx 0.45\:\mathrm{eV} \pm 0.02\ \mathrm{eV}", "≈", '0.45 <span style="font-style:normal;">eV</span>', "±", '0.02 <span style="font-style:normal;">eV</span>'),
    ]
    for tex, *expected_frags in cases:
        out = format_math_latex(tex)
        assert "\\" not in out, f"Unexpected backslash in {out!r}"
        for frag in expected_frags:
            assert frag in out, f"Missing {frag!r} in {out!r}"


def test_legitimate_urls_paths_and_linebreaks_preserved():
    md = (
        "参考链接：[DOI](https://doi.org/10.1002/adma.75705)\n\n"
        "本地路径示例：`E:\\Agent\\WeChat\\scripts\\render_wechat.py`\n\n"
        "第一行内容\n第二行内容，含公式 $k_{\\mathrm{obs}} = 1.25\\ \\mathrm{min^{-1}}$。"
    )
    html_out = render(md)
    assert 'href="https://doi.org/10.1002/adma.75705"' in html_out
    assert r"E:\Agent\WeChat\scripts\render_wechat.py" in html_out
    assert "1.25 " in html_out
    assert "min<sup" in html_out
    assert r"1.25\ " not in html_out
    assert r"\mathrm" not in html_out


def test_20261120_real_slots_render_zero_backslashes_in_html():
    base = pathlib.Path("data/daily_runs/2026-11-20")
    slot_files = sorted(base.rglob("slot*.md"))
    assert len(slot_files) >= 8
    for p in slot_files:
        html_out = render(p.read_text(encoding="utf-8"))
        assert "\\" not in html_out, f"{p} rendered HTML still contains literal backslash"
        assert not re.findall(r"\$[^<\n]{1,40}\$", html_out), f"{p} has unparsed $...$"
