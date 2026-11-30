import pytest

from scripts.figure_caption_contract import (
    assemble_slot1_figure_captions,
    _material_identifier_counts,
    validate_figure_caption_chunk_translation,
    validate_figure_caption_translation,
)


FIGURES = [
    {"fig_id": 1, "label": "Fig. 1", "subpanels_detected": ["a", "b"], "full_caption": "Fig. 1 (a) Transmission electron microscopy image of catalyst. (b) Elemental mapping."},
    {"fig_id": 2, "label": "Fig. 2", "subpanels_detected": ["a", "b"], "full_caption": "Fig. 2 (a) Long electrochemical polarization curves and activity measurements. (b) Stability tests under continuous operation."},
]
SOURCE = """FIGURE_ID: 1
ALLOWED_SUBPANELS: a, b
ORIGINAL_CAPTION:
Fig. 1 (a) Transmission electron microscopy image of catalyst. (b) Elemental mapping.

FIGURE_ID: 2
ALLOWED_SUBPANELS: a, b
ORIGINAL_CAPTION:
Fig. 2 (a) Long electrochemical polarization curves and activity measurements. (b) Stability tests under continuous operation.
"""
TRANSLATED = """FIGURE_ID: 1
ALLOWED_SUBPANELS: a, b
ORIGINAL_CAPTION:
图 1 催化剂的微观形貌表征。（a）透射电子显微镜图像展示了催化剂的整体形貌与颗粒分布；（b）元素映射结果显示各组成元素在材料中的空间分布。

FIGURE_ID: 2
ALLOWED_SUBPANELS: a, b
ORIGINAL_CAPTION:
图 2 电化学性能与稳定性测试。（a）长时间电化学极化曲线和活性测量结果展示了催化剂在不同测试条件下的反应表现；（b）连续运行稳定性测试进一步比较了材料在持续工作过程中的性能变化。
"""


def test_validates_complete_per_figure_chinese_caption_and_panel_inventory():
    captions = validate_figure_caption_translation(SOURCE, TRANSLATED, FIGURES)
    assert set(captions) == {1, 2}
    assert captions[2] == (
        "电化学性能与稳定性测试。（a）长时间电化学极化曲线和活性测量结果展示了催化剂在不同测试条件下的反应表现；"
        "（b）连续运行稳定性测试进一步比较了材料在持续工作过程中的性能变化。"
    )


def test_rejects_missing_figure_translation():
    incomplete = TRANSLATED.split("\n\nFIGURE_ID: 2", 1)[0]
    with pytest.raises(ValueError, match="Translated FIGURE_ID order/inventory"):
        validate_figure_caption_translation(SOURCE, incomplete, FIGURES)


def test_rejects_shortened_caption_even_when_figure_id_is_present():
    abbreviated = TRANSLATED.replace(
        "图 2 电化学性能与稳定性测试。（a）长时间电化学极化曲线和活性测量结果展示了催化剂在不同测试条件下的反应表现；（b）连续运行稳定性测试进一步比较了材料在持续工作过程中的性能变化。",
        "图 2 性能测试。"
    )
    with pytest.raises(ValueError, match="abbreviated/incomplete"):
        validate_figure_caption_translation(SOURCE, abbreviated, FIGURES)


def test_rejects_missing_subpanel_even_when_caption_is_long():
    broken = TRANSLATED.replace("；（b）连续运行稳定性测试进一步比较了材料在持续工作过程中的性能变化。", "；连续运行稳定性测试进一步比较了材料在持续工作过程中的性能变化。")
    with pytest.raises(ValueError, match="omits source subpanels"):
        validate_figure_caption_translation(SOURCE, broken, FIGURES)


