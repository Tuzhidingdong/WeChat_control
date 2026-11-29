import re
from html.parser import HTMLParser

from scripts.render_wechat import render


class _TagBalanceParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.stack: list[str] = []
        self.void_tags = {"br", "hr", "img", "input", "meta", "link"}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag not in self.void_tags:
            self.stack.append(tag)

    def handle_endtag(self, tag: str) -> None:
        assert self.stack and self.stack[-1] == tag, f"Unbalanced closing </{tag}>; stack={self.stack}"
        self.stack.pop()


def _assert_valid_html(html_out: str) -> None:
    parser = _TagBalanceParser()
    parser.feed(html_out)
    parser.close()
    assert not parser.stack, f"Unclosed HTML tags: {parser.stack}"


def test_chemical_radical_bullet_and_cdot_variants_in_final_html():
    md = (
        r"羟基自由基可写作 $HO\bullet$、$OH\bullet$、$HO^{\bullet}$、"
        r"$\mathrm{HO}^{\bullet}$、$\mathrm{OH}^{\bullet}$ 以及 $HO\cdot$；"
        r"超氧自由基可写作 $O_2^{\bullet -}$。"
    )
    html_out = render(md)
    _assert_valid_html(html_out)

    assert r"\bullet" not in html_out
    assert r"\cdot" not in html_out
    assert r"\mathrm" not in html_out
    assert "$" not in html_out

    # Inline radical dots must stay inline (not forced into <sup>)
    assert ">HO·</span>" in html_out
    assert ">OH·</span>" in html_out
    assert html_out.count(">HO·</span>") == 2  # HO\bullet and HO\cdot

    # Superscript radical dots must stay in <sup> at their original position
    assert 'HO<sup style="font-size:.72em;line-height:0;">·</sup>' in html_out
    assert '<span style="font-style:normal;">HO</span><sup style="font-size:.72em;line-height:0;">·</sup>' in html_out
    assert '<span style="font-style:normal;">OH</span><sup style="font-size:.72em;line-height:0;">·</sup>' in html_out
    assert 'O<sub style="font-size:.72em;line-height:0;">2</sub><sup style="font-size:.72em;line-height:0;">· -</sup>' in html_out


def test_ordinary_math_bullet_and_cdot_keep_math_semantics():
    md = r"数学二元运算 $a \bullet b$、$A \bullet B$ 与点乘 $a \cdot b$，以及上标 $x^{\bullet}$。"
    html_out = render(md)
    _assert_valid_html(html_out)

    assert r"\bullet" not in html_out
    assert r"\cdot" not in html_out
    assert "a • b" in html_out
    assert "A • B" in html_out
    assert "a · b" in html_out
    assert 'x<sup style="font-size:.72em;line-height:0;">•</sup>' in html_out


def test_parentheses_subscripts_and_adjacent_formulas():
    md = (
        r"反应 $(SO_4)^{\bullet -} + H_2O \rightarrow HO^{\bullet} + HSO_4^-$ 中，"
        r"加合物 DMPO-$O_2^{\bullet -}$ 信号增强。"
    )
    html_out = render(md)
    _assert_valid_html(html_out)

    assert r"\bullet" not in html_out
    assert r"\rightarrow" not in html_out
    assert "(SO<sub" in html_out
    assert "</sup>" in html_out
    assert "· -" in html_out
    assert "→" in html_out
    assert "DMPO-<span" in html_out


def test_existing_latex_commands_and_newly_supported_symbols():
    md = (
        r"平行与整除：$\mathbf{v}_1 \parallel \mathbf{v}_2$，$a \mid b$，$\operatorname*{argmin}_x f(x)$。"
        "\n\n"
        r"能垒 $\Delta G^\ddagger = 3.36\ \text{eV}$，冷却速率 $v_c = \frac{T_{amb} - T_g}{\Delta t} \gtrsim 10^5\ \mathrm{K \cdot s^{-1}}$。"
        "\n\n"
        "$$\n"
        r"\text{LiCl} + \text{AlCl}_4^- \rightarrow [\text{LiCl}_2\!-\!\text{AlCl}_3] \tag{1}"
        "\n$$"
    )
    html_out = render(md)
    _assert_valid_html(html_out)

    assert not re.findall(r"\\[A-Za-z]+", html_out), f"Unexpected residual command in {html_out}"
    assert "∥" in html_out
    assert "∣" in html_out
    assert "argmin" in html_out
    assert "‡" in html_out
    assert "≳" in html_out
    assert "(1)" in html_out


def test_unsupported_command_is_preserved_not_silently_stripped():
    md = r"保留未知命令：$\unknownradicalcmd{X}$。"
    html_out = render(md)
    _assert_valid_html(html_out)
    assert r"\unknownradicalcmd X" in html_out


def test_equilibrium_harpoon_arrows_render_unicode():
    md = "$$M-OH \\rightleftharpoons M=O + H^+$$\n\n可逆平衡 $A \\leftharpoons B$。"
    html_out = render(md)
    _assert_valid_html(html_out)
    assert r"\rightleftharpoons" not in html_out
    assert r"\leftharpoons" not in html_out
    assert "⇌" in html_out
