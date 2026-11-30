from __future__ import annotations

import inspect
from pathlib import Path

import scripts.worker_orchestrator as wo


def test_figure_caption_uses_the_shared_translator_prompt_without_a_private_format_contract(tmp_path: Path):
    prompt = wo._build_initial_translation_prompt(
        asset_name="figure_captions",
        chunk_id="figure_captions_0001_test",
        output_path=tmp_path / "caption.zh.md",
        artifact_instruction="Write only the translation to the supplied output.",
        source_chunk=(
            "FIGURE_ID: 1\nALLOWED_SUBPANELS: a\nORIGINAL_CAPTION:\n"
            "Figure 1 (a) A source caption."
        ),
    )
    assert "FIGURE-CAPTION CONTRACT" not in prompt
    assert "FIGURE-CAPTION REPAIR CONTRACT" not in prompt
    assert "Preserve all citation markers and Figure/Table/Scheme/Equation identifiers." in prompt
    assert wo.TRANSLATION_PROMPT_VERSION == "academic-zh-chunk-v2"


def test_pdf_vision_recovered_caption_text_is_still_in_translation_reviewer_shards(tmp_path: Path):
    source_caption = (
        "FIGURE_ID: 1\nALLOWED_SUBPANELS: a\nORIGINAL_CAPTION:\n"
        "Figure 1 (a) source caption."
    )
    # This string stands for the actual output returned by the shared PR14
    # PDF-vision recovery path; the shard builder must not filter it by recovery mode.
    vision_recovered_caption = (
        "FIGURE_ID: 1\nALLOWED_SUBPANELS: a\nORIGINAL_CAPTION:\n"
        "图 1（a）经 PDF 页面视觉恢复得到的真实译文。"
    )
    shards = wo._build_translation_review_shards(
        tmp_path,
        "Body source sentence.",
        "正文译文。",
        source_caption,
        vision_recovered_caption,
    )
    translated_text = "\n".join(
        path.read_text(encoding="utf-8")
        for path in shards["zh_captions"]
    )
    assert "经 PDF 页面视觉恢复得到的真实译文" in translated_text
    assert shards["src_captions"]
    assert shards["zh_captions"]

    prompt = wo._build_translation_review_prompt(
        source_path=tmp_path / "full_text_extracted.md",
        full_translation_path=tmp_path / "full_translation.md",
        captions_source_path=tmp_path / "figure_captions_source.md",
        captions_translation_path=tmp_path / "figure_captions_zh.md",
        review_path=tmp_path / "translation_review.md",
        shards=shards,
    )
    assert "review the actual translated caption content" in prompt
    assert "FIGURE_ID or ALLOWED_SUBPANELS wrapper lines were not reproduced" in prompt


def test_translation_worker_routes_caption_asset_to_translation_reviewer_after_translation():
    source = inspect.getsource(wo.run_full_translation_worker)
    translated_asset_call = source.index('asset_name="figure_captions"')
    reviewer_shard_build = source.index("_build_translation_review_shards(")
    reviewer_prompt = source.index("_build_translation_review_prompt(")
    reviewer_dispatch = source.index("core.CLIENT.start_worker(", reviewer_prompt)
    assert translated_asset_call < reviewer_shard_build < reviewer_prompt < reviewer_dispatch
    assert "validate_figure_caption_translation" not in source
    assert "FIGURE_CAPTION_CONTRACT_VERSION" not in source
    assert "vision_translation_unvalidated" not in source
    assert "range(max_review_repair_rounds + 2)" in source
    assert "review_reaudit_required" in source
    assert "prior FAIL report is not approval" in source
    assert 'manifest["review_status"] = "PASS"' not in source[source.index("if not _r3_res[\"unlocated_issues\"]"):source.index("if not round_had_verdict_fail")]


def test_editor_reviewer_reassembles_approved_captions_before_each_review_attempt_only():
    source = inspect.getsource(wo.orchestrate_editor_review)
    helper_start = source.index("def _assemble_slot1_caption_contract()")
    helper_end = source.index("def _slot_sha256", helper_start)
    helper = source[helper_start:helper_end]
    assert "build_approved_figure_caption_map" in helper
    assert "assemble_slot1_figure_captions" in helper
    assert "_translate_text_asset" not in helper
    assert "run_full_translation_worker" not in helper
    assert 'slot_manifest["figure_caption_assembly"]' in helper

    first_assembly = source.index("_assemble_slot1_caption_contract()", helper_end)
    first_review_signature = source.index("_compute_review_inputs_and_sig()", first_assembly)
    assert first_assembly < first_review_signature

    reviewer_loop = source.index("while True:")
    retry_assembly = source.index("_assemble_slot1_caption_contract()", reviewer_loop)
    reviewer_dispatch = source.index("run_free_reviewer_worker(", reviewer_loop)
    assert retry_assembly < reviewer_dispatch