def test_deterministically_replaces_markers_with_exact_caption_and_cdn_rows():
    markdown = """# Article
## 2. 图 1 实验结果
<!-- FIGURE_CAPTION_SLOT: 1 -->

## 3. 图 2 稳定性
<!-- FIGURE_CAPTION_SLOT: 2 -->
"""
    output = assemble_slot1_figure_captions(
        markdown,
        {"figures": FIGURES},
        SOURCE,
        TRANSLATED,
        {1: "https://mmbiz.qpic.cn/fig1.png", 2: "https://mmbiz.qpic.cn/fig2.png"},
    )
    assert "<!-- FIGURE_CAPTION_SLOT" not in output
    assert output.count("![图 1 ｜") == 1
    assert output.count("![图 2 ｜") == 1
    assert output.index("![图 1 ｜") < output.index("![图 2 ｜")
    assert "https://mmbiz.qpic.cn/fig1.png" in output
    assert "https://mmbiz.qpic.cn/fig2.png" in output
    assert "连续运行稳定性测试进一步比较了材料在持续工作过程中的性能变化" in output


def test_removes_duplicate_old_image_rows_and_keeps_one_canonical_row():
    markdown = """# Article
## 2. 图 1 实验结果
![图 1 ｜ 旧的短图注](https://old.example/1.png)
![图 1 ｜ 另一条旧图注](https://old.example/1b.png)

## 3. 图 2 稳定性
![图 2 ｜ 旧的短图注](https://old.example/2.png)
"""
    output = assemble_slot1_figure_captions(
        markdown,
        {"figures": FIGURES},
        SOURCE,
        TRANSLATED,
        {1: "https://mmbiz.qpic.cn/fig1.png", 2: "https://mmbiz.qpic.cn/fig2.png"},
    )
    assert output.count("![图 1 ｜") == 1
    assert output.count("![图 2 ｜") == 1
    assert "old.example" not in output


def test_inserts_missing_image_after_matching_figure_heading_not_at_document_end():
    markdown = """# Article
## 2. 图 1 实验结果
相关结果见图 1。

## 3. 图 2 稳定性
相关结果见图 2。

## 4. 结论
总结。
"""
    output = assemble_slot1_figure_captions(
        markdown,
        {"figures": FIGURES},
        SOURCE,
        TRANSLATED,
        {1: "https://mmbiz.qpic.cn/fig1.png", 2: "https://mmbiz.qpic.cn/fig2.png"},
    )
    assert output.index("![图 1 ｜") < output.index("## 3.")
    assert output.index("![图 2 ｜") < output.index("## 4.")


def test_rejects_missing_real_cdn_url():
    markdown = """# Article
## 2. 图 1 实验结果
<!-- FIGURE_CAPTION_SLOT: 1 -->
## 3. 图 2 稳定性
<!-- FIGURE_CAPTION_SLOT: 2 -->
"""
    with pytest.raises(ValueError, match="valid, uploaded WeChat CDN URL"):
        assemble_slot1_figure_captions(markdown, {"figures": FIGURES}, SOURCE, TRANSLATED, {1: "https://mmbiz.qpic.cn/fig1.png"})

def test_allows_paper_without_main_text_figures():
    assert validate_figure_caption_translation("", "", []) == {}

