from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from scripts.pipeline_resume import PipelineRunStore, ResumeError, _process_is_alive, resolve_run_dir


class PipelineResumeTests(unittest.TestCase):
    def test_process_liveness_helper_handles_current_and_nonexistent_pid(self):
        self.assertTrue(_process_is_alive(os.getpid()))
        self.assertFalse(_process_is_alive(2**30))

    def test_new_run_has_unique_identity_and_account_scope(self):
        with tempfile.TemporaryDirectory() as temp:
            store = PipelineRunStore.create(Path(temp) / "daily_runs", "account-a")
            self.assertTrue(store.run_id)
            self.assertEqual(store.manifest()["account_key"], "account-a")
            self.assertTrue(store.state_path.is_file())

    def test_completed_stage_is_reused_only_with_matching_hashes(self):
        with tempfile.TemporaryDirectory() as temp:
            store = PipelineRunStore.create(Path(temp) / "runs", "account-a")
            output = store.run_dir / "artifact.txt"
            output.write_text("stable", encoding="utf-8")
            signature = store.signature({"pdf_sha256": "abc", "extractor": "v1"})
            store.start_stage("PDF_EXTRACTION", signature)
            store.complete_stage("PDF_EXTRACTION", signature, [output])
            self.assertTrue(store.can_reuse_stage("PDF_EXTRACTION", signature))
            self.assertFalse(store.can_reuse_stage("PDF_EXTRACTION", "changed-input"))
            output.write_text("tampered", encoding="utf-8")
            self.assertFalse(store.can_reuse_stage("PDF_EXTRACTION", signature))

    def test_interrupted_stage_is_not_marked_reusable(self):
        with tempfile.TemporaryDirectory() as temp:
            first = PipelineRunStore.create(Path(temp) / "runs", "account-a")
            signature = first.signature({"stage": "worker"})
            first.start_stage("WRITER_REVIEW", signature)
            resumed = PipelineRunStore.resume(first.run_dir, "account-a")
            with resumed.run_lease():
                resumed.mark_interrupted()
            self.assertEqual(resumed.stage_state("WRITER_REVIEW")["status"], "INTERRUPTED")
            self.assertFalse(resumed.can_reuse_stage("WRITER_REVIEW", signature))

    def test_resume_requires_correct_account_and_explicit_unique_selector(self):
        with tempfile.TemporaryDirectory() as temp:
            first = PipelineRunStore.create(Path(temp) / "runs", "account-a")
            with self.assertRaises(ResumeError):
                resolve_run_dir(Path(temp) / "runs", "account-b", first.run_id)
            self.assertEqual(resolve_run_dir(Path(temp) / "runs", "account-a", first.run_id), first.run_dir)

    def test_run_lease_blocks_concurrent_resume_and_releases_on_exit(self):
        with tempfile.TemporaryDirectory() as temp:
            store = PipelineRunStore.create(Path(temp) / "runs", "account-a")
            with store.run_lease():
                with self.assertRaises(ResumeError):
                    with store.run_lease():
                        pass
            with store.run_lease():
                self.assertTrue((store.run_dir / ".run-lease.json").is_file())

    def test_interruption_marks_running_article_stage(self):
        with tempfile.TemporaryDirectory() as temp:
            store = PipelineRunStore.create(Path(temp) / "runs", "account-a")
            stage_sig = store.signature({"stage": "WRITER_REVIEW"})
            article_sig = store.signature({"slot": 2, "prompt": "v1"})
            store.start_stage("WRITER_REVIEW", stage_sig)
            store.checkpoint_article_stage(2, "WRITER", "RUNNING", article_sig)
            # Simulate the narrow boundary where the run-level stage checkpoint
            # was written but the article-level worker checkpoint was not finalized.
            state = json.loads(store.state_path.read_text(encoding="utf-8"))
            state["current_stage"] = None
            state["stages"]["WRITER_REVIEW"]["status"] = "COMPLETED"
            store.state_path.write_text(json.dumps(state), encoding="utf-8")
            resumed = PipelineRunStore.resume(store.run_dir, "account-a")
            # The caller acquires the run lease before changing a live stage to interrupted.
            with resumed.run_lease():
                resumed.mark_interrupted()
            state = json.loads(resumed.state_path.read_text(encoding="utf-8"))
            self.assertEqual(state["articles"]["2"]["stages"]["WRITER"]["status"], "INTERRUPTED")

    def test_article_checkpoints_are_slot_scoped(self):
        with tempfile.TemporaryDirectory() as temp:
            store = PipelineRunStore.create(Path(temp) / "runs", "account-a")
            output = store.run_dir / "slot1.md"
            output.write_text("slot one", encoding="utf-8")
            sig = store.signature({"prompt": "v1"})
            store.checkpoint_article_stage(1, "WRITER", "COMPLETED", sig, [output])
            self.assertTrue(store.article_stage_reusable(1, "WRITER", sig))
            self.assertFalse(store.article_stage_reusable(2, "WRITER", sig))


