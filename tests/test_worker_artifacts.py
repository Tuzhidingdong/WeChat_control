from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from scripts.worker_artifacts import (
    PROTOCOL,
    consume_worker_artifact,
    prepare_worker_artifact,
    worker_artifact_paths,
    worker_artifact_is_usable,
)


class WorkerArtifactProtocolTests(unittest.TestCase):
    def test_controller_prepares_worker_final_response_for_existing_protocol(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / "slot1.md"
            content = "# 标题\n" + "正文" * 800
            marker = prepare_worker_artifact(
                target, content=content, role="writer",
                model_id="opencode-go/test-free", input_signature="input-sha",
            )
            self.assertTrue(marker["ready"])
            self.assertEqual(marker["content_sha256"], hashlib.sha256(content.encode("utf-8")).hexdigest())
            self.assertEqual(marker["size_bytes"], len(content.encode("utf-8")))
            receipt = consume_worker_artifact(
                target, role="writer", model_id="opencode-go/test-free",
                input_signature="input-sha", job_id="cli-123",
                remote_job_state="completed",
            )
            self.assertIsNotNone(receipt)
            self.assertEqual(receipt["artifact_state"], "ARTIFACT_READY_CONFIRMED")
            self.assertEqual(target.read_text(encoding="utf-8"), content)

    def test_empty_worker_final_response_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaisesRegex(ValueError, "empty"):
                prepare_worker_artifact(
                    Path(temp) / "result.md", content=" ",
                    role="writer", model_id="opencode-go/test", input_signature="sig",
                )

    def test_ready_artifact_snapshot_keeps_remote_state_separate(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / "slot1.md"
            paths = worker_artifact_paths(target)
            content = "# 标题\n" + "正文" * 800
            paths["staging"].write_text(content, encoding="utf-8")
            data = content.encode("utf-8")
            paths["ready"].write_text(json.dumps({
                "protocol": PROTOCOL, "schema_version": 1, "ready": True,
                "role": "writer", "model_id": "opencode-go/test-free",
                "input_signature": "input-sha",
                "content_sha256": hashlib.sha256(data).hexdigest(),
                "size_bytes": len(data),
            }), encoding="utf-8")
            receipt = consume_worker_artifact(
                target, role="writer", model_id="opencode-go/test-free",
                input_signature="input-sha", job_id="job-123",
                remote_job_state="running",
            )
            self.assertIsNotNone(receipt)
            self.assertEqual(receipt["artifact_state"], "ARTIFACT_READY_UNCONFIRMED")
            self.assertEqual(receipt["remote_job_state"], "running")
            self.assertEqual(receipt["job_id"], "job-123")
            self.assertEqual(target.read_text(encoding="utf-8"), content)
            stored = json.loads(paths["receipt"].read_text(encoding="utf-8"))
            self.assertEqual(stored["output_sha256"], receipt["output_sha256"])

    def test_remote_completed_without_verified_receipt_is_not_usable(self):
        self.assertFalse(worker_artifact_is_usable(
            None, content_valid=True, output_sha256="a" * 64, remote_job_state="completed"
        ))
        self.assertFalse(worker_artifact_is_usable(
            {"protocol": PROTOCOL, "artifact_state": "ARTIFACT_READY_UNCONFIRMED"},
            content_valid=True, output_sha256="a" * 64, remote_job_state="completed"
        ))

    def test_verified_artifact_can_be_used_before_remote_job_completes(self):
        receipt = {
            "protocol": PROTOCOL,
            "artifact_state": "ARTIFACT_READY_UNCONFIRMED",
            "output_sha256": "a" * 64,
        }
        self.assertTrue(worker_artifact_is_usable(
            receipt, content_valid=True, output_sha256="a" * 64, remote_job_state="running"
        ))
        self.assertFalse(worker_artifact_is_usable(
            receipt, content_valid=False, output_sha256="a" * 64, remote_job_state="running"
        ))
        self.assertFalse(worker_artifact_is_usable(
            receipt, content_valid=True, output_sha256="a" * 64, remote_job_state="failed"
        ))

    def test_modified_snapshot_is_rejected_even_when_content_shape_is_valid(self):
        receipt = {
            "protocol": PROTOCOL,
            "artifact_state": "ARTIFACT_READY_UNCONFIRMED",
            "output_sha256": "a" * 64,
        }
        self.assertFalse(worker_artifact_is_usable(
            receipt, content_valid=True, output_sha256="b" * 64,
            remote_job_state="running",
        ))

    def test_wrong_input_or_role_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / "translation.md"
            paths = worker_artifact_paths(target)
            paths["staging"].write_text("翻译结果 42", encoding="utf-8")
            paths["ready"].write_text(json.dumps({
                "protocol": PROTOCOL, "schema_version": 1, "ready": True,
                "role": "translator", "model_id": "model-a",
                "input_signature": "wrong-input",
            }), encoding="utf-8")
            self.assertIsNone(consume_worker_artifact(
                target, role="translator", model_id="model-a",
                input_signature="expected-input", job_id="job-2",
                remote_job_state="running",
            ))
            self.assertFalse(target.exists())

    def test_ready_marker_hash_or_size_mismatch_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / "artifact.md"
            prepared = prepare_worker_artifact(
                target, content="verified source content",
                role="writer", model_id="opencode-go/test-free",
                input_signature="input-sha",
            )
            paths = worker_artifact_paths(target)
            paths["staging"].write_text("tampered but valid UTF-8", encoding="utf-8")
            self.assertIsNone(consume_worker_artifact(
                target, role="writer", model_id="opencode-go/test-free",
                input_signature="input-sha", job_id="job-123",
                remote_job_state="running",
            ))
            self.assertFalse(target.exists())
            self.assertEqual(prepared["content_sha256"], hashlib.sha256(
                b"verified source content"
            ).hexdigest())

    def test_ready_marker_without_staging_file_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / "artifact.md"
            worker_artifact_paths(target)["ready"].write_text("{}", encoding="utf-8")
            self.assertIsNone(consume_worker_artifact(
                target, role="writer", model_id="m", input_signature="s",
                job_id="job", remote_job_state="running",
            ))


if __name__ == "__main__":
    unittest.main()
