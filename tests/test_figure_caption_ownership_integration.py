from __future__ import annotations

import inspect
import json
import tempfile
import unittest
from unittest.mock import patch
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
        assert "NO in-text bibliographic citation numbers or citation markers" in prompt
        assert "Preserve Figure/Table/Scheme/Equation identifiers" in prompt
        assert "[PMo12O40]3−" in prompt
        assert "Never ask the Translator or Writer to restore it" in prompt
        assert wo.TRANSLATION_PROMPT_VERSION == "academic-zh-chunk-v2-no-inline-citations"



    def test_translation_repair_and_reviewer_prompts_use_one_no_citation_policy(self):
        class _Validation:
            def format_repair_instructions(self):
                return "- Replace only the identified inaccurate term."

        repair_prompt = wo._build_repair_translation_prompt(
            asset_name="body",
            chunk_id="body_0001_fixture",
            output_path=self.tmp_path / "body.zh.md",
            artifact_instruction="Return the patch.",
            source_chunk="The cluster [PMo12O40]3− was measured at 25 °C. [57]",
            candidate_draft="簇 [PMo12O40]3− 在 25 °C 下测量。[57]",
            validation=_Validation(),
            repair_round=1,
        )
        sentence_prompt = wo._build_sentence_repair_prompt(
            issue_id="iss_001",
            original_en="The complex [Co4(PW9O34)2]10− was tested at 25 °C. [12, 13]",
            current_zh="在 25 °C 下测试了络合物 [Co4(PW9O34)2]10−。[12, 13]",
            reason="The sentence has a terminology error.",
            guidance="Correct terminology only.",
            surrounding_context="样品编号 S-57 的结果见图 2。",
        )
        review_prompt = wo._build_translation_review_prompt(
            source_path=self.tmp_path / "full_text_extracted.md",
            full_translation_path=self.tmp_path / "full_translation.md",
            captions_source_path=self.tmp_path / "figure_captions_source.md",
            captions_translation_path=self.tmp_path / "figure_captions_zh.md",
            review_path=self.tmp_path / "translation_review.md",
            shards={
                "src_body": [],
                "zh_body": [],
                "src_captions": [],
                "zh_captions": [],
            },
        )
        reoutput_prompt = wo._build_reviewer_format_reoutput_prompt(
            raw_report="TRANSLATION_STATUS: FAIL",
            parse_errors=["Missing field"],
            review_path=self.tmp_path / "translation_review.md",
        )
        for prompt in (repair_prompt, sentence_prompt, review_prompt, reoutput_prompt):
            self.assertIn("NO in-text bibliographic citation numbers or citation markers", prompt)
            self.assertIn("[57]", prompt)
            self.assertIn("[12, 13]", prompt)
            self.assertIn("[57–60]", prompt)
            self.assertIn("[PMo12O40]3−", prompt)
            self.assertIn("[Co4(PW9O34)2]10−", prompt)
            self.assertIn("DOI", prompt)
            self.assertIn("Figure/Table/Scheme/Equation identifiers", prompt)
        self.assertIn("MUST NOT be reported as an omission", review_prompt)
        self.assertIn("Do NOT request that such a marker be restored", reoutput_prompt)

        writer_source = inspect.getsource(wo.run_free_writer_worker)
        article_reviewer_source = inspect.getsource(wo.run_free_reviewer_worker)
        self.assertIn("{BIBLIOGRAPHIC_CITATION_POLICY}", writer_source)
        self.assertIn("{BIBLIOGRAPHIC_CITATION_POLICY}", article_reviewer_source)

    def test_existing_translation_reviewer_owns_subpanel_semantic_findings(self):
        prompt = wo._build_translation_review_prompt(
            source_path=self.tmp_path / "full_text_extracted.md",
            full_translation_path=self.tmp_path / "full_translation.md",
            captions_source_path=self.tmp_path / "figure_captions_source.md",
            captions_translation_path=self.tmp_path / "figure_captions_zh.md",
            review_path=self.tmp_path / "translation_review.md",
            shards={
                "src_body": [],
                "zh_body": [],
                "src_captions": [self.tmp_path / "src_captions_01.md"],
                "zh_captions": [self.tmp_path / "zh_captions_01.md"],
            },
        )
        self.assertIn("ALLOWED_SUBPANELS inventory", prompt)
        self.assertIn("ordinary Reviewer FAIL/repair path", prompt)
        self.assertIn("do not create a separate validation pass", prompt)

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

    def test_review_figure_findings_target_exact_plain_caption_chunks_for_that_figure(self):
        caption_inputs = [
            (1, "Figure 1 first source paragraph.\n\nFigure 1 second source paragraph."),
            (2, "Figure 2 independent source caption."),
        ]
        records = [
            {"chunk_id": "figure_captions_0001_a"},
            {"chunk_id": "figure_captions_0002_b"},
            {"chunk_id": "figure_captions_0003_c"},
        ]
        mapped = wo._extract_translation_review_issues(
            "FAIL\nThe translation for FIGURE_ID 1 omits an important experimental condition.",
            "",
            [],
            "FIGURE_ID: 1\nALLOWED_SUBPANELS: a\nORIGINAL_CAPTION:\nFigure 1 source text.\n"
            "FIGURE_ID: 2\nALLOWED_SUBPANELS:\nORIGINAL_CAPTION:\nFigure 2 source text.",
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
            "FIGURE_ID: 1\nALLOWED_SUBPANELS: a\nORIGINAL_CAPTION:\n"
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
        assert "FIGURE_ID: 1\n修复后的译文。" in after
        assert before_map[0]["translation_output_sha256"] != after_map[0]["translation_output_sha256"]


    def test_real_figure_splitter_keeps_paragraph_chunks_with_their_figure_ids(self):
        inputs = [
            (1, "Figure 1 first paragraph.\n\nSecond paragraph for Figure 1."),
            (2, "Figure 2 independent caption."),
        ]
        chunks, owners = wo._split_figure_caption_inputs(inputs)
        assert chunks == [
            "Figure 1 first paragraph.",
            "Second paragraph for Figure 1.",
            "Figure 2 independent caption.",
        ]
        assert owners == [1, 1, 2]

    def test_translation_reviewer_pass_cache_requires_the_exact_current_job_report_and_shards(self):
        report_text = "TRANSLATION_STATUS: PASS\nAll source and translated shards reviewed.\n"
        report_bytes = report_text.encode("utf-8")
        review_path = self.tmp_path / "translation_review.md"
        review_path.write_bytes(report_bytes)
        report_sha = _sha256_bytes(report_bytes)
        report_text_sha = _sha256_bytes(report_text.encode("utf-8"))
        shard_hashes = {
            "src_body_01.md": "source-body-sha",
            "zh_body_01.md": "translated-body-sha",
            "src_captions_01.md": "source-caption-sha",
            "zh_captions_01.md": "translated-caption-sha",
        }
        job = {
            "state": "completed",
            "job_id": "review-42",
            "model_id": "reviewer-model",
            "input_signature": "review-input-42",
            "review_round": 2,
            "translation_dir": str(self.tmp_path.resolve()),
            "output_sha256": report_sha,
            "report_sha256": report_text_sha,
            "shard_sha256": shard_hashes,
        }
        manifest = {
            "complete": True,
            "status": "complete",
            "review_status": "PASS",
            "review_job_id": "review-42",
            "review_model": "reviewer-model",
            "review_input_signature": "review-input-42",
            "review_round": 2,
            "review_report_sha256": report_sha,
            "review_text_sha256": report_text_sha,
            "review_shard_sha256": shard_hashes,
            "review_path": str(review_path),
        }

        assert wo._translation_review_pass_is_hash_bound(
            manifest=manifest,
            review_job=job,
            review_text=report_text,
            review_bytes=report_bytes,
            observed_shard_sha256=shard_hashes,
            review_path=review_path,
        )

        failed_report = "TRANSLATION_STATUS: FAIL\nUnresolved finding.\n"
        assert not wo._translation_review_pass_is_hash_bound(
            manifest=manifest,
            review_job=job,
            review_text=failed_report,
            review_bytes=failed_report.encode("utf-8"),
            observed_shard_sha256=shard_hashes,
            review_path=review_path,
        )

        stale_shards = dict(shard_hashes)
        stale_shards["zh_captions_01.md"] = "changed-after-review"
        assert not wo._translation_review_pass_is_hash_bound(
            manifest=manifest,
            review_job=job,
            review_text=report_text,
            review_bytes=report_bytes,
            observed_shard_sha256=stale_shards,
            review_path=review_path,
        )

        stale_job = dict(job, job_id="older-review-job")
        assert not wo._translation_review_pass_is_hash_bound(
            manifest=manifest,
            review_job=stale_job,
            review_text=report_text,
            review_bytes=report_bytes,
            observed_shard_sha256=shard_hashes,
            review_path=review_path,
        )


    def test_effective_translation_worker_sends_freeform_caption_chunks_to_translator_before_reviewer(self):
        paper_dir = self.tmp_path / "paper"
        paper_dir.mkdir()
        source_path = paper_dir / "full_text_extracted.md"
        source_path.write_text("Body source sentence.", encoding="utf-8")
        paper_bundle_path = paper_dir / "full_paper_bundle.json"
        caption = (
            "Figure 1 first source paragraph.\n\n"
            "Second source paragraph for the same figure."
        )
        paper_bundle_path.write_text(
            json.dumps({
                "doi": "",
                "figures": [{
                    "fig_id": 1,
                    "subpanels_detected": ["a"],
                    "full_caption": caption,
                }],
            }),
            encoding="utf-8",
        )

        events = []
        report = "TRANSLATION_STATUS: PASS\nAll source and translated shards reviewed.\n"

        class FakeReviewerClient:
            def start_worker(self, **kwargs):
                events.append(("reviewer_start", kwargs))
                result_path = Path(kwargs["result_path"])
                result_path.parent.mkdir(parents=True, exist_ok=True)
                result_path.write_text(report, encoding="utf-8")
                return {"job_id": "review-job-e2e", "session_id": "review-session-e2e"}

            def wait_result(self, **kwargs):
                events.append(("reviewer_wait", kwargs["job_id"]))
                return {"state": "completed", "session_id": "review-session-e2e"}

            def job_result(self, **kwargs):
                return {"state": "completed", "final_text": report, "usage": {}}

        def fake_translate(**kwargs):
            asset_name = kwargs["asset_name"]
            source_text = kwargs["source_text"]
            events.append(("translator", asset_name, source_text, kwargs.get("one_chunk_per_paragraph")))
            if asset_name == "body":
                return "Body translated sentence.\n", []

            assert asset_name == "figure_captions"
            assert source_text == caption
            assert "FIGURE_ID:" not in source_text
            assert "ALLOWED_SUBPANELS:" not in source_text
            assert "ORIGINAL_CAPTION:" not in source_text
            assert kwargs.get("one_chunk_per_paragraph") is True

            chunks, owners = wo._split_figure_caption_inputs([(1, caption)])
            assert owners == [1, 1]
            records = []
            for index, chunk in enumerate(chunks, 1):
                output_path = kwargs["output_dir"] / f"caption-{index}.zh.md"
                output_path.write_text(f"译文段落 {index}。", encoding="utf-8")
                records.append({
                    "state": "complete",
                    "chunk_id": f"figure_captions_{index:04d}_e2e",
                    "input_sha256": _sha256_bytes(chunk.encode("utf-8")),
                    "output_path": str(output_path),
                    "output_sha256": _sha256_bytes(output_path.read_bytes()),
                })
            return "not-used-by-controller\n", records

        fake_client = FakeReviewerClient()
        patches = [
            patch.object(wo, "HAS_OPENCODE", True),
            patch.object(wo, "_filter_draft_target_body", side_effect=lambda text: text),
            patch.object(
                wo,
                "_adjudicate_and_filter_pdf_tail_pollution",
                side_effect=lambda **kwargs: (kwargs["source_text"], {}),
            ),
            patch.object(wo, "_resolve_canonical_doi", return_value=None),
            patch.object(wo, "_resolve_figure_caption", side_effect=lambda figure, _text: figure["full_caption"]),
            patch.object(wo, "_translate_text_asset", side_effect=fake_translate),
            patch.object(wo, "_collect_translation_anomalies_evidence", return_value=""),
            patch.object(wo, "_require_context_brief", return_value=""),
            patch.object(wo, "_order_available_candidates", side_effect=lambda candidates: candidates),
            # These integration tests use a fake CLI; route freshness is covered
            # separately by the Issue 51 model-authorization regression tests.
            patch.object(wo, "_refresh_candidate_for_dispatch", side_effect=lambda _root, _role, candidate: candidate),
            patch.object(wo, "_is_model_temporarily_unavailable", return_value=(False, 0, "")),
            patch.object(wo, "_throttle_worker_dispatch"),
            patch.object(wo, "_reconcile_worker_usage"),
            patch.object(wo, "_record_model_attempt"),
            patch.object(
                wo,
                "_validate_reviewer_report",
                return_value={"status": "VALID_PASS", "verdict": "PASS", "issues": [], "errors": []},
            ),
            patch.object(wo.core, "CLIENT", fake_client),
        ]

        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6], patches[7], patches[8], patches[9], patches[10], patches[11], patches[12], patches[13], patches[14], patches[15]:
            result = wo.run_full_translation_worker(
                project_root=str(self.tmp_path),
                paper_bundle_path=paper_bundle_path,
                translator_candidates=[{"model_id": "translator-fixture"}],
                reviewer_candidates=[{"model_id": "reviewer-fixture"}],
                catalog_source="unit-test",
                allow_over_limit=False,
                timeout_seconds=10,
                context_translation_enabled=False,
            )

        assert result["success"] is True
        translation_events = [event for event in events if event[0] == "translator"]
        reviewer_events = [event for event in events if event[0] == "reviewer_start"]
        assert [event[1] for event in translation_events] == ["body", "figure_captions"]
        assert translation_events[1][2] == caption
        assert translation_events[1][3] is True
        assert len(reviewer_events) == 1
        assert events.index(reviewer_events[0]) > max(
            index for index, event in enumerate(events) if event[0] == "translator"
        )

        translation_dir = self.tmp_path / "translation"
        manifest = json.loads((translation_dir / "translation_manifest.json").read_text(encoding="utf-8"))
        review_job = json.loads((translation_dir / "translation_review_job.json").read_text(encoding="utf-8"))
        assert manifest["review_status"] == "PASS"
        assert manifest["review_job_id"] == "review-job-e2e"
        assert review_job["state"] == "completed"
        assert set(review_job["shard_sha256"]) >= {"src_captions_01.md", "zh_captions_01.md"}
        assert (translation_dir / "review_shards" / "zh_captions_01.md").is_file()


    def test_three_reviewer_failures_and_repairs_finalize_without_a_fourth_reviewer_and_resume_by_hash(self):
        paper_dir = self.tmp_path / "three-round-paper"
        paper_dir.mkdir()
        source_path = paper_dir / "full_text_extracted.md"
        source_path.write_text("Body source sentence.", encoding="utf-8")
        paper_bundle_path = paper_dir / "full_paper_bundle.json"
        caption = "Figure 1 source caption."
        paper_bundle_path.write_text(
            json.dumps({
                "doi": "",
                "figures": [{
                    "fig_id": 1,
                    "subpanels_detected": ["a"],
                    "full_caption": caption,
                }],
            }),
            encoding="utf-8",
        )

        events = []
        reviewer_report = (
            "TRANSLATION_STATUS: FAIL\n"
            "### Issue 1\n"
            "- **ACTION:** REPLACE\n"
            "- **Location:** zh_body_01.md:1\n"
            "- **Original English sentence:** \"Body source sentence.\"\n"
            "- **Current Chinese sentence:** \"正文初译句。\"\n"
            "- **Concrete error and reason:** A scientific term needs correction.\n"
            "- **Guidance:** Use the source-supported term.\n"
        )

        class FakeReviewerClient:
            def __init__(self):
                self.review_round = 0

            def start_worker(self, **kwargs):
                self.review_round += 1
                job_id = f"review-job-round-{self.review_round}"
                events.append(("reviewer_start", job_id))
                Path(kwargs["result_path"]).write_text(reviewer_report, encoding="utf-8")
                return {"job_id": job_id, "session_id": f"session-{self.review_round}"}

            def wait_result(self, **kwargs):
                events.append(("reviewer_wait", kwargs["job_id"]))
                return {"state": "completed", "session_id": "review-session"}

            def job_result(self, **kwargs):
                return {"state": "completed", "final_text": reviewer_report, "usage": {}}

        fake_client = FakeReviewerClient()

        def fake_translate(**kwargs):
            asset_name = kwargs["asset_name"]
            source_text = kwargs["source_text"]
            events.append(("translator", asset_name))
            if asset_name == "body":
                chunks = wo._split_translation_chunks(source_text)
                prefix = "body"
            else:
                assert asset_name == "figure_captions"
                assert source_text == caption
                assert kwargs.get("one_chunk_per_paragraph") is True
                chunks, owners = wo._split_figure_caption_inputs([(1, caption)])
                assert owners == [1]
                prefix = "caption"
            records = []
            translated_parts = []
            for index, chunk in enumerate(chunks, 1):
                translated_text = "正文初译句。" if asset_name == "body" else "图 1 初始图注。"
                output_path = kwargs["output_dir"] / f"{prefix}-{index:04d}.zh.md"
                output_path.parent.mkdir(parents=True, exist_ok=True)
                output_path.write_text(translated_text + "\n", encoding="utf-8")
                records.append({
                    "state": "complete",
                    "chunk_id": f"{asset_name}_{index:04d}_three_round_fixture",
                    "input_sha256": _sha256_bytes(chunk.encode("utf-8")),
                    "output_path": str(output_path),
                    "output_sha256": _sha256_bytes(output_path.read_bytes()),
                })
                translated_parts.append(translated_text)
            return "\n\n".join(translated_parts).strip() + "\n", records

        issue = {
            "issue_id": "iss_001",
            "action": "REPLACE",
            "location": "zh_body_01.md:1",
            "original_en": "Body source sentence.",
            "current_zh": "正文初译句。",
            "reason": "A scientific term needs correction.",
            "guidance": "Use the source-supported term.",
        }
        repair_calls = []

        def fake_sentence_repair(**kwargs):
            repair_number = len(repair_calls) + 1
            repair_calls.append(repair_number)
            record = kwargs["body_records"][0]
            output_path = Path(record["output_path"])
            output_path.write_text(f"正文第 {repair_number} 轮修复句。\n", encoding="utf-8")
            record["output_sha256"] = _sha256_bytes(output_path.read_bytes())
            return {
                "repaired_count": 1,
                "deleted_count": 0,
                "unlocated_issues": [],
                "failed_issues": [],
                "modified_chunks": [record["chunk_id"]],
                "modified_body_chunks": [record["chunk_id"]],
                "modified_caption_chunks": [],
            }

        fail_validation = {
            "status": "VALID_FAIL",
            "verdict": "FAIL",
            "issues": [issue],
            "errors": [],
        }
        patches = [
            patch.object(wo, "HAS_OPENCODE", True),
            patch.object(wo, "_filter_draft_target_body", side_effect=lambda text: text),
            patch.object(
                wo, "_adjudicate_and_filter_pdf_tail_pollution",
                side_effect=lambda **kwargs: (kwargs["source_text"], {}),
            ),
            patch.object(wo, "_resolve_canonical_doi", return_value=None),
            patch.object(wo, "_resolve_figure_caption", side_effect=lambda figure, _text: figure["full_caption"]),
            patch.object(wo, "_translate_text_asset", side_effect=fake_translate),
            patch.object(wo, "_collect_translation_anomalies_evidence", return_value=""),
            patch.object(wo, "_require_context_brief", return_value=""),
            patch.object(wo, "_order_available_candidates", side_effect=lambda candidates: candidates),
            # These integration tests use a fake CLI; route freshness is covered
            # separately by the Issue 51 model-authorization regression tests.
            patch.object(wo, "_refresh_candidate_for_dispatch", side_effect=lambda _root, _role, candidate: candidate),
            patch.object(wo, "_is_model_temporarily_unavailable", return_value=(False, 0, "")),
            patch.object(wo, "_throttle_worker_dispatch"),
            patch.object(wo, "_reconcile_worker_usage"),
            patch.object(wo, "_record_model_attempt"),
            patch.object(wo, "_validate_reviewer_report", return_value=fail_validation),
            patch.object(wo, "_validate_reviewer_issue_evidence", return_value={"invalid_issues": []}),
            patch.object(wo, "_parse_reviewer_sentence_issues", return_value=[issue]),
            patch.object(wo, "_apply_sentence_level_review_repairs", side_effect=fake_sentence_repair),
            patch.object(wo, "_extract_translation_review_issues", return_value={"body_targets": {}, "caption_targets": {}}),
            patch.object(wo.core, "CLIENT", fake_client),
        ]

        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6], patches[7], patches[8], patches[9], patches[10], patches[11], patches[12], patches[13], patches[14], patches[15], patches[16], patches[17], patches[18], patches[19]:
            result = wo.run_full_translation_worker(
                project_root=str(self.tmp_path),
                paper_bundle_path=paper_bundle_path,
                translator_candidates=[{"model_id": "translator-fixture"}],
                reviewer_candidates=[{"model_id": "reviewer-fixture"}],
                catalog_source="unit-test",
                allow_over_limit=False,
                timeout_seconds=10,
                context_translation_enabled=False,
            )

            self.assertTrue(result["success"], result)
            self.assertTrue(result["finalized_after_repairs"])
            self.assertEqual(result["finalization_status"], "FINALIZED_AFTER_3_REPAIR_ROUNDS")
            self.assertEqual(len([event for event in events if event[0] == "reviewer_start"]), 3)
            self.assertEqual(len(repair_calls), 3)
            self.assertEqual(len([event for event in events if event[0] == "translator"]), 2)

            translation_dir = paper_dir.parent / "translation"
            manifest = json.loads((translation_dir / "translation_manifest.json").read_text(encoding="utf-8"))
            review_job = json.loads((translation_dir / "translation_review_job.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["review_status"], "FAIL")
            self.assertEqual(manifest["status"], "finalized_after_repairs")
            self.assertEqual(manifest["repair_rounds_completed"], 3)
            self.assertFalse(manifest["post_repair_reviewer_run"])
            self.assertTrue(manifest["draft_delivery_eligible"])
            self.assertEqual(review_job["review_round"], 2)
            self.assertEqual(review_job["state"], "completed")
            self.assertEqual(
                manifest["finalization_proof"]["review"]["verdict"],
                "FAIL",
            )
            self.assertTrue((translation_dir / "review_history" / "round_3" / "zh_body_01.md").is_file())

            before_resume = list(events)
            resumed = wo.run_full_translation_worker(
                project_root=str(self.tmp_path),
                paper_bundle_path=paper_bundle_path,
                translator_candidates=[{"model_id": "translator-fixture"}],
                reviewer_candidates=[{"model_id": "reviewer-fixture"}],
                catalog_source="unit-test",
                allow_over_limit=False,
                timeout_seconds=10,
                context_translation_enabled=False,
            )
            self.assertTrue(resumed["success"], resumed)
            self.assertTrue(resumed["reused_cache"])
            self.assertEqual(events, before_resume)

            full_translation = translation_dir / "full_translation.md"
            full_translation.write_text("tampered after finalization", encoding="utf-8")
            invalid_resume = wo.run_full_translation_worker(
                project_root=str(self.tmp_path),
                paper_bundle_path=paper_bundle_path,
                translator_candidates=[{"model_id": "translator-fixture"}],
                reviewer_candidates=[{"model_id": "reviewer-fixture"}],
                catalog_source="unit-test",
                allow_over_limit=False,
                timeout_seconds=10,
                context_translation_enabled=False,
            )
            self.assertFalse(invalid_resume["success"])
            self.assertEqual(invalid_resume["status"], "FINALIZATION_PROOF_INVALID")
            self.assertEqual(events, before_resume)