class CheckpointStageReuseTests(unittest.TestCase):
    def test_asset_stage_reuses_hash_verified_manifest_without_reupload(self):
        from unittest.mock import patch
        from scripts.pipeline_resume import file_sha256
        from scripts.run_daily_draft import run_daily_pipeline

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            run_dir = root / "data" / "daily_runs" / "2026-11-14" / "guoke_lowcarbon" / "20261114T120000-1111aaaa"
            paper_dir = root / "data" / "literature_cache" / "10_1038_test-1"
            pdf_dir = paper_dir / "pdf_extracted"
            trans_dir = paper_dir / "translation"
            pdf_dir.mkdir(parents=True)
            trans_dir.mkdir(parents=True)

            pdf_path = paper_dir / "paper.pdf"
            pdf_path.write_bytes(b"%PDF-1.4\n%fake\n")
            bundle_path = pdf_dir / "full_paper_bundle.json"
            fig_path = pdf_dir / "fig_1.png"
            fig_path.write_bytes(b"PNG_FIG1")
            bundle_path.write_text(json.dumps({
                "meta": {"title": "Test Paper", "journal": "Nature Communications", "year": 2026},
                "abstract": "Test abstract",
                "figures": [{"fig_id": 1, "local_path": str(fig_path), "subpanels_detected": ["a"], "full_caption": "Fig 1"}],
                "deconstruction_statistics": {"total_words_extracted": 5000},
            }), encoding="utf-8")
            extracted_md = pdf_dir / "full_text_extracted.md"
            extracted_md.write_text("# Results\n\nTest 123.\n", encoding="utf-8")

            store = PipelineRunStore(
                run_dir,
                "guoke_lowcarbon",
                create=True,
                metadata={"run_date": "2026-11-14", "date_compact": "20261114", "use_workers": True},
            )
            doi = "10.1038/test-1"
            paper_meta = {"title": "Test Paper", "journal": "Nature Communications", "year": 2026, "doi": doi}
            bundle_plan = [
                {"slot": 1, "topic_name": "T1", "collection_pillar_id": "literature_manuscript"},
                {"slot": 2, "topic_name": "T2", "collection_pillar_id": "scientific_ml"},
                {"slot": 3, "topic_name": "T3", "collection_pillar_id": "computational_chemistry"},
                {"slot": 4, "topic_name": "T4", "collection_pillar_id": "scientific_agents"},
            ]
            pdf_sha = file_sha256(pdf_path)
            source_sig = store.signature({"contract": "source-acquisition-v2", "account": "guoke_lowcarbon", "fresh_harvest": False})
            (run_dir / "bundle_plan.json").write_text(json.dumps(bundle_plan), encoding="utf-8")
            (run_dir / "source_context.json").write_text(json.dumps({
                "doi": doi, "paper_dir": str(paper_dir), "pdf_path": str(pdf_path),
                "pdf_sha256": pdf_sha, "paper_meta": paper_meta, "bundle_plan": bundle_plan,
            }), encoding="utf-8")
            store.start_stage("SOURCE_ACQUISITION", source_sig)
            store.complete_stage("SOURCE_ACQUISITION", source_sig, [run_dir / "bundle_plan.json", run_dir / "source_context.json"])

            ext_sig = store.signature({
                "contract": "pdf-extraction-v2",
                "pdf_sha256": pdf_sha,
                "extractor": "LiteraturePdfExtractor",
                "dpi": 250,
            })
            ext_manifest = pdf_dir / "extraction_manifest.json"
            ext_manifest.write_text(json.dumps({"input_signature": ext_sig}), encoding="utf-8")
            store.start_stage("PDF_EXTRACTION", ext_sig)
            store.complete_stage("PDF_EXTRACTION", ext_sig, [bundle_path, extracted_md, fig_path, ext_manifest])

            covers_dir = run_dir / "staged_covers"
            covers_dir.mkdir(parents=True)
            cover_files = {
                "slot1": covers_dir / "cover_head_guoke_10_1038_test-1_20261114_v2.png",
                "slot2": covers_dir / "cover_sub_guoke_s2_scientific_ml_10_1038_test-1_20261114.png",
                "slot3": covers_dir / "cover_sub_guoke_s3_computational_chemistry_10_1038_test-1_20261114.png",
                "slot4": covers_dir / "cover_sub_guoke_s4_scientific_agents_10_1038_test-1_20261114.png",
            }
            for p in cover_files.values():
                p.write_bytes(b"COVER_PNG")
            assets_manifest_path = run_dir / "uploaded_assets_manifest.json"
            assets_manifest_path.write_text(json.dumps({
                "covers": {
                    k: {"file_id": f"fid-{k}", "cdn_url": f"https://mmbiz/{k}", "cover_name": v.name}
                    for k, v in cover_files.items()
                },
                "figures_cdn": {"1": "https://mmbiz/fig1"},
                "all_assets": {"cover1": {}},
            }), encoding="utf-8")
            asset_sig = store.signature({
                "contract": "asset-stage-v4-hash-verified-reuse",
                "account": "guoke_lowcarbon",
                "run_date": "2026-11-14",
                "doi": doi,
                "paper_meta": paper_meta,
                "use_api_draft": False,
                "bundle_sha256": file_sha256(bundle_path),
                "cover_names": {k: v.name for k, v in cover_files.items()},
            })
            store.start_stage("ASSET_GENERATION_UPLOAD", asset_sig)
            store.complete_stage("ASSET_GENERATION_UPLOAD", asset_sig, [assets_manifest_path, *cover_files.values()])

            with patch("scripts.run_daily_draft.stage_and_upload_account_assets", side_effect=AssertionError("Should NOT re-upload!")) as mock_upload, \
                 patch("scripts.run_daily_draft.orchestrate_daily_bundle", side_effect=RuntimeError("STOP_AFTER_ASSETS")):
                with self.assertRaisesRegex(RuntimeError, "STOP_AFTER_ASSETS"):
                    run_daily_pipeline(
                        account_name="guoke_lowcarbon",
                        use_workers=True,
                        resume_run=str(run_dir),
                        skip_collections=True,
                        allow_draft_update=False,
                    )
            mock_upload.assert_not_called()

    def test_account_checkpoints_and_draft_delivery_stay_isolated(self):
        with tempfile.TemporaryDirectory() as temp:
            runs_root = Path(temp) / "runs"
            guoke = PipelineRunStore.create(runs_root, "guoke_lowcarbon")
            chenghue = PipelineRunStore.create(runs_root, "research_subscription")

            g_sig = guoke.signature({"account": "guoke", "step": "delivery"})
            c_sig = chenghue.signature({"account": "chenghue", "step": "delivery"})
            g_out = guoke.run_dir / "delivery.json"
            g_out.write_text('{"appmsgid":"1001"}', encoding="utf-8")
            guoke.start_stage("DRAFT_DELIVERY", g_sig)
            guoke.complete_stage("DRAFT_DELIVERY", g_sig, [g_out], {"appmsgid": "1001"})

            chenghue.start_stage("WRITER_AND_REVIEW", c_sig)
            chenghue.fail_stage("WRITER_AND_REVIEW", "Simulated translation error")

            self.assertTrue(guoke.can_reuse_stage("DRAFT_DELIVERY", g_sig))
            self.assertFalse(chenghue.can_reuse_stage("DRAFT_DELIVERY", c_sig))
            self.assertEqual(json.loads(guoke.state_path.read_text(encoding="utf-8"))["status"], "RUNNING")
            self.assertEqual(json.loads(chenghue.state_path.read_text(encoding="utf-8"))["status"], "FAILED")


if __name__ == "__main__":
    unittest.main()
