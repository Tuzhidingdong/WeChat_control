"""Unified Worker Dispatch, State Machine, and Recovery/Reconciliation Engine.

Provides general-purpose lifecycle management for OpenCode CLI Workers across
all accounts, articles, chunks, and models without chunk-specific hardcoding.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from dataclasses import dataclass
from pathlib import Path
from typing import Any


# Canonical Dispatch / Submission Stages
STAGE_PREPARED = "PREPARED"
STAGE_SUBMITTING = "SUBMITTING"
STAGE_SUBMITTED = "SUBMITTED"
STAGE_REJECTED_BEFORE_SUBMISSION = "REJECTED_BEFORE_SUBMISSION"
STAGE_COMPLETED = "COMPLETED"
STAGE_FAILED = "FAILED"
STAGE_UNKNOWN = "UNKNOWN"

# Canonical Reconciliation Actions
ACTION_RESUME_JOB = "RESUME_JOB"
ACTION_RETRY_NEW_ATTEMPT = "RETRY_NEW_ATTEMPT"
ACTION_BLOCK_UNKNOWN = "BLOCK_UNKNOWN"

_PRE_SUBMISSION_ERROR_MARKERS = (
    "blocked by the Dispatch free-model whitelist",
    "not in the authorized",
    "OpenCode CLI was not found on PATH",
    "Required restricted Worker Agent is missing",
    "PRE_SUBMISSION_REJECTED",
)


def new_attempt_id() -> str:
    """Generate a unique per-attempt identifier."""
    return f"att-{uuid.uuid4().hex[:16]}"


@dataclass(frozen=True)
class ReconciliationDecision:
    action: str  # ACTION_RESUME_JOB | ACTION_RETRY_NEW_ATTEMPT | ACTION_BLOCK_UNKNOWN
    reason: str
    job_id: str | None = None
    reconciled_state: str | None = None
    submission_stage: str = STAGE_UNKNOWN
    evidence: str = ""


def is_proven_pre_submission_error(error_text: str | None) -> bool:
    """Return True if error_text is a known pre-submission rejection marker."""
    if not error_text:
        return False
    lowered = error_text.casefold()
    return any(marker.casefold() in lowered for marker in _PRE_SUBMISSION_ERROR_MARKERS)


def _scan_local_cli_jobs_with_status(
    project_root: Path,
    *,
    worker_slot: str | None = None,
    input_signature: str | None = None,
    model_id: str | None = None,
) -> tuple[list[dict[str, Any]], bool]:
    """Scan local OpenCode CLI job records matching the given filters, returning (matches, scan_ok)."""
    cli_jobs_dir = project_root / "data" / "runtime" / "opencode" / "cli_jobs"
    if not cli_jobs_dir.is_dir():
        return [], False
    try:
        record_paths = sorted(cli_jobs_dir.glob("*/job.json"))
    except OSError:
        return [], False
    matches: list[dict[str, Any]] = []
    scan_ok = True
    for record_path in record_paths:
        try:
            data = json.loads(record_path.read_text(encoding="utf-8", errors="replace"))
        except Exception:
            scan_ok = False
            continue
        if not isinstance(data, dict):
            scan_ok = False
            continue
        if worker_slot and data.get("worker_slot") != worker_slot:
            continue
        if input_signature and data.get("input_signature") != input_signature:
            continue
        if model_id and data.get("model_id") != model_id:
            continue
        matches.append(data)
    return matches, scan_ok


def _scan_local_cli_jobs(
    project_root: Path,
    *,
    worker_slot: str | None = None,
    input_signature: str | None = None,
    model_id: str | None = None,
) -> list[dict[str, Any]]:
    """Scan local OpenCode CLI job records matching the given filters."""
    matches, _ = _scan_local_cli_jobs_with_status(
        project_root,
        worker_slot=worker_slot,
        input_signature=input_signature,
        model_id=model_id,
    )
    return matches


def _scan_diagnostics_pre_submission(
    diagnostics_dir: Path | None,
    *,
    model_id: str | None = None,
) -> tuple[bool, str]:
    """Check if local diagnostics prove all recorded attempts failed before submission."""
    if diagnostics_dir is None or not diagnostics_dir.is_dir():
        return False, ""
    attempt_files = sorted(diagnostics_dir.glob("attempt_*.json"))
    if not attempt_files:
        return False, ""
    saw_pre_submission = False
    for path in attempt_files:
        try:
            data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        if model_id and data.get("model_id") and data.get("model_id") != model_id:
            continue
        if data.get("job_id"):
            # A job_id was created in diagnostics; cannot treat as pure pre-submission.
            return False, ""
        err = str(data.get("remote_error") or data.get("error") or "")
        if data.get("submission_stage") == STAGE_REJECTED_BEFORE_SUBMISSION or is_proven_pre_submission_error(err):
            saw_pre_submission = True
        else:
            return False, ""
    if saw_pre_submission:
        return True, f"diagnostics_pre_submission_verified ({len(attempt_files)} attempt(s))"
    return False, ""


def reconcile_chunk_intent(
    *,
    record: dict[str, Any],
    project_root: str | Path,
    worker_slot: str,
    diagnostics_dir: Path | None = None,
    client: Any = None,
) -> ReconciliationDecision:
    """Reconcile an active or interrupted chunk intent without chunk-specific hardcoding.

    Handles:
    1. Records with a persisted `job_id` (SUBMITTED) -> check job status, resume or retry.
    2. Records without a `job_id` -> check proven pre-submission flags, local CLI job
       records, and local diagnostics. Fail closed (`ACTION_BLOCK_UNKNOWN`) if ambiguous.
    """
    root = Path(project_root)
    job_id = record.get("job_id")
    model_id = record.get("model_id")
    input_sig = record.get("attempt_input_sha") or record.get("input_sha256")
    err_msg = str(record.get("remote_error") or record.get("last_exception") or "")

    # Case 1: Persisted job_id exists (SUBMITTED)
    if job_id:
        job_dir = root / "data" / "runtime" / "opencode" / "cli_jobs" / str(job_id)
        remote_state = None
        if client is not None and hasattr(client, "job_status"):
            try:
                status_info = client.job_status(job_id=job_id, raw_root=str(root))
                if isinstance(status_info, dict):
                    remote_state = status_info.get("state") or status_info.get("terminal_state")
            except Exception:
                remote_state = None

        try:
            job_data = json.loads((job_dir / "job.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            job_data = {}
        if _valid_ready_worker_artifact(job_data, expected_job_id=str(job_id)):
            return ReconciliationDecision(
                action=ACTION_RESUME_JOB,
                reason="MATCHING_WORKER_ARTIFACT_READY",
                job_id=str(job_id),
                reconciled_state=remote_state or "outcome_unknown",
                submission_stage=STAGE_SUBMITTED,
                evidence=f"job {job_id} has a ready artifact matching role/model/input signature and content SHA-256",
            )

        no_out = reconcile_dead_no_output_attempt(job_dir=job_dir)
        if no_out.get("reconciled"):
            return ReconciliationDecision(
                action=ACTION_RETRY_NEW_ATTEMPT,
                reason="DEAD_PID_READONLY_NO_TEXT_OUTPUT",
                job_id=str(job_id),
                reconciled_state="interrupted",
                submission_stage=STAGE_FAILED,
                evidence=f"job {job_id} and its Supervisor/CLI child are absent; {no_out.get('tool_count')} completed read/glob calls, 0 text",
            )

        # Production CLI adapter is responsible for verified process-tree stop.
        if client is not None and callable(getattr(client, "cancel_worker", None)):
            try:
                stopped = client.cancel_worker(job_id=str(job_id), raw_root=str(root))
            except Exception as exc:
                return ReconciliationDecision(
                    action=ACTION_BLOCK_UNKNOWN,
                    reason="WORKER_TERMINATION_FAILED",
                    job_id=str(job_id),
                    reconciled_state=remote_state or "outcome_unknown",
                    submission_stage=STAGE_UNKNOWN,
                    evidence=f"job {job_id} cancellation raised {type(exc).__name__}: {str(exc)[:240]}",
                )
            if isinstance(stopped, dict) and (
                stopped.get("artifact_ready") or stopped.get("result_recovered") or stopped.get("state") == "completed"
            ):
                return ReconciliationDecision(
                    action=ACTION_RESUME_JOB,
                    reason="WORKER_RESULT_RECOVERED_BEFORE_TERMINATION",
                    job_id=str(job_id),
                    reconciled_state=stopped.get("state") or remote_state or "outcome_unknown",
                    submission_stage=STAGE_SUBMITTED,
                    evidence=f"job {job_id} yielded a matching ready result; no replacement dispatched",
                )
            if isinstance(stopped, dict) and stopped.get("terminated") is True and stopped.get("state") == "interrupted":
                return ReconciliationDecision(
                    action=ACTION_RETRY_NEW_ATTEMPT,
                    reason="WORKER_PROCESS_TREE_STOPPED",
                    job_id=str(job_id),
                    reconciled_state="interrupted",
                    submission_stage=STAGE_FAILED,
                    evidence=f"job {job_id} Supervisor and CLI process tree confirmed stopped",
                )
            detail = stopped.get("error") if isinstance(stopped, dict) else "cancellation returned no verifiable status"
            return ReconciliationDecision(
                action=ACTION_BLOCK_UNKNOWN,
                reason="WORKER_PROCESS_OWNERSHIP_OR_TERMINATION_UNCONFIRMED",
                job_id=str(job_id),
                reconciled_state=(stopped.get("state") if isinstance(stopped, dict) else None) or remote_state or "outcome_unknown",
                submission_stage=STAGE_UNKNOWN,
                evidence=str(detail)[:400],
            )

        # Test/dummy clients have no process-control interface.
        if remote_state in ("failed", "interrupted", "cancelled"):
            return ReconciliationDecision(
                action=ACTION_RETRY_NEW_ATTEMPT,
                reason="REMOTE_JOB_TERMINAL_FAILED",
                job_id=str(job_id),
                reconciled_state=remote_state,
                submission_stage=STAGE_FAILED,
                evidence=f"job {job_id} terminal state={remote_state}",
            )
        return ReconciliationDecision(
            action=ACTION_RESUME_JOB,
            reason="PERSISTED_JOB_ID",
            job_id=str(job_id),
            reconciled_state=remote_state,
            submission_stage=STAGE_SUBMITTED,
            evidence=f"resuming persisted job_id={job_id}",
        )

    # Case 2: No job_id in manifest. Check proven pre-submission rejection.
    if (
        record.get("submission_stage") == STAGE_REJECTED_BEFORE_SUBMISSION
        or record.get("error_category") == "PRE_SUBMISSION_REJECTED"
        or record.get("process_started") is False
        or is_proven_pre_submission_error(err_msg)
    ):
        return ReconciliationDecision(
            action=ACTION_RETRY_NEW_ATTEMPT,
            reason="PROVEN_PRE_SUBMISSION_REJECTION",
            submission_stage=STAGE_REJECTED_BEFORE_SUBMISSION,
            evidence=err_msg[:200] or "explicit pre-submission flag",
        )

    # Case 3: Reconcile against local CLI job records.
    cli_matches, cli_scan_ok = _scan_local_cli_jobs_with_status(
        root,
        worker_slot=worker_slot,
        input_signature=input_sig,
        model_id=model_id,
    )
    if cli_matches:
        latest = cli_matches[-1]
        matched_job_id = latest.get("job_id")
        matched_state = latest.get("state")
        if matched_job_id and matched_state in ("starting", "running", "completed"):
            return ReconciliationDecision(
                action=ACTION_RESUME_JOB,
                reason="RECONCILED_LOCAL_CLI_JOB",
                job_id=matched_job_id,
                reconciled_state=matched_state,
                submission_stage=STAGE_SUBMITTED,
                evidence=f"matched local cli_job {matched_job_id} (state={matched_state})",
            )
        if matched_state in ("failed", "interrupted", "cancelled"):
            return ReconciliationDecision(
                action=ACTION_RETRY_NEW_ATTEMPT,
                reason="RECONCILED_FAILED_CLI_JOB",
                job_id=matched_job_id,
                reconciled_state=matched_state,
                submission_stage=STAGE_FAILED,
                evidence=f"matched terminal local cli_job {matched_job_id} (state={matched_state})",
            )

    # Case 4: Reconcile against local diagnostics logs (e.g. legacy outcome_unknown).
    diag_ok, diag_evidence = _scan_diagnostics_pre_submission(diagnostics_dir, model_id=model_id)
    if diag_ok:
        return ReconciliationDecision(
            action=ACTION_RETRY_NEW_ATTEMPT,
            reason="RECONCILED_PRE_SUBMISSION_FROM_LOGS",
            submission_stage=STAGE_REJECTED_BEFORE_SUBMISSION,
            evidence=diag_evidence,
        )

    # Case 4.5: Legacy outcome_unknown/starting with no job_id, verified readable cli_jobs scan
    # returning 0 matching records, and no live process evidence.
    if (
        record.get("state") in ("outcome_unknown", "starting")
        and not record.get("job_id")
        and cli_scan_ok
        and not cli_matches
        and not record.get("pid")
        and not record.get("process_started")
    ):
        return ReconciliationDecision(
            action=ACTION_RETRY_NEW_ATTEMPT,
            reason="LEGACY_UNKNOWN_NO_CLI_JOB_RECORD",
            submission_stage=STAGE_REJECTED_BEFORE_SUBMISSION,
            evidence="verified readable cli_jobs scan found 0 matching records and no process evidence",
        )

    # Case 5: Ambiguous UNKNOWN intent — fail closed.
    return ReconciliationDecision(
        action=ACTION_BLOCK_UNKNOWN,
        reason="UNRESOLVED_UNKNOWN_INTENT",
        submission_stage=STAGE_UNKNOWN,
        evidence="no job_id, no local cli_job record, and no pre-submission proof",
    )



def _valid_ready_worker_artifact(job_data: dict[str, Any], *, expected_job_id: str) -> bool:
    """Verify a Worker ready marker against exact job role/model/input and staged bytes."""
    if not isinstance(job_data, dict) or str(job_data.get("job_id") or "") != expected_job_id:
        return False
    final_raw = job_data.get("artifact_path")
    role, model_id, input_signature = job_data.get("role"), job_data.get("model_id"), job_data.get("input_signature")
    if not final_raw or not role or not model_id or not input_signature:
        return False
    try:
        final = Path(str(final_raw))
        staging = final.with_name(final.name + ".worker.tmp")
        ready_path = final.with_name(final.name + ".worker.ready.json")
        marker = json.loads(ready_path.read_text(encoding="utf-8"))
        data = staging.read_bytes()
        data.decode("utf-8")
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return False
    return bool(
        isinstance(marker, dict)
        and marker.get("protocol") == "wechat-worker-artifact-v1"
        and marker.get("schema_version") == 1
        and marker.get("ready") is True
        and marker.get("role") == role
        and marker.get("model_id") == model_id
        and marker.get("input_signature") == input_signature
        and marker.get("size_bytes") == len(data)
        and marker.get("content_sha256") == hashlib.sha256(data).hexdigest()
        and data.strip()
    )


def _atomic_update_job_record(job_file: Path, payload: dict[str, Any]) -> None:
    temporary = job_file.with_name(f".{job_file.name}.recovery.tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(job_file)


def reconcile_dead_no_output_attempt(
    *,
    job_dir: Path,
    pid_running_fn: Any = None,
) -> dict[str, Any]:
    """Retire a no-output Job only after its Supervisor and CLI child are known absent.

    This is intentionally read/verify-first. A live or unidentifiable process,
    a valid ready artifact, or any text result keeps the Job unresolved.
    """
    job_file = job_dir / "job.json"
    events_file = job_dir / "events.jsonl"
    if not job_file.is_file() or not events_file.is_file():
        return {"reconciled": False, "state": "outcome_unknown", "reason": "missing_job_or_events"}
    try:
        job_data = json.loads(job_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"reconciled": False, "state": "outcome_unknown", "reason": "corrupt_job_json"}
    if not isinstance(job_data, dict):
        return {"reconciled": False, "state": "outcome_unknown", "reason": "invalid_job_record"}
    # A completed Job is never a zero-output retry candidate. Its result may
    # still be recoverable from result_path or the persisted event/session data.
    if job_data.get("state") == "completed":
        return {"reconciled": False, "state": "completed", "reason": "completed_job_must_be_recovered"}
    result_path = job_data.get("result_path")
    if result_path:
        try:
            if Path(str(result_path)).is_file() and Path(str(result_path)).stat().st_size > 0:
                return {"reconciled": False, "state": "outcome_unknown", "reason": "persisted_result_path_exists"}
        except OSError:
            return {"reconciled": False, "state": "outcome_unknown", "reason": "result_path_unreadable"}
    job_id = str(job_data.get("job_id") or job_dir.name)
    if job_id != job_dir.name:
        return {"reconciled": False, "state": "outcome_unknown", "reason": "job_id_directory_mismatch"}
    if _valid_ready_worker_artifact(job_data, expected_job_id=job_id):
        return {"reconciled": False, "state": "outcome_unknown", "reason": "valid_ready_artifact"}

    art_path = job_data.get("artifact_path")
    if art_path:
        final = Path(str(art_path))
        if any(final.with_name(final.name + suffix).exists() for suffix in (
            ".worker.tmp", ".worker.ready.json", ".worker_result.json"
        )):
            return {"reconciled": False, "state": "outcome_unknown", "reason": "artifact_handoff_exists"}

    if pid_running_fn is None:
        try:
            from scripts.opencode_cli_runner import _pid_running as pid_running_fn
        except Exception:
            return {"reconciled": False, "state": "outcome_unknown", "reason": "pid_checker_unavailable"}

    pids: set[int] = set()
    for value in (job_data.get("pid"), job_data.get("supervisor_pid")):
        try:
            pid = int(value or 0)
            if pid > 0:
                pids.add(pid)
        except (TypeError, ValueError):
            return {"reconciled": False, "state": "outcome_unknown", "reason": "invalid_job_pid"}

    sidecar = job_dir / f"{job_id}.supervisor.json"
    if sidecar.is_file():
        try:
            sup = json.loads(sidecar.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {"reconciled": False, "state": "outcome_unknown", "reason": "corrupt_supervisor_state"}
        if not isinstance(sup, dict) or str(sup.get("job_id") or "") != job_id:
            return {"reconciled": False, "state": "outcome_unknown", "reason": "supervisor_job_id_mismatch"}
        if sup.get("attempt_id") not in (None, "", job_id):
            return {"reconciled": False, "state": "outcome_unknown", "reason": "supervisor_attempt_id_mismatch"}
        for value in (sup.get("supervisor_pid"), sup.get("child_pid")):
            try:
                pid = int(value or 0)
                if pid > 0:
                    pids.add(pid)
            except (TypeError, ValueError):
                return {"reconciled": False, "state": "outcome_unknown", "reason": "invalid_supervisor_pid"}

    for pid in pids:
        try:
            if pid_running_fn(pid):
                return {"reconciled": False, "state": "outcome_unknown", "reason": f"job_process_still_running:{pid}"}
        except Exception:
            return {"reconciled": False, "state": "outcome_unknown", "reason": f"job_process_liveness_unknown:{pid}"}

    # The sidecar can be absent in legacy/interrupted starts, and the recorded
    # Supervisor may have exited while its CLI child survived. Independently
    # enumerate all command lines containing this unique Job directory.
    try:
        from scripts.opencode_cli_runner import _list_job_processes
        project_root = job_dir.parents[4]
        job_processes = _list_job_processes(project_root, job_id)
    except Exception:
        return {"reconciled": False, "state": "outcome_unknown", "reason": "job_process_scan_failed"}
    if job_processes is None:
        return {"reconciled": False, "state": "outcome_unknown", "reason": "job_process_scan_unavailable"}
    for pid in job_processes:
        try:
            if pid_running_fn(int(pid)):
                return {"reconciled": False, "state": "outcome_unknown", "reason": f"job_command_line_process_still_running:{pid}"}
        except Exception:
            return {"reconciled": False, "state": "outcome_unknown", "reason": f"job_command_line_liveness_unknown:{pid}"}

    tool_count = 0
    try:
        for raw in events_file.read_text(encoding="utf-8").splitlines():
            if not raw.strip():
                continue
            ev = json.loads(raw)
            if not isinstance(ev, dict):
                return {"reconciled": False, "state": "outcome_unknown", "reason": "invalid_event"}
            etype = ev.get("type")
            if etype == "text" and str((ev.get("part") or {}).get("text") or "").strip():
                return {"reconciled": False, "state": "outcome_unknown", "reason": "non_empty_text_present"}
            if etype == "tool_use":
                part = ev.get("part") or {}
                tool_name = str(part.get("tool") or "").lower()
                status = str((part.get("state") or {}).get("status") or "").lower()
                if tool_name not in {"read", "glob"} or status != "completed":
                    return {"reconciled": False, "state": "outcome_unknown", "reason": f"unsafe_or_incomplete_tool:{tool_name}:{status}"}
                tool_count += 1
    except (OSError, json.JSONDecodeError, TypeError, AttributeError):
        return {"reconciled": False, "state": "outcome_unknown", "reason": "corrupt_events_jsonl"}
    if tool_count == 0:
        return {"reconciled": False, "state": "outcome_unknown", "reason": "no_tool_calls_recorded"}

    finished = datetime.now(timezone.utc).isoformat()
    job_data.update({
        "state": "interrupted",
        "finished_at": finished,
        "error": "Controller restart recovery confirmed the Job process tree was already absent and no usable text result existed.",
        "recovery_status": "INTERRUPTED_CONFIRMED",
        "recovery_reason": "dead_job_no_text_output",
        "recovery_checked_at": finished,
    })
    _atomic_update_job_record(job_file, job_data)
    if sidecar.is_file():
        try:
            sup = json.loads(sidecar.read_text(encoding="utf-8"))
            sup.update({
                "remote_state": "cancelled",
                "local_state": "terminal_failure",
                "finished_at": finished,
                "updated_at": finished,
                "recovery_status": "INTERRUPTED_CONFIRMED",
                "recovery_reason": "dead_job_no_text_output",
            })
            _atomic_update_job_record(sidecar, sup)
        except (OSError, json.JSONDecodeError):
            return {"reconciled": False, "state": "outcome_unknown", "reason": "supervisor_state_finalize_failed"}

    return {
        "reconciled": True,
        "state": "interrupted",
        "reason": "dead_pid_readonly_no_text_output",
        "job_id": job_id,
        "events_path": str(events_file),
        "tool_count": tool_count,
        "reconciled_at": finished,
    }
