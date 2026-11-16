"""Verified file-drop handoff from the OpenCode CLI to the Python Controller.

The CLI returns a complete assistant response. Python writes the staging file
and ready marker atomically, validates the protocol and snapshots the output.
The remote process state remains independent from artifact validity.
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
    """Tell the read-only CLI Worker how its final response will be persisted."""
    paths = worker_artifact_paths(final_path)
    return (
        "WORKER RESULT HANDOFF PROTOCOL (mandatory):\n"
        f"- Role: {role}\n"
        f"- Selected model: {model_id}\n"
        f"- Input signature: {input_signature}\n"
        f"- Python Controller will persist your complete final response to staging file: {paths['staging'].resolve()}\n"
        f"- Python Controller will create the ready marker: {paths['ready'].resolve()}\n"
        "- Return the entire deliverable as your final assistant response. Do not use a code fence or add a preamble.\n"
        "- Do not write, edit, patch, or create files. Do not run shell commands.\n"
        "- The Python Controller validates the output, writes the final file atomically, and records its SHA-256."
    )

def prepare_worker_artifact(
    final_path: str | Path,
    *,
    content: str,
    role: str,
    model_id: str,
    input_signature: str,
) -> dict[str, Any]:
    """Persist a completed CLI response as a staging file plus ready marker."""
    if not isinstance(content, str) or not content.strip():
        raise ValueError("Worker response is empty; refusing to prepare an artifact.")
    final = Path(final_path)
    paths = worker_artifact_paths(final)
    data = content.encode("utf-8")
    paths["staging"].parent.mkdir(parents=True, exist_ok=True)

    fd, temporary = tempfile.mkstemp(
        prefix=f".{paths['staging'].name}.", suffix=".tmp", dir=str(paths["staging"].parent)
    )
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, paths["staging"])
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise

    marker = {
        "protocol": PROTOCOL,
        "schema_version": 1,
        "ready": True,
        "role": role,
        "model_id": model_id,
        "input_signature": input_signature,
        "content_sha256": _sha256(data),
        "size_bytes": len(data),
        "prepared_at": datetime.now().astimezone().isoformat(),
    }
    _atomic_json(paths["ready"], marker)
    return marker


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
    if not isinstance(marker, dict):
        return None
    expected = {
        "protocol": PROTOCOL,
        "schema_version": 1,
        "ready": True,
        "role": role,
        "model_id": model_id,
        "input_signature": input_signature,
    }
    if (
        any(marker.get(key) != value for key, value in expected.items())
        or marker.get("content_sha256") != _sha256(data)
        or marker.get("size_bytes") != len(data)
        or not data.strip()
    ):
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
