from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.run_autonomous import (
    ACTIVE_STATES,
    _find_incomplete_runs,
    _new_run_id,
    _safe_payload,
    _atomic_json,
)


class AutonomousControllerTests(unittest.TestCase):
    def test_run_id_is_unique_and_pipeline_compatible(self):
        import re
        value = _new_run_id()
        self.assertEqual(len(value), 24)
        self.assertEqual(value[8], "T")
        self.assertEqual(value[15], "-")
        self.assertTrue(value[:8].isdigit() and value[9:15].isdigit())
        int(value[16:], 16)

    def test_incomplete_run_discovery_is_explicit_and_status_scoped(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            running = root / "2026-11-12" / "run-a"
            complete = root / "2026-11-11" / "run-b"
            running.mkdir(parents=True)
            complete.mkdir(parents=True)
            _atomic_json(running / "controller_manifest.json", {"status": "RUNNING"})
            _atomic_json(complete / "controller_manifest.json", {"status": "COMPLETED"})
            self.assertEqual(_find_incomplete_runs(root), [running.resolve()])
            self.assertIn("RUNNING", ACTIVE_STATES)

    def test_pending_ledger_finds_translator_receipt_outside_pipeline_folder(self):
        from scripts.run_autonomous import _collect_worker_receipts

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            pipeline = root / "data" / "daily_runs" / "run-a"
            pipeline.mkdir(parents=True)
            paper_translation = root / "data" / "papers" / "paper-1" / "translation"
            paper_translation.mkdir(parents=True)
            receipt_path = paper_translation / "chunk.worker_result.json"
            receipt_path.write_text(json.dumps({
                "job_id": "job-translator-1",
                "artifact_state": "ARTIFACT_READY_UNCONFIRMED",
                "output_path": str(paper_translation / "chunk.md"),
            }), encoding="utf-8")
            ledger = root / "data" / "runtime" / "opencode" / "pending_worker_jobs.jsonl"
            ledger.parent.mkdir(parents=True)
            ledger.write_text(json.dumps({
                "event": "ARTIFACT_READY_UNCONFIRMED",
                "job_id": "job-translator-1",
                "receipt_path": str(receipt_path),
            }) + "\n", encoding="utf-8")

            found = _collect_worker_receipts(
                [pipeline], pending_ledger_path=ledger, project_root=root
            )
            self.assertIn("job-translator-1", found)
            self.assertEqual(found["job-translator-1"][0], receipt_path.resolve())

    def test_pipeline_context_finds_translator_receipts_without_global_ledger(self):
        from scripts.run_autonomous import _collect_worker_receipts

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            pipeline = root / "data" / "daily_runs" / "run-a"
            paper = root / "data" / "papers" / "paper-2"
            translation = paper / "translation" / "sections"
            pipeline.mkdir(parents=True)
            translation.mkdir(parents=True)
            (pipeline / "source_context.json").write_text(
                json.dumps({"paper_dir": str(paper)}), encoding="utf-8"
            )
            receipt = translation / "chunk.worker_result.json"
            receipt.write_text(json.dumps({
                "job_id": "translator-from-context",
                "artifact_state": "ARTIFACT_READY_UNCONFIRMED",
            }), encoding="utf-8")
            found = _collect_worker_receipts(
                [pipeline], pending_ledger_path=root / "missing.jsonl", project_root=root
            )
            self.assertIn("translator-from-context", found)

    def test_pending_ledger_rejects_receipts_outside_project_root(self):
        from scripts.run_autonomous import _collect_worker_receipts

        with tempfile.TemporaryDirectory() as temp, tempfile.TemporaryDirectory() as outside:
            root = Path(temp)
            receipt_path = Path(outside) / "external.worker_result.json"
            receipt_path.write_text(json.dumps({
                "job_id": "external-job",
                "artifact_state": "ARTIFACT_READY_UNCONFIRMED",
            }), encoding="utf-8")
            ledger = root / "pending.jsonl"
            ledger.write_text(json.dumps({
                "job_id": "external-job",
                "receipt_path": str(receipt_path),
            }) + "\\n", encoding="utf-8")
            found = _collect_worker_receipts(
                [], pending_ledger_path=ledger, project_root=root
            )
            self.assertNotIn("external-job", found)

    def test_safe_payload_redacts_sensitive_keys_and_inline_tokens(self):
        value = {
            "account": "ok",
            "app_secret": "should-not-appear",
            "url": "https://example.test/?access_token=abc123&x=1",
            "usage": {"input_tokens": 123, "output_tokens": 45},
        }
        safe = _safe_payload(value)
        self.assertNotIn("app_secret", safe)
        self.assertNotIn("abc123", safe["url"])
        self.assertEqual(safe["usage"]["input_tokens"], 123)
        self.assertEqual(safe["usage"]["output_tokens"], 45)


if __name__ == "__main__":
    unittest.main()
