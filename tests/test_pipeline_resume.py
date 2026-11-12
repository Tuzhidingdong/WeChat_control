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


if __name__ == "__main__":
    unittest.main()
