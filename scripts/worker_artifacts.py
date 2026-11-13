"""Verified file-drop handoff for OpenCode workers.

Workers write a staging artifact and then a ready marker. The orchestrator
validates the marker and snapshots bytes atomically; remote Job state remains
independent and is never inferred from the existence of a file.
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

PROTOCOL = "wechat-worker-artifact-v1"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def worker_artifact_paths(final_path: str | Path) -> dict[str, Path]:
    final = Path(final_path)
    return {
        "staging": final.with_name(final.name + ".worker.tmp"),
        "ready": final.with_name(final.name + ".worker.ready.json"),
        "receipt": final.with_name(final.name + ".worker_result.json"),
    }


def worker_artifact_instruction(
    *, role: str, model_id: str, input_signature: str, final_path: str | Path
) -> str:
    paths = worker_artifact_paths(final_path)
    marker = {
        "protocol": PROTOCOL,
        "schema_version": 1,
        "ready": True,
        "role": role,
        "model_id": model_id,
        "input_signature": input_signature,
    }
    return (
        "WORKER FILE DELIVERY PROTOCOL (mandatory):\n"
        f"1. Write the complete output only to: {paths['staging'].resolve()}\n"
        "2. Only after the entire staging file has been written, write this exact JSON object "
        f"to: {paths['ready'].resolve()}\n"
        + json.dumps(marker, ensure_ascii=False, indent=2)
        + "\n3. Do not write or modify the final output path. The Python supervisor snapshots "
          "the staging file atomically after validating this marker.\n"
          "4. Do not claim the remote job is complete; the supervisor tracks that separately."
    )


def consume_worker_artifact(
    final_path: str | Path,
    *,
    role: str,
    model_id: str,
    input_signature: str,
    job_id: str | None,
    remote_job_state: str | None,
    session_id: str | None = None,
) -> dict[str, Any] | None:
    """Validate a worker-ready marker and atomically snapshot its staged file."""
    final = Path(final_path)
    paths = worker_artifact_paths(final)
    if not paths["ready"].is_file() or not paths["staging"].is_file():
        return None
    try:
        marker = json.loads(paths["ready"].read_text(encoding="utf-8"))
        data = paths["staging"].read_bytes()
        data.decode("utf-8")
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    expected = {
        "protocol": PROTOCOL,
        "schema_version": 1,
        "ready": True,
        "role": role,
        "model_id": model_id,
        "input_signature": input_signature,
    }
    if any(marker.get(key) != value for key, value in expected.items()) or not data.strip():
        return None

    final.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{final.name}.", suffix=".snapshot.tmp", dir=str(final.parent))
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, final)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise

    receipt = {
        **expected,
        "artifact_state": (
            "ARTIFACT_READY_CONFIRMED" if remote_job_state == "completed"
            else "ARTIFACT_READY_UNCONFIRMED"
        ),
        "remote_job_state": remote_job_state or "UNKNOWN",
        "job_id": job_id,
        "session_id": session_id,
        "output_path": str(final.resolve()),
        "output_sha256": _sha256(data),
        "size_bytes": len(data),
        "snapshot_at": datetime.now().astimezone().isoformat(),
    }
    _atomic_json(paths["receipt"], receipt)
    return receipt


def worker_artifact_is_usable(
    receipt: dict[str, Any] | None,
    *,
    content_valid: bool,
    output_sha256: str | None,
    remote_job_state: str | None,
) -> bool:
    """Accept content only with a verified receipt; remote terminal state is independent."""
    return bool(
        isinstance(receipt, dict)
        and receipt.get("protocol") == PROTOCOL
        and receipt.get("artifact_state") in {
            "ARTIFACT_READY_CONFIRMED", "ARTIFACT_READY_UNCONFIRMED"
        }
        and receipt.get("output_sha256")
        and receipt.get("output_sha256") == output_sha256
        and content_valid
        and remote_job_state not in {"failed", "interrupted"}
    )


def append_pending_worker_job(project_root: str | Path, record: dict[str, Any]) -> None:
    """Append an unresolved remote job event for a later controller reconciliation."""
    path = Path(project_root) / "data" / "runtime" / "opencode" / "pending_worker_jobs.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "event": "ARTIFACT_READY_UNCONFIRMED",
        "timestamp": datetime.now().astimezone().isoformat(),
        **record,
    }
    with path.open("a", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")
        stream.flush()
        os.fsync(stream.fileno())
