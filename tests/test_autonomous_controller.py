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

    def test_monitor_stops_polling_immediately_on_outcome_unknown(self):
        from unittest.mock import patch
        from scripts.run_autonomous import _monitor_worker_jobs

        job_id = "cli-" + "a" * 32
        record = {
            "job_id": job_id, "role": "writer", "model_id": "free-model",
            "remote_job_state": "running", "session_id": None,
        }
        with tempfile.TemporaryDirectory() as temp:
            run_dir = Path(temp)
            with patch("scripts.run_autonomous._collect_worker_jobs", return_value={job_id: record}), \
                 patch("scripts.worker_orchestrator.core.CLIENT.wait_result",
                       return_value={"job_id": job_id, "state": "outcome_unknown"} ) as wait_result, \
                 patch("scripts.worker_orchestrator.core.CLIENT.job_result") as job_result, \
                 patch("scripts.run_autonomous.time.sleep") as sleep:
                results = _monitor_worker_jobs([], run_dir, timeout_seconds=60)

            self.assertEqual(wait_result.call_count, 1)
            job_result.assert_not_called()
            sleep.assert_not_called()
            self.assertEqual(results[0]["remote_job_state"], "outcome_unknown")
            self.assertTrue((run_dir / "worker_jobs.jsonl").is_file())

    def test_monitor_consumes_completed_orphan_cli_artifact_marker(self):
        import hashlib
        from unittest.mock import patch
        from scripts.run_autonomous import _monitor_worker_jobs
        from scripts.worker_artifacts import prepare_worker_artifact, worker_artifact_paths

        job_id = "cli-" + "b" * 32
        content = "A complete recovered Writer article."
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            final_path = root / "daily_runs" / "run-a" / "slot1.md"
            prepare_worker_artifact(
                final_path, content=content, role="writer",
                model_id="free-model", input_signature="writer-input",
            )
            self.assertFalse(final_path.exists())
            job_dir = root / "cli_jobs" / job_id
            job_dir.mkdir(parents=True)
            job_record_path = job_dir / "job.json"
            job_record_path.write_text(json.dumps({
                "job_id": job_id, "role": "writer",
                "worker_slot": "writer_slot_1", "model_id": "free-model",
                "input_signature": "writer-input",
                "artifact_path": str(final_path.resolve()),
                "final_text_sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
                "state": "running",
            }), encoding="utf-8")
            job = {
                "job_id": job_id, "role": "writer", "model_id": "free-model",
                "input_signature": "writer-input", "session_id": "orphan-session",
                "remote_job_state": "running", "record_kind": "cli_job_record",
                "record_path": str(job_record_path),
                "output_path": str(final_path),
                "artifact_path": str(final_path),
            }
            run_dir = root / "controller_run"
            run_dir.mkdir()
            with patch("scripts.run_autonomous._collect_worker_jobs", return_value={job_id: job}), \
                 patch("scripts.worker_orchestrator.core.CLIENT.wait_result",
                       return_value={"job_id": job_id, "state": "completed", "session_id": "orphan-session"}), \
                 patch("scripts.worker_orchestrator.core.CLIENT.job_result",
                       return_value={"job_id": job_id, "state": "completed", "usage": {}}):
                results = _monitor_worker_jobs([], run_dir, timeout_seconds=5)

            self.assertEqual(results[0]["remote_job_state"], "completed")
            self.assertEqual(results[0]["artifact_state"], "ARTIFACT_READY_CONFIRMED")
            self.assertEqual(final_path.read_text(encoding="utf-8"), content)
            paths = worker_artifact_paths(final_path)
            self.assertTrue(paths["receipt"].is_file())
            saved_job = json.loads(job_record_path.read_text(encoding="utf-8"))
            self.assertEqual(saved_job["state"], "completed")
            self.assertEqual(saved_job["output_sha256"], hashlib.sha256(content.encode("utf-8")).hexdigest())

    def test_monitor_verifies_completed_orphan_reviewer_result_path(self):
        import hashlib
        from unittest.mock import patch
        from scripts.run_autonomous import _monitor_worker_jobs

        job_id = "cli-" + "c" * 32
        content = "# Translation review\nTRANSLATION_STATUS: PASS\n"
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            result_path = root / "daily_runs" / "run-a" / "review_report.md"
            result_path.parent.mkdir(parents=True)
            result_path.write_text(content, encoding="utf-8")
            result_hash = hashlib.sha256(result_path.read_bytes()).hexdigest()
            job_dir = root / "cli_jobs" / job_id
            job_dir.mkdir(parents=True)
            job_record_path = job_dir / "job.json"
            job_record_path.write_text(json.dumps({
                "job_id": job_id, "role": "reviewer",
                "worker_slot": "lead_reviewer", "model_id": "review-model",
                "input_signature": "review-input",
                "result_path": str(result_path.resolve()),
                "final_text_sha256": result_hash, "state": "running",
            }), encoding="utf-8")
            job = {
                "job_id": job_id, "role": "reviewer", "model_id": "review-model",
                "input_signature": "review-input", "session_id": "review-session",
                "remote_job_state": "running", "record_kind": "cli_job_record",
                "record_path": str(job_record_path), "output_path": str(result_path),
                "result_path": str(result_path),
                "final_text_sha256": result_hash,
            }
            run_dir = root / "controller_run"
            run_dir.mkdir()
            with patch("scripts.run_autonomous._collect_worker_jobs", return_value={job_id: job}), \
                 patch("scripts.worker_orchestrator.core.CLIENT.wait_result",
                       return_value={"job_id": job_id, "state": "completed"}), \
                 patch("scripts.worker_orchestrator.core.CLIENT.job_result",
                       return_value={"job_id": job_id, "state": "completed", "usage": {}}):
                results = _monitor_worker_jobs([], run_dir, timeout_seconds=5)

            self.assertEqual(results[0]["remote_job_state"], "completed")
            self.assertEqual(results[0]["artifact_state"], "RESULT_PATH_CONFIRMED")
            saved_job = json.loads(job_record_path.read_text(encoding="utf-8"))
            self.assertEqual(saved_job["state"], "completed")
            self.assertEqual(saved_job["output_sha256"], result_hash)
            self.assertEqual(saved_job["artifact_state"], "RESULT_PATH_CONFIRMED")

    def test_collect_worker_jobs_finds_orphaned_cli_job_without_sidecar(self):
        from scripts.run_autonomous import _collect_worker_jobs

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            job_id = "cli-" + "f" * 32
            job_dir = root / "data" / "runtime" / "opencode" / "cli_jobs" / job_id
            job_dir.mkdir(parents=True)
            output = root / "data" / "daily_runs" / "run-a" / "slot1.md"
            (job_dir / "job.json").write_text(json.dumps({
                "job_id": job_id,
                "role": "writer",
                "worker_slot": "writer_slot_1",
                "model_id": "free-model",
                "session_id": "orphan-session",
                "state": "running",
                "artifact_path": str(output),
                "pid": 45123,
            }), encoding="utf-8")

            jobs = _collect_worker_jobs(
                [], pending_ledger_path=root / "missing.jsonl",
                project_root=root,
            )

            self.assertIn(job_id, jobs)
            self.assertEqual(jobs[job_id]["role"], "writer")
            self.assertEqual(jobs[job_id]["session_id"], "orphan-session")
            self.assertEqual(jobs[job_id]["record_kind"], "cli_job_record")
            self.assertEqual(jobs[job_id]["record_path"], str((job_dir / "job.json").resolve()))
            self.assertEqual(jobs[job_id]["output_path"], str(output.resolve()))

    def test_collect_worker_jobs_rejects_cli_output_paths_outside_project_root(self):
        from scripts.run_autonomous import _collect_worker_jobs

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            job_id = "cli-" + "d" * 32
            job_dir = root / "data" / "runtime" / "opencode" / "cli_jobs" / job_id
            job_dir.mkdir(parents=True)
            outside = root.parent / (root.name + "-outside.md")
            (job_dir / "job.json").write_text(json.dumps({
                "job_id": job_id,
                "role": "writer",
                "worker_slot": "writer_slot_1",
                "model_id": "free-model",
                "input_signature": "input-sha",
                "state": "running",
                "artifact_path": str(outside),
            }), encoding="utf-8")

            jobs = _collect_worker_jobs(
                [], pending_ledger_path=root / "missing.jsonl",
                project_root=root,
            )

            self.assertNotIn(job_id, jobs)
            self.assertFalse(outside.exists())

    def test_collect_worker_jobs_finds_writer_and_reviewer_sidecars(self):
        from scripts.run_autonomous import _collect_worker_jobs

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            pipeline = root / "data" / "daily_runs" / "run-a"
            pipeline.mkdir(parents=True)
            writer_sidecar = pipeline / "slot1.md.job.json"
            writer_sidecar.write_text(json.dumps({
                "state": "artifact_ready_unconfirmed",
                "role": "writer", "model_id": "free-model",
                "job_id": "writer-job", "session_id": "writer-session",
                "slot": 1, "input_signature": "writer-input",
            }), encoding="utf-8")
            reviewer_sidecar = pipeline / "review_report.md.job.json"
            reviewer_sidecar.write_text(json.dumps({
                "state": "outcome_unknown", "model_id": "review-model",
                "job_id": "reviewer-job", "session_id": "review-session",
                "input_signature": "review-input",
            }), encoding="utf-8")

            jobs = _collect_worker_jobs(
                [pipeline], pending_ledger_path=root / "missing.jsonl",
                project_root=root,
            )
            self.assertEqual(jobs["writer-job"]["role"], "writer")
            self.assertEqual(jobs["writer-job"]["record_path"], str(writer_sidecar.resolve()))
            self.assertEqual(jobs["reviewer-job"]["role"], "reviewer")
            self.assertEqual(jobs["reviewer-job"]["session_id"], "review-session")

    def test_collect_worker_jobs_finds_translator_chunks_and_translation_reviewer(self):
        from scripts.run_autonomous import _collect_worker_jobs

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            pipeline = root / "data" / "daily_runs" / "run-a"
            pipeline.mkdir(parents=True)
            paper = root / "data" / "literature_cache" / "paper-a"
            translation = paper / "translation"
            sections = translation / "sections"
            sections.mkdir(parents=True)
            (pipeline / "source_context.json").write_text(
                json.dumps({"paper_dir": str(paper)}), encoding="utf-8"
            )
            chunks = sections / "chunks_manifest.json"
            chunks.write_text(json.dumps({
                "asset_name": "body",
                "chunks": [{
                    "chunk_id": "body_0001_abc",
                    "state": "artifact_ready_unconfirmed",
                    "job_id": "translator-job",
                    "model_id": "translator-model",
                    "session_id": "translator-session",
                    "input_sha256": "source-sha",
                }],
            }), encoding="utf-8")
            review = translation / "translation_review_job.json"
            review.write_text(json.dumps({
                "state": "running", "job_id": "translation-review-job",
                "model_id": "review-model", "session_id": "review-session",
                "input_signature": "translation-review-input",
            }), encoding="utf-8")

            jobs = _collect_worker_jobs(
                [pipeline], pending_ledger_path=root / "missing.jsonl",
                project_root=root,
            )
            self.assertEqual(jobs["translator-job"]["role"], "translator")
            self.assertEqual(jobs["translator-job"]["chunk_id"], "body_0001_abc")
            self.assertEqual(jobs["translation-review-job"]["role"], "reviewer")

    def test_receipt_merge_preserves_job_sidecar_path(self):
        import hashlib
        from scripts.run_autonomous import _collect_worker_jobs
        from scripts.worker_artifacts import PROTOCOL, worker_artifact_paths

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            pipeline = root / "data" / "daily_runs" / "run-a"
            pipeline.mkdir(parents=True)
            output = pipeline / "slot1.md"
            sidecar = output.with_name(output.name + ".job.json")
            sidecar.write_text(json.dumps({
                "state": "artifact_ready_unconfirmed",
                "model_id": "writer-model", "job_id": "writer-job",
                "slot": 1, "input_signature": "input-sha",
            }), encoding="utf-8")
            paths = worker_artifact_paths(output)
            staged_content = ("# 标题\n" + "正文" * 800).encode("utf-8")
            paths["staging"].write_bytes(staged_content)
            paths["ready"].write_text(json.dumps({
                "protocol": PROTOCOL, "schema_version": 1, "ready": True,
                "role": "writer", "model_id": "writer-model",
                "input_signature": "input-sha",
                "content_sha256": hashlib.sha256(staged_content).hexdigest(),
                "size_bytes": len(staged_content),
            }), encoding="utf-8")
            from scripts.worker_artifacts import consume_worker_artifact
            consume_worker_artifact(
                output, role="writer", model_id="writer-model",
                input_signature="input-sha", job_id="writer-job",
                remote_job_state="running", session_id="writer-session",
            )
            jobs = _collect_worker_jobs(
                [pipeline], pending_ledger_path=root / "missing.jsonl",
                project_root=root,
            )
            self.assertEqual(jobs["writer-job"]["record_path"], str(sidecar.resolve()))
            self.assertEqual(jobs["writer-job"]["record_kind"], "job_sidecar")
            self.assertTrue(jobs["writer-job"]["receipt_path"].endswith(".worker_result.json"))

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
            }) + "\n", encoding="utf-8")
            found = _collect_worker_receipts(
                [], pending_ledger_path=ledger, project_root=root
            )
            self.assertNotIn("external-job", found)

    def test_reconciliation_preserves_writer_artifact_hash_for_cache_reuse(self):
        from scripts.run_autonomous import _merge_reconciled_job_record
        import hashlib

        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "slot1.md"
            output.write_text("# 标题\n" + "正文" * 800, encoding="utf-8")
            digest = hashlib.sha256(output.read_bytes()).hexdigest()
            saved = {
                "state": "artifact_ready_unconfirmed",
                "job_id": "writer-job",
                "input_signature": "input-sha",
                "model_id": "writer-model",
            }
            merged = _merge_reconciled_job_record(
                saved, job_id="writer-job", remote_state="completed",
                receipt={"output_sha256": digest}, output_path=output,
            )
            self.assertEqual(merged["state"], "completed")
            self.assertEqual(merged["output_sha256"], digest)
            self.assertEqual(merged["artifact_state"], "ARTIFACT_READY_CONFIRMED")

    def test_reconciliation_rejects_missing_artifact_hash(self):
        from scripts.run_autonomous import _merge_reconciled_job_record

        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "slot1.md"
            output.write_text("# 标题\n" + "正文" * 800, encoding="utf-8")
            saved = {"state": "artifact_ready_unconfirmed", "job_id": "writer-job"}
            with self.assertRaisesRegex(RuntimeError, "missing its output hash or file"):
                _merge_reconciled_job_record(
                    saved, job_id="writer-job", remote_state="completed",
                    receipt={}, output_path=output,
                )

    def test_reconciliation_rejects_missing_artifact_file(self):
        from scripts.run_autonomous import _merge_reconciled_job_record

        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "missing.md"
            saved = {"state": "artifact_ready_unconfirmed", "job_id": "writer-job"}
            with self.assertRaisesRegex(RuntimeError, "missing its output hash or file"):
                _merge_reconciled_job_record(
                    saved, job_id="writer-job", remote_state="completed",
                    receipt={"output_sha256": "a" * 64}, output_path=output,
                )

    def test_reconciliation_rejects_artifact_hash_mismatch(self):
        from scripts.run_autonomous import _merge_reconciled_job_record

        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "slot1.md"
            output.write_text("# 标题\n" + "正文" * 800, encoding="utf-8")
            saved = {"state": "artifact_ready_unconfirmed", "job_id": "writer-job"}
            with self.assertRaisesRegex(RuntimeError, "artifact hash mismatch"):
                _merge_reconciled_job_record(
                    saved, job_id="writer-job", remote_state="completed",
                    receipt={"output_sha256": "not-the-file-hash"}, output_path=output,
                )

    def test_session_preflight_distinguishes_expired_mismatched_and_unverified(self):
        from scripts.run_autonomous import _session_preflight_failure_state

        self.assertEqual(
            _session_preflight_failure_state("login_required", "login_or_verification_marker"),
            "SESSION_EXPIRED",
        )
        self.assertEqual(
            _session_preflight_failure_state("unknown", "account_identity_mismatch"),
            "ACCOUNT_IDENTITY_MISMATCH",
        )
        self.assertEqual(
            _session_preflight_failure_state("unknown", "account_identity_not_visible"),
            "SESSION_AUTH_UNVERIFIED",
        )

    def test_wechat_session_preflight_checks_every_account_profile(self):
        import sys
        import types
        from unittest.mock import patch
        from scripts.run_autonomous import _preflight_wechat_sessions

        opened = []

        class Locator:
            def __init__(self, value):
                self.value = value
            def count(self):
                return 1
            def is_visible(self):
                return True
            def evaluate(self, _script):
                return self.value

        class Page:
            def __init__(self, account_name):
                self.account_name = account_name
                self.url = "https://mp.weixin.qq.com/cgi-bin/home?token=123456"
            def goto(self, *_args, **_kwargs):
                pass
            def wait_for_timeout(self, *_args):
                pass
            def locator(self, _selector):
                return Locator(self.account_name)

        class Context:
            def __init__(self, account_name):
                self.pages = [Page(account_name)]
            def close(self):
                pass

        def start_context(_playwright, profile, headless):
            opened.append((str(profile), headless))
            account_name = "国科低碳视界" if Path(profile).name == "a" else "成核生长"
            return Context(account_name)

        fake_browser_control = types.ModuleType("scripts.browser_control")
        fake_browser_control._start_context = start_context
        fake_browser_control.page_probe = lambda _page: {
            "url": "https://mp.weixin.qq.com/cgi-bin/home?token=123456",
            "bodyText": "公众号后台",
        }
        fake_browser_control._read_configured_account_identity = (
            lambda page, _selector: (page.account_name, None)
        )
        fake_browser_control.read_account_identity_with_fallback = (
            lambda page, _selector: (page.account_name, None, "[data-account-name]")
        )
        fake_browser_control.classify_auth_state = lambda _snapshot, expected_account, observed_account: (
            ("authenticated", "configured_account_identity_match")
            if expected_account == observed_account else ("unknown", "account_identity_mismatch")
        )

        with tempfile.TemporaryDirectory() as config_temp:
            config_path = Path(config_temp) / "config"
            config_path.mkdir()
            (config_path / "browser.json").write_text(json.dumps({
                "selectors": {"account_name": "[data-account-name]"}
            }), encoding="utf-8")

            class Runtime:
                pass

            class Manager:
                def __enter__(self):
                    return Runtime()
                def __exit__(self, *_args):
                    return False

            fake_sync = types.ModuleType("playwright.sync_api")
            fake_sync.sync_playwright = lambda: Manager()
            fake_package = types.ModuleType("playwright")
            fake_package.__path__ = []

            with patch("scripts.run_autonomous.ROOT", Path(config_temp)), \
                 patch.dict(sys.modules, {
                     "playwright": fake_package,
                     "playwright.sync_api": fake_sync,
                     "scripts.browser_control": fake_browser_control,
                 }):
                statuses = _preflight_wechat_sessions({
                    "guoke_lowcarbon": {"label": "国科低碳视界", "profile_dir": str(Path(config_temp) / "a")},
                    "research_subscription": {"label": "成核生长", "profile_dir": str(Path(config_temp) / "b")},
                })

        self.assertEqual(statuses, {
            "guoke_lowcarbon": "SESSION_READY_ACCOUNT_VERIFIED",
            "research_subscription": "SESSION_READY_ACCOUNT_VERIFIED",
        })
        self.assertEqual(len(opened), 2)
        self.assertTrue(all(headless is True for _, headless in opened))

    def test_browser_preflight_checks_headless_msedge_without_cdp(self):
        import sys
        import types
        from unittest.mock import patch
        from scripts.run_autonomous import _preflight_browser_runtime

        launched = []

        class FakeBrowser:
            version = "130.0.0.0"
            def close(self):
                launched.append("closed")

        class FakeChromium:
            def launch(self, **kwargs):
                launched.append(kwargs)
                return FakeBrowser()

        class Manager:
            def __enter__(self):
                obj = types.SimpleNamespace(chromium=FakeChromium())
                return obj
            def __exit__(self, *_args):
                return False

        fake_sync = types.ModuleType("playwright.sync_api")
        fake_sync.sync_playwright = lambda: Manager()
        fake_package = types.ModuleType("playwright")
        fake_package.__path__ = []

        with patch.dict(sys.modules, {
            "playwright": fake_package,
            "playwright.sync_api": fake_sync,
        }):
            runtime = _preflight_browser_runtime()

        self.assertTrue(runtime["available"])
        self.assertTrue(runtime["headless"])
        self.assertEqual(runtime["channel"], "msedge")
        self.assertEqual(runtime["connection_mode"], "headless_persistent_profile")
        self.assertEqual(launched[0]["channel"], "msedge")
        self.assertEqual(launched[0]["headless"], True)

    def test_skip_collections_does_not_force_api_draft_mode(self):
        import sys
        from unittest.mock import patch
        from scripts import run_autonomous

        captured = {}

        def fake_preflight_only(*, skip_collections: bool = False, use_api_draft: bool = False):
            captured["skip_collections"] = skip_collections
            captured["use_api_draft"] = use_api_draft
            return 0

        with patch.object(sys, "argv", ["run_autonomous.py", "--preflight-only", "--skip-collections"]), \
             patch("scripts.run_autonomous._run_preflight_only", side_effect=fake_preflight_only):
            code = run_autonomous.main()

        self.assertEqual(code, 0)
        self.assertTrue(captured["skip_collections"])
        self.assertFalse(captured["use_api_draft"])


    def test_controller_lease_is_global_and_blocks_a_second_run(self):
        from scripts.run_autonomous import _acquire_lock

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            root.mkdir(exist_ok=True)
            lease = _acquire_lock(root)
            try:
                self.assertEqual(lease, root / ".controller-lease.json")
                with self.assertRaisesRegex(RuntimeError, "Another controller process is still active"):
                    _acquire_lock(root)
            finally:
                lease.unlink(missing_ok=True)

    def test_preflight_only_reports_environment_without_starting_a_run(self):
        import io
        from contextlib import redirect_stdout
        from unittest.mock import patch
        from scripts.run_autonomous import _run_preflight_only

        with tempfile.TemporaryDirectory() as temp:
            output = io.StringIO()
            with patch("scripts.run_autonomous._controller_root", return_value=Path(temp)), \
                 patch("scripts.run_autonomous._preflight", return_value={"opencode_cli_available": True}), \
                 redirect_stdout(output):
                status = _run_preflight_only()

            self.assertEqual(status, 0)
            report = json.loads(output.getvalue())
            self.assertEqual(report["status"], "PREFLIGHT_PASSED")
            self.assertFalse(report["worker_dispatch_performed"])
            self.assertFalse(report["draft_creation_performed"])
            self.assertFalse((Path(temp) / ".controller-lease.json").exists())
            report_path = Path(temp) / "preflight_last.json"
            self.assertTrue(report_path.is_file())
            saved = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["status"], "PREFLIGHT_PASSED")
            self.assertFalse(saved["worker_dispatch_performed"])

    def test_preflight_only_persists_failure_without_worker_or_draft_side_effects(self):
        import io
        from contextlib import redirect_stdout
        from unittest.mock import patch
        from scripts.run_autonomous import _run_preflight_only

        with tempfile.TemporaryDirectory() as temp:
            output = io.StringIO()
            with patch("scripts.run_autonomous._controller_root", return_value=Path(temp)), \
                 patch(
                     "scripts.run_autonomous._preflight",
                     side_effect=RuntimeError(
                         "SESSION_EXPIRED: no QR code was captured and no headed login was opened."
                     ),
                 ), \
                 redirect_stdout(output):
                status = _run_preflight_only()

            self.assertEqual(status, 2)
            report = json.loads(output.getvalue())
            self.assertEqual(report["status"], "PREFLIGHT_FAILED")
            self.assertIn("SESSION_EXPIRED", report["error"])
            self.assertFalse(report["worker_dispatch_performed"])
            self.assertFalse(report["draft_creation_performed"])
            saved = json.loads((Path(temp) / "preflight_last.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["status"], "PREFLIGHT_FAILED")
            self.assertFalse((Path(temp) / ".controller-lease.json").exists())

    def test_local_collection_preflight_validates_all_seven_mappings_per_account(self):
        from unittest.mock import patch
        from scripts.run_autonomous import _validate_local_collection_assets, COLLECTION_PILLAR_IDS

        def resolve(account_key, pillar_id):
            return {}, {"biz_id": "biz-" + account_key}, {
                "name": "合集-" + pillar_id,
                "url": "https://mp.weixin.qq.com/mp/appmsgalbum?__biz=biz-" + account_key
                      + "&album_id=album-" + pillar_id,
            }

        with patch("scripts.collections.resolve_collection", side_effect=resolve) as resolver, \
             patch("scripts.collections.load_native_profile_card",
                   side_effect=lambda key: ("<div></div>", Path("/data") / (key + ".html"))) as cards, \
             patch("scripts.native_collection_assigner.album_id_from_url",
                   side_effect=lambda url: url.split("album_id=", 1)[1]):
            report = _validate_local_collection_assets()

        self.assertEqual(resolver.call_count, 2 * len(COLLECTION_PILLAR_IDS))
        self.assertEqual(cards.call_count, 2)
        self.assertEqual(report["guoke_lowcarbon"]["validated_collection_count"], 7)
        self.assertEqual(report["research_subscription"]["validated_collection_count"], 7)

    def test_account_result_classification_never_confuses_unknown_create_with_collection_pending(self):
        from scripts.run_autonomous import _account_result_status

        self.assertEqual(_account_result_status({
            "appmsgid": "100000433",
            "delivery_state": "DRAFT_CREATED_COLLECTION_CONFIGURED",
            "collection_state": "DRAFT_SELECTION_VERIFIED",
        }), "COMPLETED")
        self.assertEqual(_account_result_status({
            "appmsgid": "100000433",
            "delivery_state": "DRAFT_CREATED_COLLECTION_PENDING",
            "collection_state": "NATIVE_ASSIGNMENT_PENDING",
        }), "COLLECTION_PENDING")
        self.assertEqual(_account_result_status({
            "appmsgid": "100000433",
            "delivery_state": "OUTCOME_UNKNOWN",
            "collection_state": "BLOCKED_UNKNOWN_DRAFT_OUTCOME",
        }), "RECOVERY_REQUIRED")
        self.assertEqual(_account_result_status({
            "delivery_state": "REJECTED",
            "collection_state": "BLOCKED_NO_CONFIRMED_DRAFT",
        }), "RECOVERY_REQUIRED")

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

    def test_summarize_worker_usage_and_recovery_aggregates_run_scoped_data(self):
        from scripts.run_autonomous import _summarize_worker_usage_and_recovery

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            pipeline_dir = root / "data" / "daily_runs" / "2026-11-14" / "guoke_lowcarbon" / "run-1"
            paper_dir = root / "data" / "literature_cache" / "paper-1"
            sections_dir = paper_dir / "translation" / "sections"
            sections_dir.mkdir(parents=True)
            pipeline_dir.mkdir(parents=True)

            (pipeline_dir / "source_context.json").write_text(
                json.dumps({"paper_dir": str(paper_dir)}), encoding="utf-8"
            )
            (sections_dir / "chunks_manifest.json").write_text(json.dumps({
                "asset_name": "body",
                "chunks": [{
                    "chunk_id": "body_0001_abc",
                    "state": "complete",
                    "model_id": "beam-free",
                    "job_id": "job-t-2",
                    "recovery_count": 1,
                    "repair_count": 1,
                    "attempts_history": [{
                        "model_id": "iceman-free",
                        "job_id": "job-t-1",
                        "attempt_kind": "initial",
                        "remote_state": "completed",
                        "reason_code": "NUMERIC_MISMATCH",
                        "next_action": "targeted_repair",
                    }],
                }],
            }), encoding="utf-8")
            (pipeline_dir / "worker_summary.json").write_text(json.dumps({
                "translation": {"job_id": "job-tr-rev", "recovery_count": 1},
                "slots": [{"job_id": "job-w-1", "recovery_count": 1}],
                "reviewer": {"job_id": "job-rev-1", "recovery_count": 0},
            }), encoding="utf-8")

            usage_dir = root / "data" / "runtime" / "opencode"
            usage_dir.mkdir(parents=True)
            (usage_dir / "model_usage.jsonl").write_text("\n".join([
                json.dumps({
                    "role": "translator", "model_id": "iceman-free", "job_id": "job-t-1",
                    "state": "completed_numeric_mismatch", "duration_seconds": 12.0,
                    "usage": {"input_tokens": 500, "output_tokens": 100},
                    "timestamp": "2026-11-14T10:00:05+08:00",
                }),
                json.dumps({
                    "role": "translator", "model_id": "beam-free", "job_id": "job-t-2",
                    "state": "completed", "duration_seconds": 15.0,
                    "usage": {"input_tokens": 600, "output_tokens": 150},
                    "timestamp": "2026-11-14T10:00:25+08:00",
                }),
                json.dumps({
                    "role": "writer", "model_id": "beam-free", "job_id": "job-w-1",
                    "state": "completed", "duration_seconds": 30.0,
                    "usage": {"input_tokens": 1000, "output_tokens": 400},
                    "timestamp": "2026-11-14T10:01:00+08:00",
                }),
                # Unrelated job from another run must be excluded
                json.dumps({
                    "role": "translator", "model_id": "other-free", "job_id": "job-unrelated",
                    "state": "completed", "duration_seconds": 99.0,
                    "usage": {"input_tokens": 99999, "output_tokens": 99999},
                    "timestamp": "2026-11-14T10:00:30+08:00",
                }),
            ]) + "\n", encoding="utf-8")

            usage_sum, rec_sum = _summarize_worker_usage_and_recovery(
                [pipeline_dir],
                [],
                created_at="2026-11-14T10:00:00+08:00",
                finished_at="2026-11-14T10:02:00+08:00",
                project_root=root,
            )
            self.assertEqual(usage_sum["total_calls"], 3)
            self.assertEqual(usage_sum["completed_calls"], 2)
            self.assertEqual(usage_sum["failed_or_recovered_calls"], 1)
            self.assertEqual(usage_sum["total_input_tokens"], 2100)
            self.assertEqual(usage_sum["total_output_tokens"], 650)
            self.assertEqual(rec_sum["translation_recoveries"], 1)
            self.assertEqual(rec_sum["writer_recoveries"], 1)
            self.assertEqual(rec_sum["total_recoveries"], 2)
            self.assertEqual(len(rec_sum["chunk_events"]), 1)
            self.assertEqual(rec_sum["chunk_events"][0]["chunk_id"], "body_0001_abc")

    def test_safe_payload_preserves_worker_authorization(self):
        payload = {
            "worker_authorization": {
                "catalog_source": "live",
                "authorized_models": {"translator": ["iceman-contributor-free"], "writer": ["beam-free"]},
            },
            "access_token": "secret-token",
        }
        safe = _safe_payload(payload)
        self.assertNotIn("access_token", safe)
        self.assertIn("worker_authorization", safe)
        self.assertEqual(
            safe["worker_authorization"]["authorized_models"]["translator"],
            ["iceman-contributor-free"],
        )

    def test_two_account_isolation_allows_second_account_when_first_fails(self):
        import os
        from unittest.mock import patch
        from scripts import run_autonomous

        called_accounts = []

        def fake_run_daily_pipeline(**kwargs):
            acc = kwargs["account_name"]
            called_accounts.append(acc)
            if acc == "guoke_lowcarbon":
                raise RuntimeError("Simulated translation failure for account 1")
            return {
                "success": True,
                "appmsgid": "100000999",
                "articles_count": 4,
                "titles": ["t1", "t2", "t3", "t4"],
                "delivery_state": "DRAFT_CREATED_COLLECTION_SKIPPED",
                "collection_state": "COLLECTION_SKIPPED",
                "draft_readback_verification": {"verified": True, "matched_title_count": 4},
            }

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            daily_root = root / "daily_runs"
            controller_root = root / "autonomous_runs"
            with patch.dict(os.environ, {"WECHAT_ACCOUNT_PACE_SECONDS": "0"}), \
                 patch("scripts.run_autonomous._controller_root", return_value=controller_root), \
                 patch("scripts.run_autonomous._pipeline_run_dir", side_effect=lambda acc, pid: daily_root / acc / pid), \
                 patch(
                     "scripts.run_autonomous._preflight",
                     return_value={
                         "wechat_sessions": {},
                         "accounts": {
                             "guoke_lowcarbon": {"preflight_ok": True, "preflight_status": "SESSION_OK"},
                             "research_subscription": {"preflight_ok": True, "preflight_status": "SESSION_OK"},
                         },
                         "model_order": {"translator": ["m1"], "writer": ["m1"], "reviewer": ["m1"]},
                     },
                 ), \
                 patch("scripts.run_autonomous._monitor_worker_jobs", return_value=[]), \
                 patch("scripts.run_autonomous._summarize_worker_usage_and_recovery", return_value=({}, {})), \
                 patch("scripts.run_daily_draft.run_daily_pipeline", side_effect=fake_run_daily_pipeline):
                exit_code = run_autonomous.run_controller(reconcile_seconds=0, skip_collections=True)

            self.assertEqual(exit_code, 2)
            self.assertEqual(called_accounts, ["guoke_lowcarbon", "research_subscription"])
            manifests = list(controller_root.rglob("controller_manifest.json"))
            self.assertEqual(len(manifests), 1)
            manifest = json.loads(manifests[0].read_text(encoding="utf-8"))
            self.assertEqual(manifest["accounts"]["guoke_lowcarbon"]["status"], "RECOVERY_REQUIRED")
            self.assertEqual(manifest["accounts"]["research_subscription"]["status"], "COMPLETED")


if __name__ == "__main__":
    unittest.main()
