import pathlib
import re

from scripts.render_wechat import format_math_latex, render


def test_cases_environment_with_nested_frac_and_greek():
    tex = r"s(r)=\begin{cases}1, & r \le d_0 \\ \frac{1}{2}[\cos(\frac{r-d_0}{r_0}\pi)+1], & d_0 < r \le d_0 + r_0\end{cases}"
    html_out = format_math_latex(tex)
    assert "&#123;" in html_out
    assert "display:inline-table" in html_out
    assert "display:table-row" in html_out
    assert "display:table-cell" in html_out
    assert "π" in html_out
    assert r"\begincases" not in html_out
    assert r"\endcases" not in html_out


def test_cases_three_rows_and_long_fraction_alignment():
    tex = r"\begin{cases}a, & x < 0 \\ \frac{\alpha + \beta_1}{2\gamma_0}, & 0 \le x \le x_{\max} \\ x^2, & x > x_{\max}\end{cases}"
    html_out = format_math_latex(tex)
    assert html_out.count("display:table-row") == 3
    assert html_out.count("display:table-cell") == 6
    assert "4.05em" in html_out
    assert "α" in html_out and "β" in html_out and "γ" in html_out
    assert "<sub" in html_out and "<sup" in html_out


def test_math_modifiers_dot_bar_hat_vec_tilde():
    assert "T&#775;" in format_math_latex(r"\dot{T}")
    assert "x&#771;" in format_math_latex(r"\tilde{x}")
    assert "overline" in format_math_latex(r"\bar{x}")
    assert "overline" in format_math_latex(r"\hat{x}")
    assert "overline" in format_math_latex(r"\vec{x}")


def test_existing_latex_features_preserved():
    html_out = format_math_latex(r"\frac{\alpha^2}{\sqrt{\beta_1}} + \mathrm{eV}")
    assert "α" in html_out
    assert "β" in html_out
    assert "<sup" in html_out
    assert "<sub" in html_out
    assert "√" in html_out
    assert "eV" in html_out


def test_unknown_command_does_not_glue_to_variable():
    html_out = format_math_latex(r"\unknowncmd{T}")
    assert r"\unknowncmd T" in html_out
    assert r"\unknowncmdT" not in html_out


def test_real_articles_slot1_to_slot4_render_cleanly():
    run_dir = pathlib.Path("data/daily_runs/2026-11-14/research_subscription/20261114T183236-005acaa6")
    for idx in range(1, 5):
        md = (run_dir / f"slot{idx}.md").read_text(encoding="utf-8")
        html_out = render(md)
        assert not re.findall(r"\$[^<\n]{1,40}\$", html_out), f"slot{idx} has unparsed $...$"
        assert not re.findall(r"\\[a-zA-Z]+", html_out), f"slot{idx} has unparsed LaTeX commands"
    slot1_html = render((run_dir / "slot1.md").read_text(encoding="utf-8"))
    assert "&#123;" in slot1_html
    slot3_html = render((run_dir / "slot3.md").read_text(encoding="utf-8"))
    assert "T&#775;" in slot3_html
