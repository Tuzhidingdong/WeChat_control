from __future__ import annotations

from scripts.render_wechat import render


def test_byline_spacing_three_fields_on_same_line():
    md = "撰文：林晨审核：张斌编辑：沈青。"
    html = render(md)
    assert "撰文：林晨\u3000审核：张斌\u3000编辑：沈青。" in html
    # All three fields remain in a single <section> without line breaks
    assert "<br" not in html.split("撰文：林晨")[1].split("沈青。")[0]


def test_byline_spacing_missing_middle_field_no_extra_separator():
    md = "撰文：林晨编辑：沈青。"
    html = render(md)
    assert "撰文：林晨\u3000编辑：沈青。" in html
    assert "\u3000\u3000" not in html


def test_normal_body_text_with_byline_keywords_untouched():
    md = "本研究由团队成员共同撰文并经内部审核与编辑校对完成。"
    html = render(md)
    assert "共同撰文并经内部审核与编辑校对完成。" in html
    assert "\u3000" not in html
