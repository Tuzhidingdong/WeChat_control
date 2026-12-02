"""Regression tests for the three local Issue #43 fixes.

Local branch: fix/issue43-body0006-slot-reconcile (1b1d927, dc87063, 2c9a29f),
integrated with PR #48 on fix/issue43-pr48-integration-20261202.

Covered local fixes:
  1. legacy supervisor sidecar v2 without start tokens must be reconciled
     instead of being rejected as "sidecar fields missing";
  2. PID key normalization plus WinError-87/OSError safe handling in the
     job lifecycle process scan;
  3. promotion of an identity-matched ready artifact left by an interrupted
     attempt instead of dispatching a duplicate Worker.

PR #48 rules that must keep holding together with the local fixes are asserted
as well (v3 sidecars without tokens still fail closed, corrupt/conflicting
event streams never recover a result).
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import opencode_cli_runner as cli
from scripts.worker_artifacts import prepare_worker_artifact


class LocalSlotReconcileFixTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.jobs = self.root / "data" / "runtime" / "opencode" / "cli_jobs"
        self.jobs.mkdir(parents=True)

    # -------------------------------------------------------------- helpers
    def _events(self, text="A recovered translation.", *, message_id="msg-final", reason="stop"):
        items = [
            {
                "type": "text",
                "part": {"type": "text", "messageID": message_id, "text": text},
            },
            {
                "type": "step_finish",
                "part": {"type": "step-finish", "messageID": message_id, "reason": reason},
            },
        ]
        return "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in items).encode("utf-8")

    def _job(
        self,
        suffix="a",
        *,
        role="translator",
        text="A recovered translation.",
        event_bytes=None,
        schema_version=2,
        supervisor_pid=2244,
        child_pid=17540,
        include_tokens=False,
        record_overrides=None,
        sidecar_overrides=None,
    ):
        job_id = "cli-" + suffix * 32
        directory = self.jobs / job_id
        directory.mkdir()
        events_path = directory / "events.jsonl"
        events_path.write_bytes(self._events(text) if event_bytes is None else event_bytes)
        record = {
            "schema_version": 1,
            "job_id": job_id,
            "attempt_id": job_id,
            "chunk_id": job_id,
            "role": role,
            "worker_slot": f"{role}_slot_1",
            "model_id": "iceman-contributor-free",
            "input_signature": "input-old",
            "task_sha256": "task-old",
            "agent_policy_sha256": "agent-old",
            "artifact_path": None,
            "result_path": None,
            "events_path": str(events_path.resolve()),
            "pid": supervisor_pid or None,
            "supervisor_pid": supervisor_pid or None,
            "process_start_token": "windows:134405640616060419" if supervisor_pid else None,
            "state": "completed",
            "created_at": "2026-12-01T02:01:01+00:00",
            "finished_at": "2026-12-01T02:01:57+00:00",
            "exit_code": 0,
            "terminal_reason": "stop",
            "requested_session_id": None,
            "final_text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        }
        if record_overrides:
            record.update(record_overrides)
        (directory / "job.json").write_text(
            json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        sidecar = {
            "schema_version": schema_version,
            "job_id": job_id,
            "attempt_id": job_id,
            "chunk_id": job_id,
            "supervisor_pid": supervisor_pid or 0,
            "child_pid": child_pid or 0,
            "child_exit_code": 0,
            "remote_state": "completed",
            "local_state": "result_collected",
            "output_path": str(events_path.resolve()),
            "updated_at": "2026-12-01T02:01:57.290661+00:00",
        }
        if include_tokens:
            sidecar["supervisor_start_token"] = (
                "windows:134405640616060419" if supervisor_pid else None
            )
            sidecar["child_start_token"] = "windows:child-token" if child_pid else None
        if sidecar_overrides:
            sidecar.update(sidecar_overrides)
        sidecar_path = directory / f"{job_id}.supervisor.json"
        sidecar_path.write_text(json.dumps(sidecar, ensure_ascii=False, indent=2), encoding="utf-8")
        return job_id, directory, sidecar_path, record

    def _inspect(self, job_id, *, alive=None, tokens=None, listed=None, commands=None):
        alive = alive or {}
        tokens = tokens or {}
        listed = {} if listed is None else listed
        commands = commands or {}
        with patch.object(cli, "_pid_running", side_effect=lambda pid: alive.get(pid, False)), \
             patch.object(cli, "_process_start_token", side_effect=lambda pid: tokens.get(pid)), \
             patch.object(cli, "_process_command_line", side_effect=lambda pid: commands.get(pid)), \
             patch.object(cli, "_list_job_processes", return_value=listed):
            return cli.inspect_cli_job_lifecycle(self.root, job_id)

    def _ready_artifact(self, *, role="translator", model_id="iceman-contributor-free",
                       input_signature="input-old", content="A recovered translation.",
                       job_id="cli-" + "f" * 32):
        target = self.root / "formal-output.md"
        prepare_worker_artifact(
            target,
            content=content,
            role=role,
            model_id=model_id,
            input_signature=input_signature,
        )
        marker = json.loads(target.with_name(target.name + ".worker.ready.json").read_text(encoding="utf-8"))
        marker["job_id"] = job_id
        target.with_name(target.name + ".worker.ready.json").write_text(
            json.dumps(marker, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return target, marker

    def _promote(self, *, role="translator", model_id="iceman-contributor-free",
                 input_signature="input-old", artifact_path):
        client = cli.OpenCodeCLIClient()
        return client._promote_matching_ready_artifact(
            self.root,
            role=role,
            model_id=model_id,
            input_signature=input_signature,
            agent_policy_sha256="agent-old",
            artifact_path=str(artifact_path),
            result_path=None,
            requested_session_id=None,
        )

    # ------------------------------------------- fix 1: legacy sidecar v2
    def test_v2_sidecar_without_start_tokens_is_reconciled_not_rejected(self):
        job_id, _, sidecar_path, _ = self._job("a")
        before = sidecar_path.read_bytes()

        observation = self._inspect(job_id, alive={2244: False, 17540: False})

        self.assertEqual(observation["state"], "COMPLETED_RESULT_RECOVERED")
        self.assertNotEqual(observation.get("reason"), "supervisor_sidecar_fields_missing")
        # The Job-local files must stay untouched by the inspection itself.
        self.assertEqual(sidecar_path.read_bytes(), before)

    def test_v3_sidecar_without_start_tokens_still_fails_closed(self):
        job_id, _, _, _ = self._job("b", schema_version=3)

        observation = self._inspect(job_id, alive={2244: False, 17540: False})

        self.assertEqual(observation["state"], "PROCESS_IDENTITY_UNKNOWN")
        self.assertEqual(observation["reason"], "supervisor_sidecar_fields_missing")

    def test_missing_token_never_proves_death_process_liveness_decides(self):
        # A v2 sidecar without tokens is reconciled, but a still-running process
        # keeps the slot occupied: a missing token is never proof of death.
        job_id, _, _, _ = self._job("c")
        observation = self._inspect(
            job_id,
            alive={2244: True, 17540: True},
            tokens={2244: "windows:live-token", 17540: "windows:live-child-token"},
            commands={2244: "opencode worker cli-cccccccccccccccccccccccccccccccc"},
        )
        self.assertIn(observation["state"], {"ACTIVE_VERIFIED", "PROCESS_IDENTITY_UNKNOWN"})
        self.assertNotEqual(observation["state"], "COMPLETED_RESULT_RECOVERED")

    # ------------------------------ fix 2: PID key normalization + errors
    def test_listed_process_pid_lookup_tolerates_string_keys(self):
        self.assertTrue(cli._listed_process_has_pid({2244: "python a"}, 2244))
        self.assertTrue(cli._listed_process_has_pid({"2244": "python a"}, 2244))
        self.assertFalse(cli._listed_process_has_pid({"9999": "python a"}, 2244))
        self.assertEqual(
            cli._listed_process_command({"2244": "python worker cli-abc"}, 2244),
            "python worker cli-abc",
        )
        self.assertEqual(
            cli._listed_process_command({2244: "python worker cli-abc"}, 2244),
            "python worker cli-abc",
        )

    def test_pid_liveness_oserror_fails_closed_instead_of_crashing(self):
        job_id, _, _, _ = self._job("d")

        error = OSError(87, "The parameter is incorrect")
        error.winerror = 87
        with patch.object(cli, "_pid_running", side_effect=error), \
             patch.object(cli, "_process_start_token", return_value=None), \
             patch.object(cli, "_list_job_processes", return_value={}):
            observation = cli.inspect_cli_job_lifecycle(self.root, job_id)

        self.assertEqual(observation["state"], "PROCESS_IDENTITY_UNKNOWN")
        self.assertIn("pid_liveness_oserror", observation["reason"])
        self.assertIn("87", observation["reason"])

    def test_process_creation_token_unavailable_fails_closed(self):
        # Local fix 2: an OSError/WinError-87-style failure or a missing live
        # token must fail closed instead of crashing into a scan error.
        job_id, _, _, _ = self._job("e")

        observation = self._inspect(
            job_id,
            alive={2244: True, 17540: False},
            tokens={2244: None, 17540: None},
        )

        self.assertEqual(observation["state"], "PROCESS_IDENTITY_UNKNOWN")
        self.assertEqual(observation["reason"], "process_creation_token_unavailable:2244")

    def test_process_ownership_is_proven_by_command_line_when_no_token_recorded(self):
        # Local fix 1: a legacy v2 sidecar records no start token, so ownership
        # must be proven by the Job-specific command line. A mismatch keeps the
        # slot blocked; a match proves the live Worker.
        job_id = "cli-" + "e" * 32
        record_overrides = {"process_start_token": None}
        self._job("e", record_overrides=record_overrides)
        job_dir = self.jobs / job_id
        matcher = f"opencode run --job {job_dir}".replace("\\", "/")

        mismatched = self._inspect(
            job_id,
            alive={2244: True, 17540: False},
            tokens={2244: "windows:live-token"},
            commands={2244: "opencode run --job cli-unrelated-job"},
        )
        self.assertEqual(mismatched["state"], "PROCESS_IDENTITY_UNKNOWN")
        self.assertEqual(mismatched["reason"], "process_ownership_unverified:2244")

        matched = self._inspect(
            job_id,
            alive={2244: True, 17540: False},
            tokens={2244: "windows:live-token"},
            commands={2244: matcher},
        )
        self.assertEqual(matched["state"], "ACTIVE_VERIFIED")

    # ------------------------- fix 3: ready-artifact promotion (2c9a29f)
    def test_promotes_identity_matched_ready_artifact_without_new_dispatch(self):
        target, _ = self._ready_artifact()

        with patch.object(cli.subprocess, "Popen") as popen:
            result = self._promote(artifact_path=target)

        self.assertIsNotNone(result)
        self.assertEqual(result["recovered_from"], "identity_matched_ready_artifact")
        self.assertTrue(result["recovered_existing"])
        self.assertTrue(result["artifact_receipt"])
        self.assertEqual(popen.call_count, 0, "no duplicate Worker may be dispatched")

    def test_refuses_to_promote_when_ready_marker_identity_mismatches(self):
        target, _ = self._ready_artifact(model_id="another-model")

        with patch.object(cli.subprocess, "Popen") as popen:
            result = self._promote(artifact_path=target)

        self.assertIsNone(result)
        self.assertEqual(popen.call_count, 0)

    def test_refuses_to_promote_while_a_live_worker_owns_the_artifact(self):
        target, _ = self._ready_artifact()
        record_path = self.jobs / ("cli-" + "f" * 32) / "job.json"
        record_path.parent.mkdir(parents=True)
        record_path.write_text(
            json.dumps(
                {
                    "job_id": "cli-" + "f" * 32,
                    "role": "translator",
                    "model_id": "iceman-contributor-free",
                    "input_signature": "input-old",
                    "state": "running",
                }
            ),
            encoding="utf-8",
        )

        with patch.object(cli, "inspect_cli_job_lifecycle", return_value={"state": "ACTIVE_VERIFIED"}), \
             patch.object(cli.subprocess, "Popen") as popen:
            result = self._promote(artifact_path=target)

        self.assertIsNone(result)
        self.assertEqual(popen.call_count, 0)


if __name__ == "__main__":
    unittest.main()