import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))

import render_wechat
import translation_validator


def test_renderer_version_is_v4():
    assert render_wechat.RENDERER_VERSION == "render_wechat-v4"


def test_doi_not_superscripted_and_chemistry_preserved():
    text = (
        "文献信息：DOI: 10.1038/s41467-026-79156-7 ，"
        "链接 [原文](https://doi.org/10.1038/s41467-026-79156-7) ，"
        "采用 Zn2+ 电解液，电流密度 10 mA cm-2，第 2026 年发表。"
    )
    out = render_wechat.inline(text)
    assert "s<sup>41467</sup>" not in out
    assert "10.1038/s41467-026-79156-7" in out
    assert 'href="https://doi.org/10.1038/s41467-026-79156-7"' in out
    assert "Zn<sup>2+</sup>" in out
    assert "cm<sup>-2</sup>" in out


def test_figure_caption_inline_single_paragraph():
    for prefix in ["图1", "图 1", "Figure 1", "Fig. 1"]:
        md = f"![{prefix} | 0.5 M 电解液性能。a 极化曲线；b 塔菲尔斜率；c 循环稳定性。](https://example.com/f1.png)"
        html_out = render_wechat.render(md)
        assert f'<strong style="color:#1e293b;">{prefix}</strong> 0.5 M 电解液性能。a 极化曲线；b 塔菲尔斜率；c 循环稳定性。' in html_out
        assert "<br" not in html_out


def test_validator_strips_zh_page_marker_without_hash_and_catches_real_numeric_error():
    diag_dir = pathlib.Path(
        r"E:\Agent\WeChat\data\literature_cache\10_1038_s41467-026-79156-7\translation\diagnostics\body_0006_062ad4f642"
    )
    if not diag_dir.exists():
        return
    src = (diag_dir / "source_chunk.txt").read_text(encoding="utf-8")
    zh = (diag_dir / "attempt_05_initial_longcat-2.5-free.zh.md").read_text(encoding="utf-8")
    res = translation_validator.validate_translation_chunk(src, zh)
    assert "9" not in res.extra_numbers

    # Real numeric omission must still fail
    bad_zh = zh.replace("3.0 V", "V")
    bad_res = translation_validator.validate_translation_chunk(src, bad_zh)
    assert not bad_res.is_valid
