from __future__ import annotations

import inspect
import tempfile
import unittest
from pathlib import Path

import scripts.worker_orchestrator as wo
from scripts.worker_orchestrator import _build_identity_bound_figure_caption_asset, _sha256_bytes


class TestFigureCaptionOwnershipIntegration(unittest.TestCase):
    def setUp(self):
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        self.tmp_path = Path(temporary_directory.name)

    def test_figure_caption_uses_the_shared_translator_prompt_without_a_private_format_contract(self):
        prompt = wo._build_initial_translation_prompt(
            asset_name="figure_captions",
            chunk_id="figure_captions_0001_test",
            output_path=self.tmp_path / "caption.zh.md",
            artifact_instruction="Write only the translation to the supplied output.",
            source_chunk=(
                "Figure 1 (a) A source caption."
            ),
        )
        assert "FIGURE-CAPTION CONTRACT" not in prompt
        assert "FIGURE-CAPTION REPAIR CONTRACT" not in prompt
        assert "Preserve all citation markers and Figure/Table/Scheme/Equation identifiers." in prompt
        assert wo.TRANSLATION_PROMPT_VERSION == "academic-zh-chunk-v1"


    def test_pdf_vision_recovered_caption_text_is_still_in_translation_reviewer_shards(self):
        source_caption = (
            "FIGURE_ID: 1\n"
            "Figure 1 (a) source caption."
        )
        # This string stands for the actual output returned by the shared PR14
        # PDF-vision recovery path; the shard builder must not filter it by recovery mode.
        vision_recovered_caption = (
            "FIGURE_ID: 1\n"
            "图 1（a）经 PDF 页面视觉恢复得到的真实译文。"
        )
        shards = wo._build_translation_review_shards(
            self.tmp_path,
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
            source_path=self.tmp_path / "full_text_extracted.md",
            full_translation_path=self.tmp_path / "full_translation.md",
            captions_source_path=self.tmp_path / "figure_captions_source.md",
            captions_translation_path=self.tmp_path / "figure_captions_zh.md",
            review_path=self.tmp_path / "translation_review.md",
            shards=shards,
        )
        assert "review the actual translated caption content" in prompt
        assert "FIGURE_ID or ALLOWED_SUBPANELS wrapper lines were not reproduced" in prompt


    def test_controller_binds_freeform_translator_chunks_to_figure_ids_by_provenance(self):
        source = (
            "FIGURE_ID: 1\nALLOWED_SUBPANELS: a\nORIGINAL_CAPTION:\n"
            "Figure 1 source caption for panel (a).\n\n"
            "FIGURE_ID: 2\nALLOWED_SUBPANELS:\nORIGINAL_CAPTION:\n"
            "Figure 2 source caption without panels."
        )
        translated_outputs = [
            ("caption-one.zh.md", "极短的第一条译文。"),
            ("caption-two.zh.md", "第二条译文。"),
        ]
        inputs = [
            (1, "Figure 1 source caption for panel (a)."),
            (2, "Figure 2 source caption without panels."),
        ]
        records = []
        for index, ((figure_id, caption), (filename, translated)) in enumerate(zip(inputs, translated_outputs), 1):
            output_path = self.tmp_path / filename
            output_path.write_text(translated, encoding="utf-8")
            records.append({
                "state": "complete",
                "chunk_id": f"figure_captions_{index:04d}_fixture",
                "input_sha256": _sha256_bytes(caption.encode("utf-8")),
                "output_path": str(output_path),
                "output_sha256": _sha256_bytes(output_path.read_bytes()),
            })

        asset, identity_map = _build_identity_bound_figure_caption_asset(source, inputs, records)
        assert asset == "FIGURE_ID: 1\n极短的第一条译文。\n\nFIGURE_ID: 2\n第二条译文。\n"
        assert [entry["figure_id"] for entry in identity_map] == [1, 2]
        assert "ALLOWED_SUBPANELS" not in asset
        assert "ORIGINAL_CAPTION" not in asset


    def test_multi_paragraph_figure_caption_uses_the_same_chunk_boundaries_as_translation(self):
        source = (
            "FIGURE_ID: 1\nALLOWED_SUBPANELS: a\nORIGINAL_CAPTION:\n"
            "Figure 1 first source paragraph.\n\n"
            "Second source paragraph for the same figure."
        )
        caption = "Figure 1 first source paragraph.\n\nSecond source paragraph for the same figure."
        translated_outputs = [
            ("caption-one-part-a.zh.md", "第一段译文。"),
            ("caption-one-part-b.zh.md", "第二段译文。"),
        ]
        records = []
        for index, ((filename, translated), source_chunk) in enumerate(
            zip(translated_outputs, ["Figure 1 first source paragraph.", "Second source paragraph for the same figure."]),
            1,
        ):
            output_path = self.tmp_path / filename
            output_path.write_text(translated, encoding="utf-8")
            records.append({
                "state": "complete",
                "chunk_id": f"figure_captions_{index:04d}_fixture",
                "input_sha256": _sha256_bytes(source_chunk.encode("utf-8")),
                "output_path": str(output_path),
                "output_sha256": _sha256_bytes(output_path.read_bytes()),
            })

        asset, identity_map = _build_identity_bound_figure_caption_asset(
            source, [(1, caption)], records
        )
        assert asset == "FIGURE_ID: 1\n第一段译文。\n第二段译文。\n"
        assert len(identity_map[0]["translation_chunk_ids"]) == 2

    def test_figure_caption_translation_is_split_per_figure_and_identity_wrappers_are_controller_owned(self):
        translator = inspect.getsource(wo._translate_text_asset)
        worker = inspect.getsource(wo.run_full_translation_worker)
        assert "one_chunk_per_paragraph" in translator
        assert "source_text=caption_translation_source" in worker
        assert "one_chunk_per_paragraph=True" in worker
        assert "_build_identity_bound_figure_caption_asset(" in worker


    def test_translation_worker_routes_caption_asset_to_translation_reviewer_after_translation(self):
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



    def test_review_figure_findings_target_exact_plain_caption_chunks_for_that_figure(self):
        caption_inputs = [
            (1, "Figure 1 first source paragraph.\\n\\nFigure 1 second source paragraph."),
            (2, "Figure 2 independent source caption."),
        ]
        records = [
            {"chunk_id": "figure_captions_0001_a"},
            {"chunk_id": "figure_captions_0002_b"},
            {"chunk_id": "figure_captions_0003_c"},
        ]
        mapped = wo._extract_translation_review_issues(
            "FAIL\\nThe translation for FIGURE_ID 1 omits an important experimental condition.",
            "",
            [],
            "FIGURE_ID: 1\\nALLOWED_SUBPANELS: a\\nORIGINAL_CAPTION:\\nFigure 1 source text.\\n"
            "FIGURE_ID: 2\\nALLOWED_SUBPANELS:\\nORIGINAL_CAPTION:\\nFigure 2 source text.",
            records,
            figure_caption_inputs=caption_inputs,
        )
        assert set(mapped["caption_targets"]) == {
            "figure_captions_0001_a",
            "figure_captions_0002_b",
        }
        assert "figure_captions_0003_c" not in mapped["caption_targets"]

    def test_rebuilt_caption_identity_receipts_follow_repaired_chunk_outputs(self):
        source = (
            "FIGURE_ID: 1\\nALLOWED_SUBPANELS: a\\nORIGINAL_CAPTION:\\n"
            "Figure 1 source caption."
        )
        caption_inputs = [(1, "Figure 1 source caption.")]
        output_path = self.tmp_path / "repaired-caption.zh.md"
        output_path.write_text("修复前译文。", encoding="utf-8")
        record = {
            "state": "complete",
            "chunk_id": "figure_captions_0001_repair",
            "input_sha256": _sha256_bytes(caption_inputs[0][1].encode("utf-8")),
            "output_path": str(output_path),
            "output_sha256": _sha256_bytes(output_path.read_bytes()),
        }
        _before, before_map = _build_identity_bound_figure_caption_asset(source, caption_inputs, [record])
        output_path.write_text("修复后的译文。", encoding="utf-8")
        record["output_sha256"] = _sha256_bytes(output_path.read_bytes())
        after, after_map = _build_identity_bound_figure_caption_asset(source, caption_inputs, [record])
        assert "FIGURE_ID: 1\\n修复后的译文。" in after
        assert before_map[0]["translation_output_sha256"] != after_map[0]["translation_output_sha256"]

    def test_editor_reviewer_reassembles_approved_captions_before_each_review_attempt_only(self):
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
