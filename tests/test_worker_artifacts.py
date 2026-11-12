from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from scripts.worker_artifacts import (
    PROTOCOL,
    consume_worker_artifact,
    worker_artifact_paths,
)


class WorkerArtifactProtocolTests(unittest.TestCase):
    def test_ready_artifact_snapshot_keeps_remote_state_separate(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / "slot1.md"
            paths = worker_artifact_paths(target)
            content = "# 标题\\n" + "正文" * 800
            paths["staging"].write_text(content, encoding="utf-8")
            paths["ready"].write_text(json.dumps({
                "protocol": PROTOCOL, "schema_version": 1, "ready": True,
                "role": "writer", "model_id": "opencode-go/test-free",
                "input_signature": "input-sha",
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