def test_empty_subpanel_inventory_does_not_consume_the_next_figure_block():
    source = """FIGURE_ID: 1
ALLOWED_SUBPANELS: a
ORIGINAL_CAPTION:
Figure 1 (a) A sufficiently detailed source caption describing the catalyst morphology and distribution.

FIGURE_ID: 2
ALLOWED_SUBPANELS:
ORIGINAL_CAPTION:
Figure 2 A sufficiently detailed structural characterization caption without lettered subpanels.

FIGURE_ID: 3
ALLOWED_SUBPANELS: a, b
ORIGINAL_CAPTION:
Figure 3 (a) A sufficiently detailed electrochemical activity caption. (b) A second detailed stability description.
"""
    translated = """FIGURE_ID: 1
ALLOWED_SUBPANELS: a
ORIGINAL_CAPTION:
图 1 催化剂形貌与分布的详细表征结果。（a）显微图像展示了材料整体形貌、颗粒尺寸及其均匀分布特征。

FIGURE_ID: 2
ALLOWED_SUBPANELS:
ORIGINAL_CAPTION:
图 2 结构表征结果展示了材料的整体晶体结构、表面形貌和关键结构特征，为后续性能分析提供了依据。

FIGURE_ID: 3
ALLOWED_SUBPANELS: a, b
ORIGINAL_CAPTION:
图 3 电化学活性与稳定性表征。（a）活性测试结果比较了不同样品的反应表现和电流响应。（b）稳定性测试展示了连续运行期间的性能变化。
"""
    figures = [
        {"fig_id": 1, "label": "Fig. 1", "subpanels_detected": ["a"], "full_caption": "Figure 1 caption."},
        {"fig_id": 2, "label": "Fig. 2", "subpanels_detected": [], "full_caption": "Figure 2 caption."},
        {"fig_id": 3, "label": "Fig. 3", "subpanels_detected": ["a", "b"], "full_caption": "Figure 3 caption."},
    ]
    captions = validate_figure_caption_translation(source, translated, figures)
    assert list(captions) == [1, 2, 3]


def test_caption_chunk_validator_treats_haf_decimal_suffixes_as_sample_ids():
    source = """FIGURE_ID: 1
ALLOWED_SUBPANELS: a, b
ORIGINAL_CAPTION:
Figure 1 Structural characterization of HAF-0.4 and IHAF-0.4. (a) Microscopy images show nanosheet morphology and particle distribution. (b) Elemental maps show the spatial distribution of each element.
"""
    translated = """FIGURE_ID: 1
ALLOWED_SUBPANELS: a, b
ORIGINAL_CAPTION:
图 1 HAF-0.4 与 IHAF-0.4 的结构表征结果。（a）显微图像展示了纳米片形貌、颗粒尺寸及材料的整体分布特征。（b）元素映射结果展示了各组成元素在样品中的空间分布情况。
"""
    result = validate_figure_caption_chunk_translation(source, translated)
    assert result.is_valid, result.summary

    changed_id = translated.replace("HAF-0.4", "HAF-0.5", 1)
    rejected = validate_figure_caption_chunk_translation(source, changed_id)
    assert not rejected.is_valid
    assert rejected.reason_code == "IDENTIFIER_MISMATCH"


def test_legacy_writer_image_rows_are_repaired_by_existing_grounding_entrypoint():
    markdown = """# Article
## 2. 图 1 实验结果
![图 1 ｜ 旧短图注](https://old.example/1.png)

## 3. 图 2 稳定性
![图 2 ｜ 旧短图注](https://old.example/2.png)
"""
    output = assemble_slot1_figure_captions(
        markdown,
        {"figures": FIGURES},
        SOURCE,
        TRANSLATED,
        {1: "https://mmbiz.qpic.cn/fig1.png", 2: "https://mmbiz.qpic.cn/fig2.png"},
    )
    assert output.count("![图 1 ｜") == 1
    assert output.count("![图 2 ｜") == 1
    assert "old.example" not in output

def test_rejects_legacy_free_form_caption_rows_in_worker_asset_validation():
    legacy_output = """图 1 | 催化剂中孪晶结构的构建策略。（a）热冲击策略示意图。（b）我们的构建策略示意图。
"""
    result = validate_figure_caption_chunk_translation(SOURCE, legacy_output)
    assert not result.is_valid
    assert result.reason_code == "FIGURE_CAPTION_CONTRACT"

def test_material_identifier_check_does_not_capture_unit_negative_exponents():
    from collections import Counter

    assert _material_identifier_counts(
        "HAF-0.4 and IHAF-0.4 measured at 500 mA cm-2 for 200 h"
    ) == Counter({"HAF-0.4": 1, "IHAF-0.4": 1})

