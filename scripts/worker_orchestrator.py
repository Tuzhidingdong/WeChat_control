"""OpenCode Go Model-Governed Writer/Reviewer Orchestrator
Uses the shared live model catalogue and free-first role router.
File-Drop pattern: drafts are written directly to disk to eliminate Supervisor output tax.
Upgraded with Stage 2 -> Stage 3 Grounded Figure & Verbatim Caption Injection for Slot 1.
"""
from __future__ import annotations
import sys
import os
import json
import time
import re
import hashlib
import tempfile
from collections import Counter
from pathlib import Path
from datetime import datetime

from scripts.opencode_model_catalog import load_model_catalog
from scripts.opencode_model_router import load_model_policy, rank_models
from scripts.opencode_usage import append_usage_record
from scripts.worker_artifacts import (
    worker_artifact_paths,
    consume_worker_artifact,
    worker_artifact_instruction,
    append_pending_worker_job,
)

def count_chinese_chars(text: str) -> int:
    """Counts Chinese characters (CJK Unified Ideographs)."""
    return len(re.findall(r"[\u4e00-\u9fff]", text))

BRIDGE_DIR = os.environ.get("OPENCODE_GO_BRIDGE_DIR")
if BRIDGE_DIR:
    bridge_path = Path(BRIDGE_DIR).expanduser()
    if bridge_path.is_dir():
        sys.path.insert(0, str(bridge_path))

try:
    import opencode_go_worker_core as core
    HAS_OPENCODE = True
except ImportError:
    HAS_OPENCODE = False




_MODEL_ROUTE_CACHE: dict[str, tuple] = {}


def _load_runtime_model_routes(project_root: str):
    """Refresh once per process/project and share the same role-specific routes."""
    root = Path(project_root).resolve()
    cache_key = str(root)
    if cache_key in _MODEL_ROUTE_CACHE:
        return _MODEL_ROUTE_CACHE[cache_key]
    active_policy = root / "config" / "opencode_models_policy.json"
    example_policy = root / "config" / "opencode_models_policy.example.json"
    policy = load_model_policy(active_policy if active_policy.is_file() else example_policy)
    catalog = policy.get("catalog", {})
    if not isinstance(catalog, dict):
        catalog = {}

    def resolved(key: str, fallback: str) -> Path:
        value = Path(catalog.get(key) or fallback)
        return value if value.is_absolute() else root / value

    snapshot = load_model_catalog(
        cache_path=resolved("cache_path", "data/runtime/opencode/go_models_cost.json"),
        metadata_path=resolved("metadata_path", "data/runtime/opencode/go_models_cost.meta.json"),
        api_url=catalog.get("api_url", "https://opencode.ai/inference/go/v1/models"),
        timeout_seconds=int(catalog.get("timeout_seconds", 30)),
    )
    roles = ("translator", "writer", "reviewer", "recovery", "classification")
    routes = {role: rank_models(snapshot.models, role, policy) for role in roles}
    result = (snapshot, policy, routes)
    _MODEL_ROUTE_CACHE[cache_key] = result
    return result


def _record_model_attempt(
    project_root: str,
    role: str,
    model_id: str,
    job_id: str | None,
    state: str,
    started_at: float,
    catalog_source: str,
    candidate: dict,
    usage=None,
) -> None:
    append_usage_record(
        project_root,
        {
            "role": role,
            "model_id": model_id,
            "job_id": job_id,
            "state": state,
            "duration_seconds": round(max(0.0, time.monotonic() - started_at), 3),
            "catalog_source": catalog_source,
            "pricing_class": candidate.get("pricing_class"),
            "estimated_cost_usd": candidate.get("estimated_cost_usd"),
            "usage": usage if isinstance(usage, dict) else {},
        },
    )

TRANSLATION_PROMPT_VERSION = "academic-zh-chunk-v1"
_TRANSLATION_NUMBER_RE = re.compile(
    r"(?<![\w.])[-+]?\d+(?:,\d{3})*(?:\.\d+)?(?:[eE][+-]?\d+)?%?"
)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()

WRITER_PROMPT_VERSION = "wechat-writer-v2"


def _slot_cache_signature(
    slot_info: dict,
    paper_bundle_path: Path | None,
    full_translation_path: Path | None,
    translated_captions_path: Path | None,
    figures_cdn_map: dict[int, str] | None,
    writer_model_ids: list[str],
) -> str:
    """Fingerprint every input that can change a Writer slot's content."""
    def file_hash(path: Path | None) -> str | None:
        if path is None or not path.is_file():
            return None
        return _sha256_bytes(path.read_bytes())

    payload = {
        "prompt_version": WRITER_PROMPT_VERSION,
        "slot_info": slot_info,
        "paper_bundle_sha256": file_hash(paper_bundle_path),
        "translation_sha256": file_hash(full_translation_path),
        "captions_sha256": file_hash(translated_captions_path),
        "figures_cdn_map": figures_cdn_map or {},
        "writer_model_ids": writer_model_ids,
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str, separators=(",", ":"))
    return _sha256_bytes(encoded.encode("utf-8"))




def _atomic_write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, path)
    except Exception:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, path)
    except Exception:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def _split_translation_chunks(text: str, max_chars: int = 8000) -> list[str]:
    """Split on paragraph boundaries; split only exceptionally long paragraphs."""
    normalized = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    paragraphs = re.split(r"\n[ \t]*\n", normalized)
    chunks: list[str] = []
    buffer: list[str] = []
    buffer_len = 0

    def flush() -> None:
        nonlocal buffer, buffer_len
        if buffer:
            chunks.append("\n\n".join(buffer).strip())
            buffer = []
            buffer_len = 0

    for paragraph in paragraphs:
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        if len(paragraph) > max_chars:
            flush()
            start = 0
            while start < len(paragraph):
                end = min(start + max_chars, len(paragraph))
                if end < len(paragraph):
                    lower_bound = start + max(1, max_chars // 2)
                    sentence_cuts = [
                        paragraph.rfind(mark, lower_bound, end)
                        for mark in (". ", "? ", "! ", "。", "？", "！", "; ", "；")
                    ]
                    sentence_cut = max(sentence_cuts, default=-1)
                    if sentence_cut >= lower_bound:
                        end = sentence_cut + 1
                    else:
                        whitespace_cut = max(
                            paragraph.rfind(" ", lower_bound, end),
                            paragraph.rfind("\t", lower_bound, end),
                        )
                        if whitespace_cut >= lower_bound:
                            end = whitespace_cut + 1
                piece = paragraph[start:end]
                if piece.strip():
                    chunks.append(piece)
                start = end
            continue
        added = len(paragraph) + (2 if buffer else 0)
        if buffer and buffer_len + added > max_chars:
            flush()
        buffer.append(paragraph)
        buffer_len += len(paragraph) + (2 if len(buffer) > 1 else 0)
    flush()
    return chunks


def _translation_chunk_is_valid(source_text: str, translated_text: str) -> bool:
    if not translated_text or not re.search(r"[\u4e00-\u9fff]", translated_text):
        return False
    source_numbers = Counter(_TRANSLATION_NUMBER_RE.findall(source_text))
    translated_numbers = Counter(_TRANSLATION_NUMBER_RE.findall(translated_text))
    return translated_numbers == source_numbers


def _translate_text_asset(
    project_root: str,
    asset_name: str,
    source_text: str,
    output_dir: Path,
    model_candidates: list[dict],
    catalog_source: str,
    allow_over_limit: bool,
    timeout_seconds: int,
    previous_records: list[dict] | None = None,
) -> tuple[str, list[dict]]:
    chunks = _split_translation_chunks(source_text)
    if not chunks:
        return "", []

    progress_path = output_dir / "chunks_manifest.json"
    progress_records: list[dict] = []
    try:
        progress_payload = json.loads(progress_path.read_text(encoding="utf-8"))
        if (
            progress_payload.get("asset_name") == asset_name
            and progress_payload.get("prompt_version") == TRANSLATION_PROMPT_VERSION
        ):
            progress_records = progress_payload.get("chunks", [])
    except (OSError, json.JSONDecodeError, AttributeError):
        progress_records = []

    previous = {
        item.get("chunk_id"): item
        for item in (previous_records or [])
        if isinstance(item, dict) and item.get("chunk_id")
    }
    previous.update({
        item.get("chunk_id"): item
        for item in progress_records
        if isinstance(item, dict) and item.get("chunk_id")
    })
    new_records: list[dict] = []
    translated_parts: list[str] = []

    for index, source_chunk in enumerate(chunks, 1):
        input_sha = _sha256_bytes(source_chunk.encode("utf-8"))
        chunk_id = f"{asset_name}_{index:04d}_{input_sha[:10]}"
        output_path = output_dir / f"{chunk_id}.zh.md"
        old = previous.get(chunk_id)

        if old and old.get("input_sha256") == input_sha and output_path.is_file():
            existing_text = output_path.read_text(encoding="utf-8", errors="replace")
            output_sha = _sha256_bytes(existing_text.encode("utf-8"))
            if (
                old.get("output_sha256") == output_sha
                and _translation_chunk_is_valid(source_chunk, existing_text)
            ):
                new_records.append(old)
                translated_parts.append(existing_text.strip())
                _atomic_write_json(
                    progress_path,
                    {
                        "schema_version": 1,
                        "asset_name": asset_name,
                        "prompt_version": TRANSLATION_PROMPT_VERSION,
                        "chunks": new_records,
                    },
                )
                print(f"  [Translator] Reusing verified chunk {chunk_id}")
                continue

        last_error = "No model attempt completed."
        success_record = None
        active_resume = old if (
            old and old.get("input_sha256") == input_sha
            and old.get("state") in {"starting", "running", "outcome_unknown", "artifact_ready_unconfirmed"}
        ) else None
        if active_resume and not active_resume.get("job_id"):
            raise RuntimeError(
                f"Translation chunk {chunk_id} has an interrupted worker-start intent without a job_id. "
                "Reconcile the OpenCode bridge before dispatching another job."
            )
        if active_resume and active_resume.get("model_id") not in {x.get("model_id") for x in model_candidates}:
            raise RuntimeError(
                f"Translation chunk {chunk_id} has an in-flight job on a model no longer in the authorized route."
            )
        for attempt_index, candidate in enumerate(model_candidates, 1):
            model_id = candidate["model_id"]
            resuming_job = bool(active_resume and active_resume.get("model_id") == model_id)
            if active_resume and not resuming_job:
                continue
            attempt_started = time.monotonic()
            job_id = active_resume.get("job_id") if resuming_job else None
            terminal = {}
            artifact_paths = worker_artifact_paths(output_path)
            if not resuming_job:
                output_path.unlink(missing_ok=True)
                for artifact_path in artifact_paths.values():
                    artifact_path.unlink(missing_ok=True)
            artifact_instruction = worker_artifact_instruction(
                role="translator", model_id=model_id,
                input_signature=input_sha, final_path=output_path,
            )

            prompt = f"""[ROLE: TRANSLATOR] [TASK: COMPLETE ACADEMIC CHUNK TRANSLATION]
Translate the complete source chunk below into precise, natural Chinese academic language.

Non-negotiable rules:
- Translate every substantive sentence and paragraph. Do not summarize, shorten, omit, or add claims.
- Preserve paragraph order, headings, logical relations, uncertainty and limitations.
- Preserve all numeric values, effective digits, signs, units, variables, chemical formulae, subscripts/superscripts, equations and statistical information exactly.
- Preserve all citation markers and Figure/Table/Scheme/Equation identifiers.
- Keep technical terms consistent. Retain standard acronyms where appropriate and translate their surrounding explanation.
- If a source span is unreadable or genuinely ambiguous, mark it clearly as [原文无法辨认/需核验]; never invent replacement content.
- Output only the Chinese translation. Do not add commentary, a summary, or a preface.

Asset: {asset_name}
Chunk ID: {chunk_id}
Supervisor output: {output_path.resolve()} (do not write to this path)

{artifact_instruction}

SOURCE CHUNK BEGIN
{source_chunk}
SOURCE CHUNK END

Follow the file delivery protocol above exactly. Do not use shell commands.
"""
            try:
                if not resuming_job:
                    starting_record = {
                        "chunk_id": chunk_id, "input_sha256": input_sha,
                        "output_path": str(output_path), "model_id": model_id,
                        "attempt": attempt_index, "state": "starting",
                    }
                    _atomic_write_json(progress_path, {
                        "schema_version": 1, "asset_name": asset_name,
                        "prompt_version": TRANSLATION_PROMPT_VERSION,
                        "chunks": new_records + [starting_record],
                    })
                    start_result = core.CLIENT.start_worker(
                        raw_root=project_root,
                        role="translator",
                        task=prompt,
                        model_id=model_id,
                        worker_slot=f"translator_{asset_name}_{index}",
                        session_strategy="new",
                        allow_over_limit=allow_over_limit,
                    )
                    job_id = start_result.get("job_id")
                    if not job_id:
                        last_error = str(start_result)
                        _atomic_write_json(progress_path, {
                            "schema_version": 1, "asset_name": asset_name,
                            "prompt_version": TRANSLATION_PROMPT_VERSION,
                            "chunks": new_records + [{**starting_record, "state": "outcome_unknown"}],
                        })
                        _record_model_attempt(
                            project_root, "translator", model_id, None, "start_outcome_unknown",
                            attempt_started, catalog_source, candidate,
                        )
                        raise RuntimeError(
                            f"Translator start for chunk {chunk_id} returned no job_id; "
                            "inspect the bridge before any retry."
                        )
                    running_record = {
                        **starting_record, "job_id": job_id,
                        "session_id": start_result.get("session_id") or start_result.get("sessionId"),
                        "state": "running",
                    }
                    _atomic_write_json(progress_path, {
                        "schema_version": 1, "asset_name": asset_name,
                        "prompt_version": TRANSLATION_PROMPT_VERSION,
                        "chunks": new_records + [running_record],
                    })
                else:
                    running_record = dict(active_resume)

                deadline = time.monotonic() + timeout_seconds
                state = None
                artifact_receipt = None
                retry_delay = 1.0
                while time.monotonic() < deadline:
                    remaining = max(1, int(deadline - time.monotonic()))
                    try:
                        wait_result = core.CLIENT.wait_result(
                            job_id=job_id,
                            raw_root=project_root,
                            timeout_seconds=min(remaining, 45),
                            poll_interval=3.0,
                        )
                        state = wait_result.get("state") or wait_result.get("terminal_state")
                        retry_delay = 1.0
                    except Exception as exc:
                        state = f"OUTCOME_UNKNOWN: {type(exc).__name__}: {str(exc)[:240]}"
                        artifact_receipt = consume_worker_artifact(
                            output_path, role="translator", model_id=model_id,
                            input_signature=input_sha, job_id=job_id,
                            remote_job_state=state,
                            session_id=running_record.get("session_id"),
                        )
                        candidate_text = output_path.read_text(
                            encoding="utf-8", errors="replace"
                        ) if output_path.is_file() else ""
                        if artifact_receipt and _translation_chunk_is_valid(source_chunk, candidate_text):
                            break
                        time.sleep(min(retry_delay, max(0.0, deadline - time.monotonic())))
                        retry_delay = min(10.0, retry_delay * 2.0)
                        continue

                    artifact_receipt = consume_worker_artifact(
                        output_path, role="translator", model_id=model_id,
                        input_signature=input_sha, job_id=job_id, remote_job_state=state,
                        session_id=running_record.get("session_id"),
                    )
                    candidate_text = output_path.read_text(
                        encoding="utf-8", errors="replace"
                    ) if output_path.is_file() else ""
                    artifact_ok = bool(
                        artifact_receipt and _translation_chunk_is_valid(source_chunk, candidate_text)
                    )
                    if state in ("completed", "failed", "interrupted"):
                        terminal = {}
                        for result_attempt in range(3):
                            try:
                                terminal = core.CLIENT.job_result(job_id=job_id, raw_root=project_root)
                                break
                            except Exception:
                                if result_attempt == 2:
                                    terminal = {}
                                else:
                                    time.sleep(1.0 * (result_attempt + 1))
                        state = terminal.get("state") or terminal.get("terminal_state") or state
                        if artifact_receipt:
                            artifact_receipt = consume_worker_artifact(
                                output_path, role="translator", model_id=model_id,
                                input_signature=input_sha, job_id=job_id, remote_job_state=state,
                                session_id=running_record.get("session_id"),
                            )
                        break
                    if artifact_ok:
                        break

                translated_text = output_path.read_text(encoding="utf-8", errors="replace") if output_path.is_file() else ""
                usage = terminal.get("usage_so_far", terminal.get("usage", {}))
                artifact_ok = bool(
                    artifact_receipt and state not in ("failed", "interrupted")
                    and _translation_chunk_is_valid(source_chunk, translated_text)
                )
                if (state == "completed" or artifact_ok) and _translation_chunk_is_valid(source_chunk, translated_text):
                    output_sha = _sha256_bytes(translated_text.encode("utf-8"))
                    remote_confirmed = state == "completed"
                    if not remote_confirmed:
                        append_pending_worker_job(project_root, {
                            "role": "translator", "model_id": model_id, "job_id": job_id,
                            "session_id": running_record.get("session_id"),
                            "input_signature": input_sha, "output_path": str(output_path),
                            "receipt_path": str(artifact_paths["receipt"]),
                            "remote_job_state": state or "UNKNOWN",
                        })
                    _record_model_attempt(
                        project_root, "translator", model_id, job_id,
                        "completed" if remote_confirmed else "artifact_ready_unconfirmed",
                        attempt_started, catalog_source, candidate, usage,
                    )
                    success_record = {
                        "chunk_id": chunk_id, "input_sha256": input_sha,
                        "output_sha256": output_sha, "output_path": str(output_path),
                        "model_id": model_id, "job_id": job_id,
                        "session_id": running_record.get("session_id"),
                        "attempt": attempt_index,
                        "state": "complete" if remote_confirmed else "artifact_ready_unconfirmed",
                        "remote_job_state": state or "UNKNOWN",
                        "artifact_state": "ARTIFACT_READY_CONFIRMED" if remote_confirmed else "ARTIFACT_READY_UNCONFIRMED",
                    }
                    break

                if state not in ("completed", "failed", "interrupted"):
                    _atomic_write_json(progress_path, {
                        "schema_version": 1, "asset_name": asset_name,
                        "prompt_version": TRANSLATION_PROMPT_VERSION,
                        "chunks": new_records + [{**running_record, "state": "outcome_unknown"}],
                    })
                    raise RuntimeError(
                        f"Translation chunk {chunk_id} still has non-terminal Worker job {job_id}; "
                        "the job ID is saved and a later run must resume this exact job, not dispatch a duplicate."
                    )
                _atomic_write_json(progress_path, {
                    "schema_version": 1, "asset_name": asset_name,
                    "prompt_version": TRANSLATION_PROMPT_VERSION,
                    "chunks": new_records + [{**running_record, "state": "failed"}],
                })
                last_error = (
                    f"state={state}; output_exists={output_path.is_file()}; "
                    "translation validity/numeric-preservation check failed"
                )
                _record_model_attempt(
                    project_root, "translator", model_id, job_id,
                    f"{state or 'timeout'}_invalid_output",
                    attempt_started, catalog_source, candidate, usage,
                )
                if job_id:
                    try:
                        core.CLIENT.cancel_worker(job_id=job_id, raw_root=project_root)
                    except Exception:
                        pass
                if resuming_job:
                    active_resume = None
            except Exception as exc:
                last_error = str(exc)
                if job_id:
                    try:
                        _atomic_write_json(progress_path, {
                            "schema_version": 1, "asset_name": asset_name,
                            "prompt_version": TRANSLATION_PROMPT_VERSION,
                            "chunks": new_records + [{
                                **running_record,
                                "state": "outcome_unknown",
                            }],
                        })
                    except Exception as checkpoint_exc:
                        raise RuntimeError(
                            f"Translator job {job_id} exists but its checkpoint could not be persisted; "
                            "inspect the bridge before any retry."
                        ) from checkpoint_exc
                    _record_model_attempt(
                        project_root, "translator", model_id, job_id, "outcome_unknown",
                        attempt_started, catalog_source, candidate,
                    )
                    raise RuntimeError(
                        f"Translator job {job_id} may still be active after an exception; "
                        "resume this exact job instead of dispatching a duplicate."
                    ) from exc
                if "starting_record" in locals() and starting_record.get("chunk_id") == chunk_id:
                    _atomic_write_json(progress_path, {
                        "schema_version": 1, "asset_name": asset_name,
                        "prompt_version": TRANSLATION_PROMPT_VERSION,
                        "chunks": new_records + [{**starting_record, "state": "outcome_unknown"}],
                    })
                    _record_model_attempt(
                        project_root, "translator", model_id, None, "start_outcome_unknown",
                        attempt_started, catalog_source, candidate,
                    )
                    raise RuntimeError(
                        f"Translator dispatch for chunk {chunk_id} raised before a job_id was returned; "
                        "inspect the bridge before any retry."
                    ) from exc
                _record_model_attempt(
                    project_root, "translator", model_id, None, "exception",
                    attempt_started, catalog_source, candidate,
                )

        if success_record is None:
            raise RuntimeError(
                f"Translation chunk {chunk_id} failed across all authorized models: {last_error}"
            )
        new_records.append(success_record)
        translated_parts.append(output_path.read_text(encoding="utf-8").strip())
        _atomic_write_json(
            progress_path,
            {
                "schema_version": 1,
                "asset_name": asset_name,
                "prompt_version": TRANSLATION_PROMPT_VERSION,
                "chunks": new_records,
            },
        )

    return "\n\n".join(part for part in translated_parts if part).strip() + "\n", new_records


def run_full_translation_worker(
    project_root: str,
    paper_bundle_path: Path,
    translator_candidates: list[dict],
    reviewer_candidates: list[dict],
    catalog_source: str,
    allow_over_limit: bool = False,
    timeout_seconds: int = 600,
) -> dict:
    """Create/resume a full Chinese academic translation and require a Reviewer PASS."""
    if not HAS_OPENCODE:
        return {"success": False, "error": "opencode-go-bridge not available"}
    if not translator_candidates:
        return {"success": False, "error": "No authorized Translator model is available."}
    if not reviewer_candidates:
        return {"success": False, "error": "No authorized translation Reviewer model is available."}

    source_path = paper_bundle_path.parent / "full_text_extracted.md"
    if not source_path.is_file():
        return {"success": False, "error": f"Extracted full text is missing: {source_path}"}

    source_text = source_path.read_text(encoding="utf-8", errors="replace")
    source_sha = _sha256_bytes(source_text.encode("utf-8"))
    bundle = json.loads(paper_bundle_path.read_text(encoding="utf-8"))
    figures = sorted(
        bundle.get("figures", []),
        key=lambda item: int(item.get("fig_id", item.get("fig_num", 0))),
    )
    caption_source_parts = []
    for figure in figures:
        figure_id = int(figure.get("fig_id", figure.get("fig_num", 0)))
        allowed = figure.get("subpanels_detected", [])
        caption = " ".join((figure.get("full_caption") or "").split())
        caption_source_parts.append(
            f"FIGURE_ID: {figure_id}\n"
            f"ALLOWED_SUBPANELS: {', '.join(allowed)}\n"
            f"ORIGINAL_CAPTION:\n{caption}"
        )
    captions_source = "\n\n".join(caption_source_parts)
    caption_source_sha = _sha256_bytes(captions_source.encode("utf-8"))

    translation_dir = paper_bundle_path.parent.parent / "translation"
    sections_dir = translation_dir / "sections"
    captions_dir = translation_dir / "figure_caption_chunks"
    translation_dir.mkdir(parents=True, exist_ok=True)
    sections_dir.mkdir(parents=True, exist_ok=True)
    captions_dir.mkdir(parents=True, exist_ok=True)

    manifest_path = translation_dir / "translation_manifest.json"
    old_manifest = {}
    try:
        old_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if (
            old_manifest.get("source_sha256") != source_sha
            or old_manifest.get("caption_source_sha256") != caption_source_sha
            or old_manifest.get("prompt_version") != TRANSLATION_PROMPT_VERSION
        ):
            old_manifest = {}
    except (OSError, json.JSONDecodeError):
        old_manifest = {}

    full_translation_path = translation_dir / "full_translation.md"
    captions_source_path = translation_dir / "figure_captions_source.md"
    captions_translation_path = translation_dir / "figure_captions_zh.md"
    review_path = translation_dir / "translation_review.md"
    _atomic_write_text(captions_source_path, captions_source)

    if (
        old_manifest.get("complete") is True
        and old_manifest.get("status") == "complete"
        and old_manifest.get("review_status") == "PASS"
        and full_translation_path.is_file()
        and captions_translation_path.is_file()
        and review_path.is_file()
    ):
        body_sha = _sha256_bytes(full_translation_path.read_bytes())
        caption_sha = _sha256_bytes(captions_translation_path.read_bytes())
        cached_review = review_path.read_text(encoding="utf-8", errors="replace")
        cached_verdicts = re.findall(
            r"(?im)^\s*TRANSLATION_STATUS:\s*(PASS|FAIL)\s*$",
            cached_review,
        )
        if (
            body_sha == old_manifest.get("full_translation_sha256")
            and caption_sha == old_manifest.get("figure_captions_sha256")
            and cached_verdicts == ["PASS"]
        ):
            return {
                "success": True,
                "reused_cache": True,
                "model": old_manifest.get("review_model"),
                "job_id": old_manifest.get("review_job_id"),
                "full_translation_path": str(full_translation_path),
                "figure_captions_path": str(captions_translation_path),
                "manifest_path": str(manifest_path),
                "review_path": str(review_path),
                "body_chunks": len(old_manifest.get("body_chunks", [])),
                "caption_chunks": len(old_manifest.get("caption_chunks", [])),
                "usage": {},
            }

    manifest = {
        "schema_version": 1,
        "paper_bundle": str(paper_bundle_path),
        "source_path": str(source_path),
        "source_sha256": source_sha,
        "caption_source_sha256": caption_source_sha,
        "prompt_version": TRANSLATION_PROMPT_VERSION,
        "catalog_source": catalog_source,
        "status": "in_progress",
        "body_chunks": [],
        "caption_chunks": [],
        "review_status": "pending",
    }
    _atomic_write_json(manifest_path, manifest)

    translated_body, body_records = _translate_text_asset(
        project_root=project_root,
        asset_name="body",
        source_text=source_text,
        output_dir=sections_dir,
        model_candidates=translator_candidates,
        catalog_source=catalog_source,
        allow_over_limit=allow_over_limit,
        timeout_seconds=timeout_seconds,
        previous_records=old_manifest.get("body_chunks", []),
    )
    manifest["body_chunks"] = body_records
    _atomic_write_text(full_translation_path, translated_body)
    _atomic_write_json(manifest_path, manifest)

    if captions_source.strip():
        translated_captions, caption_records = _translate_text_asset(
            project_root=project_root,
            asset_name="figure_captions",
            source_text=captions_source,
            output_dir=captions_dir,
            model_candidates=translator_candidates,
            catalog_source=catalog_source,
            allow_over_limit=allow_over_limit,
            timeout_seconds=timeout_seconds,
            previous_records=old_manifest.get("caption_chunks", []),
        )
    else:
        translated_captions, caption_records = "", []
    _atomic_write_text(captions_translation_path, translated_captions)
    manifest["caption_chunks"] = caption_records
    manifest["full_translation_sha256"] = _sha256_bytes(
        translated_body.encode("utf-8")
    )
    manifest["figure_captions_sha256"] = _sha256_bytes(
        translated_captions.encode("utf-8")
    )
    _atomic_write_json(manifest_path, manifest)

    review_path.unlink(missing_ok=True)
    review_prompt = f"""[ROLE: REVIEWER] [TASK: ACADEMIC TRANSLATION QUALITY GATE]
Read and compare these files using read_file:
- Complete extracted source paper: {source_path.resolve()}
- Complete Chinese body translation: {full_translation_path.resolve()}
- Original figure-caption source: {captions_source_path.resolve()}
- Chinese figure-caption translation: {captions_translation_path.resolve()}

Audit:
1. Every substantive source section and paragraph is represented in the Chinese translation, in the same order. It is a translation, not a summary.
2. Scientific concepts, mechanisms, methods, causal statements, uncertainty and limitations are faithfully translated.
3. All numeric values, units, chemical formulae, variables, equations, citations and Figure/Table/Scheme identifiers are preserved.
4. Every FIGURE_ID and every ALLOWED_SUBPANELS inventory is retained; captions must not omit, reorder or invent panels.
5. No unsupported statements are added. Unreadable source content is marked for verification rather than invented.

At the very top of the report output exactly one verdict:
TRANSLATION_STATUS: PASS
or
TRANSLATION_STATUS: FAIL

A PASS is allowed only when the complete files have been read and no material omission or factual mistranslation is found. Add concise, actionable findings after the verdict.

Write the report directly to:
{review_path.resolve()}
Do not run shell commands.
"""
    review_job_path = translation_dir / "translation_review_job.json"
    review_input_signature = _sha256_bytes(json.dumps({
        "prompt_version": TRANSLATION_PROMPT_VERSION,
        "source_sha256": source_sha,
        "caption_source_sha256": caption_source_sha,
        "full_translation_sha256": _sha256_bytes(full_translation_path.read_bytes()),
        "figure_captions_sha256": _sha256_bytes(captions_translation_path.read_bytes()),
        "reviewer_models": [item["model_id"] for item in reviewer_candidates],
    }, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8"))
    saved_review_job = {}
    if review_job_path.is_file():
        try:
            saved_review_job = json.loads(review_job_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            raise RuntimeError(f"Unreadable translation Reviewer job checkpoint: {review_job_path}")
    completed_review_reusable = False
    if saved_review_job.get("state") == "completed" and saved_review_job.get("input_signature") == review_input_signature:
        if (review_path.is_file()
                and saved_review_job.get("output_sha256") == _sha256_bytes(review_path.read_bytes())):
            cached_text = review_path.read_text(encoding="utf-8", errors="replace")
            cached_verdicts = re.findall(
                r"(?im)^\s*TRANSLATION_STATUS:\s*(PASS|FAIL)\s*$", cached_text
            )
            if cached_verdicts == ["PASS"]:
                manifest["review_status"] = "PASS"
                manifest["review_model"] = saved_review_job.get("model_id")
                manifest["review_job_id"] = saved_review_job.get("job_id")
                manifest["review_path"] = str(review_path)
                manifest["status"] = "complete"
                manifest["complete"] = True
                _atomic_write_json(manifest_path, manifest)
                completed_review_reusable = True
            elif cached_verdicts == ["FAIL"]:
                manifest["review_status"] = "FAIL"
                manifest["status"] = "failed"
                manifest["complete"] = False
                manifest["review_error"] = "Previously completed Reviewer job returned TRANSLATION_STATUS: FAIL."
                _atomic_write_json(manifest_path, manifest)
                return {"success": False, "error": manifest["review_error"], "manifest_path": str(manifest_path)}
        else:
            saved_review_job = {}
    if completed_review_reusable:
        return {
            "success": True,
            "reused_cache": True,
            "model": manifest.get("review_model"),
            "job_id": manifest.get("review_job_id"),
            "full_translation_path": str(full_translation_path),
            "figure_captions_path": str(captions_translation_path),
            "manifest_path": str(manifest_path),
            "review_path": str(review_path),
            "body_chunks": len(body_records),
            "caption_chunks": len(caption_records),
            "usage": {},
        }

    active_review_job = saved_review_job if saved_review_job.get("state") in {"starting", "running", "outcome_unknown"} else None
    if active_review_job:
        if active_review_job.get("input_signature") != review_input_signature:
            raise RuntimeError("An in-flight translation Reviewer job has stale inputs; reconcile it before starting another.")
        if active_review_job and not active_review_job.get("job_id"):
            raise RuntimeError("Translation Reviewer dispatch is ambiguous: STARTING checkpoint has no job_id.")
        if active_review_job.get("model_id") not in {item["model_id"] for item in reviewer_candidates}:
            raise RuntimeError("In-flight translation Reviewer job is no longer in the authorized model route.")
    last_error = ""
    pending_review_job = active_review_job
    for attempt_index, candidate in enumerate(reviewer_candidates, 1):
        model_id = candidate["model_id"]
        resuming_review_job = bool(pending_review_job and pending_review_job.get("model_id") == model_id)
        if pending_review_job and not resuming_review_job:
            continue
        attempt_started = time.monotonic()
        job_id = pending_review_job.get("job_id") if resuming_review_job else None
        if not resuming_review_job:
            review_path.unlink(missing_ok=True)
        try:
            if not resuming_review_job:
                _atomic_write_json(review_job_path, {
                    "state": "starting", "input_signature": review_input_signature,
                    "model_id": model_id, "started_at": datetime.now().astimezone().isoformat(),
                })
                start_result = core.CLIENT.start_worker(
                    raw_root=project_root,
                    role="reviewer",
                    task=review_prompt,
                    model_id=model_id,
                    worker_slot="paper_translation_review",
                    session_strategy="new",
                    allow_over_limit=allow_over_limit,
                )
                job_id = start_result.get("job_id")
                review_session_id = start_result.get("session_id") or start_result.get("sessionId")
                if not job_id:
                    last_error = str(start_result)
                    _atomic_write_json(review_job_path, {
                        "state": "outcome_unknown", "input_signature": review_input_signature,
                        "model_id": model_id, "error": last_error,
                    })
                    _record_model_attempt(
                        project_root, "reviewer", model_id, None, "start_outcome_unknown",
                        attempt_started, catalog_source, candidate,
                    )
                    raise RuntimeError(
                        "Translation Reviewer start returned no job_id; inspect the bridge before any retry."
                    )
                _atomic_write_json(review_job_path, {
                    "state": "running", "input_signature": review_input_signature,
                    "model_id": model_id, "job_id": job_id,
                    "session_id": review_session_id,
                    "started_at": datetime.now().astimezone().isoformat(),
                })
            else:
                review_session_id = active_review_job.get("session_id")
                print(f"[Research Engine] Resuming translation Reviewer job {job_id}.")

            deadline = time.monotonic() + timeout_seconds
            state = None
            terminal = {}
            retry_delay = 1.0
            while time.monotonic() < deadline:
                try:
                    wait_result = core.CLIENT.wait_result(
                        job_id=job_id,
                        raw_root=project_root,
                        timeout_seconds=min(max(1, int(deadline - time.monotonic())), 45),
                        poll_interval=3.0,
                    )
                    state = wait_result.get("state") or wait_result.get("terminal_state")
                    retry_delay = 1.0
                except Exception as exc:
                    state = f"OUTCOME_UNKNOWN: {type(exc).__name__}: {str(exc)[:240]}"
                    time.sleep(min(retry_delay, max(0.0, deadline - time.monotonic())))
                    retry_delay = min(10.0, retry_delay * 2.0)
                    continue
                if state in ("completed", "failed", "interrupted"):
                    for result_attempt in range(3):
                        try:
                            terminal = core.CLIENT.job_result(job_id=job_id, raw_root=project_root)
                            break
                        except Exception:
                            if result_attempt == 2:
                                terminal = {}
                            else:
                                time.sleep(1.0 * (result_attempt + 1))
                    state = terminal.get("state") or terminal.get("terminal_state") or state
                    break

            report_text = (
                review_path.read_text(encoding="utf-8", errors="replace")
                if review_path.is_file()
                else ""
            )
            verdicts = re.findall(
                r"(?im)^\s*TRANSLATION_STATUS:\s*(PASS|FAIL)\s*$",
                report_text,
            )
            usage = terminal.get("usage_so_far", terminal.get("usage", {}))
            if state == "completed" and verdicts == ["PASS"]:
                _atomic_write_json(review_job_path, {
                    "state": "completed", "input_signature": review_input_signature,
                    "model_id": model_id, "job_id": job_id,
                    "output_sha256": _sha256_bytes(review_path.read_bytes()),
                })
                _record_model_attempt(
                    project_root, "reviewer", model_id, job_id, "translation_pass",
                    attempt_started, catalog_source, candidate, usage,
                )
                manifest["review_status"] = "PASS"
                manifest["review_model"] = model_id
                manifest["review_job_id"] = job_id
                manifest["review_path"] = str(review_path)
                manifest["status"] = "complete"
                manifest["complete"] = True
                _atomic_write_json(manifest_path, manifest)
                return {
                    "success": True,
                    "model": model_id,
                    "job_id": job_id,
                    "full_translation_path": str(full_translation_path),
                    "figure_captions_path": str(captions_translation_path),
                    "manifest_path": str(manifest_path),
                    "review_path": str(review_path),
                    "body_chunks": len(body_records),
                    "caption_chunks": len(caption_records),
                    "usage": usage,
                }

            if state not in ("completed", "failed", "interrupted"):
                _atomic_write_json(review_job_path, {
                    "state": "outcome_unknown", "input_signature": review_input_signature,
                    "model_id": model_id, "job_id": job_id,
                })
                raise RuntimeError(
                    f"Translation Reviewer job {job_id} is not terminal; a later run must resume this exact job."
                )
            _atomic_write_json(review_job_path, {
                "state": "completed" if state == "completed" else "failed",
                "input_signature": review_input_signature,
                "model_id": model_id, "job_id": job_id,
                "output_sha256": _sha256_bytes(review_path.read_bytes()) if review_path.is_file() else None,
            })
            last_error = (
                f"Reviewer state={state}; verdicts={verdicts or 'missing or malformed'}"
            )
            _record_model_attempt(
                project_root, "reviewer", model_id, job_id, "translation_review_failed",
                attempt_started, catalog_source, candidate, usage,
            )
            pending_review_job = None
            if verdicts == ["FAIL"]:
                break
        except Exception as exc:
            last_error = str(exc)
            if job_id:
                _atomic_write_json(review_job_path, {
                    "state": "outcome_unknown", "input_signature": review_input_signature,
                    "model_id": model_id, "job_id": job_id, "error": last_error,
                })
                _record_model_attempt(
                    project_root, "reviewer", model_id, job_id, "translation_review_exception",
                    attempt_started, catalog_source, candidate,
                )
                raise RuntimeError(
                    f"Translation Reviewer job {job_id} may still be active; preserve it and resume/reconcile the same job."
                ) from exc
            _atomic_write_json(review_job_path, {
                "state": "outcome_unknown", "input_signature": review_input_signature,
                "model_id": model_id, "error": last_error,
            })
            _record_model_attempt(
                project_root, "reviewer", model_id, None, "translation_review_start_outcome_unknown",
                attempt_started, catalog_source, candidate,
            )
            raise RuntimeError(
                "Translation Reviewer dispatch raised before returning a job_id; inspect the bridge before any retry."
            ) from exc

    manifest["review_status"] = "FAIL"
    manifest["status"] = "failed"
    manifest["complete"] = False
    manifest["review_error"] = last_error
    _atomic_write_json(manifest_path, manifest)
    return {"success": False, "error": last_error, "manifest_path": str(manifest_path)}


def run_free_writer_worker(
    project_root: str,
    slot_info: dict,
    output_file: Path,
    preferred_model: str | None = None,
    paper_bundle_path: Path | None = None,
    figures_cdn_map: dict[int, str] | None = None,
    full_translation_path: Path | None = None,
    translated_captions_path: Path | None = None,
    timeout_seconds: int = 360,
    model_candidates: list[dict] | None = None,
    catalog_source: str = "unknown",
    allow_over_limit: bool = False,
    resume_signature: str | None = None,
) -> dict:
    """Dispatch or resume a Writer job using a durable per-slot job record."""
    if not HAS_OPENCODE:
        return {"success": False, "error": "opencode-go-bridge not available"}
    try:
        if model_candidates is None:
            snapshot, policy, routes = _load_runtime_model_routes(project_root)
            model_candidates = routes.get("writer", [])
            catalog_source = snapshot.source
            allow_over_limit = bool(policy.get("allow_over_limit", False))
    except Exception as exc:
        return {"success": False, "error": f"OpenCode model governance failed: {exc}"}
    if not model_candidates:
        return {"success": False, "error": "No authorized Writer model is available."}
    candidate_map = {item["model_id"]: item for item in model_candidates}
    job_state_path = output_file.with_name(output_file.name + ".job.json")
    saved_job = {}
    if job_state_path.is_file():
        try:
            saved_job = json.loads(job_state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            raise RuntimeError(f"Unreadable Writer job checkpoint: {job_state_path}")
    if (saved_job.get("state") == "completed"
            and saved_job.get("input_signature") == resume_signature
            and output_file.is_file()
            and saved_job.get("output_sha256") == _sha256_bytes(output_file.read_bytes())):
        text_value = output_file.read_text(encoding="utf-8", errors="ignore")
        if count_chinese_chars(text_value) >= (1500 if slot_info.get("slot_type", "header") == "header" else 1000) and "# " in text_value:
            return {
                "success": True, "job_id": saved_job.get("job_id"),
                "model": saved_job.get("model_id"), "terminal_state": "completed",
                "output_file": str(output_file), "usage": {}, "reused_job": True,
            }
    active_job = saved_job if saved_job.get("state") in {
        "starting", "running", "outcome_unknown", "artifact_ready_unconfirmed"
    } else None
    if active_job:
        if active_job.get("input_signature") != resume_signature:
            raise RuntimeError(
                f"Writer slot {slot_info.get('slot')} has an in-flight job for different inputs; "
                "reconcile/cancel that exact job before changing the slot."
            )
        if active_job and not active_job.get("job_id"):
            raise RuntimeError(
                f"Writer slot {slot_info.get('slot')} has a dispatch intent but no job_id; "
                "inspect the OpenCode bridge before starting another job."
            )
        if active_job.get("model_id") not in candidate_map:
            raise RuntimeError("An in-flight Writer job uses a model outside the current authorized route.")

    slot_num = slot_info.get("slot", 1)
    if slot_num == 1 and paper_bundle_path:
        if (
            full_translation_path is None
            or not full_translation_path.is_file()
            or translated_captions_path is None
            or not translated_captions_path.is_file()
        ):
            return {
                "success": False,
                "error": "A QC-passed full translation and figure-caption translation are mandatory for academic deep-read writing.",
            }
    slot_type = slot_info.get("slot_type", "header")
    topic = slot_info.get("topic_name", "")
    micro_tags = slot_info.get("micro_tags", {})
    min_chars = 1500 if slot_type == "header" else 1000
    writer_artifact_paths = worker_artifact_paths(output_file)

    stage2_grounding_block = ""
    if slot_num == 1 and paper_bundle_path and paper_bundle_path.exists():
        bundle = json.loads(paper_bundle_path.read_text(encoding="utf-8"))
        meta = bundle.get("meta", {})
        figs = sorted(bundle.get("figures", []), key=lambda x: int(x["fig_id"]))
        fig_lines = []
        for f in figs:
            fid = int(f["fig_id"])
            cdn_u = (figures_cdn_map or {}).get(fid, f"{{{{FIG{fid}_URL}}}}")
            subs = f.get("subpanels_detected", [])
            en_cap = " ".join(f.get("full_caption", "").split())
            fig_lines.append(
                f"  - 图 {fid} (Allowed subpanels ONLY: {subs})\n"
                f"    CDN URL: {cdn_u}\n"
                f"    Original English Caption (source evidence; use the Reviewer-approved Chinese translation from the separate caption file):\n"
                f"    \"{en_cap}\""
            )
        stage2_grounding_block = (
            f"\nMANDATORY STAGE 2 & STAGE 3 GROUND-TRUTH LITERATURE REQUIREMENTS (SLOT 1):\n"
            f"- Source Paper Title: {meta.get('title')}\n"
            f"- Journal & Year: {meta.get('journal')} ({meta.get('year')})\n"
            f"- DOI: {meta.get('doi')}\n"
            f"- Authors: {', '.join(meta.get('authors', []))}\n"
            f"- Institutions: {', '.join(meta.get('institutions', []))}\n"
            f"- STRICT NATIVE FIGURE ORDER & 1:1 CAPTION TRANSLATION INVARIANT:\n"
            f"  You MUST embed ALL {len(figs)} figures in strict ascending order (图 1 -> 图 {len(figs)}) using `![图 X ｜ 中文标题。a，...；b，...](CDN_URL)`.\n"
            f"  Every single subpanel letter in Allowed subpanels MUST match the Reviewer-approved Chinese caption in the separate figure-caption translation file without omission or invention. "
            f"Use the corresponding already-translated caption text from the translation package; do not improvise or omit tail subpanels. "
            f"Do NOT stack untranslated English sentences in the caption. NEVER invent subpanel letters beyond the allowed list, NEVER swap chemical elements or characterization techniques between subpanels, and NEVER omit tail subpanels:\n"
            + "\n".join(fig_lines) + "\n\n"
            f"COMPLETE CHINESE ACADEMIC TRANSLATION (read the whole file using read_file before drafting):\n"
            f"{full_translation_path.resolve() if full_translation_path else '[MISSING TRANSLATION — DO NOT WRITE]'}\n"
            f"COMPLETE CHINESE FIGURE-CAPTION TRANSLATION (use the matching FIGURE_ID and ALLOWED_SUBPANELS entries):\n"
            f"{translated_captions_path.resolve() if translated_captions_path else '[MISSING CAPTION TRANSLATION]'}\n"
            f"The translation package has already passed deterministic checks and Reviewer semantic review. "
            f"Do not substitute a partial source excerpt or re-create missing translation text.\n"
        )

    prompt = f"""[ROLE: WRITER] [FILE-DROP MANDATE]
ZERO-SHELL INVARIANT:
You are strictly PROHIBITED from running any bash, shell, terminal, or system commands (such as cat, ls, python, etc.). All background information is provided above. You only need to author the article and save the deliverable using write_file.

You are an authoritative science & technology editor writing for the WeChat Official Account.
Topic: {topic} ({slot_type.upper()})
Planned collection pillar id: {slot_info.get("collection_pillar_id", "literature_manuscript" if slot_num == 1 else "scientific_agents")}
Use this exact collection pillar id in the generated metadata; do not invent or infer a different id.
Domain: {micro_tags.get('domain', '')}
Angle: {micro_tags.get('angle', '')}
Headline Syntax: {micro_tags.get('headline_syntax', '')}
Sentiment: {micro_tags.get('sentiment_archetype', '')}
{stage2_grounding_block}
Write a comprehensive, professional Chinese WeChat article in Markdown format.
CRITICAL WORD COUNT INVARIANT:
- This is a {slot_type.upper()} article.
- Absolute minimum boundary: strictly >= {min_chars} Chinese characters.
- Required target length: write at least {2200 if slot_type == 'header' else 1350} Chinese characters (主篇建议 2000-3000 字，次篇建议 1350-1800 字). Elaborate thoroughly on theoretical models, mathematical formulas, engineering implementation, and experimental details to ensure word count safely exceeds {min_chars}.
- Total Chinese character count MUST strictly exceed {min_chars} characters (严格字数红线：主篇 >= 1500字，次篇 >= 1000字，绝不得偷工减料或简写).

Collection routing metadata (mandatory, machine-readable, not reader-visible):
- Add exactly one HTML comment near the top: <!-- COLLECTION_PILLAR_ID: <id> -->
- Valid ids: scientific_agents, computational_chemistry, multiscale_simulation, scientific_ml, research_data, literature_manuscript, industrial_rd.

Formatting Requirements:
1. Top column tag: `🏷️ 专栏：【文献精读】` (for Slot 1) or `🏷️ 专栏：【科技要闻】`/`🏷️ 专栏：【基金指南】`/`🏷️ 专栏：【计算实战】`/`🏷️ 专栏：【前沿视野】` (for secondary slots).
2. Top-level # Title: Strictly use attractive scholar/journal syntax `[知名学者/团队] [最新/发表] [顶刊简称]：[纯中文核心机理与突破]`. Title must be 100% natural, complete, fluent Chinese (keep only standard chemical formulas, elements, or acronyms like DFT, XRD, CCSD(T)), and strictly between 28 and 54 characters in length so it fits WeChat's title limit naturally without any truncation.
3. An engaging blockquote `> ...` introduction / digest summarizing core insights in natural Chinese.
4. Structured sections with natural academic `## ` headers (e.g. `## 1. 科学背景与核心问题`, `## 2. 材料合成与微观形貌表征`, `## 3. 原位表征与反应机理揭示`, `## 4. 总结与展望`). Do NOT leak any internal workflow jargon such as '深度直译' or '原文摘录编译'. Write entirely in natural, authoritative Chinese prose without pasting raw English paragraphs into parentheses.
5. Use standard LaTeX formulas (`$$ ... $$` for centered equations, `$ ... $` for inline math).
6. Authentic Metadata Card (`文献信息：`, `项目信息：`, or `文件信息：`).
7. Clean human by-lines at the bottom: e.g. `撰文：林晨    审核：张斌    编辑：沈青`.

IMPORTANT: Write the entire markdown directly into the target file:
Supervisor output: {output_file.resolve()} (do not write to this path)
__WORKER_ARTIFACT_INSTRUCTION__
Follow the file delivery protocol exactly. Do NOT execute bash or shell commands.
Do NOT output large blocks of text in your reply message. Simply confirm the staging file and ready marker are saved."""

    cascade_chain = [item["model_id"] for item in model_candidates]
    last_error = ""

    pending_job = active_job
    for attempt_idx, model_id in enumerate(cascade_chain, 1):
        resuming_job = bool(pending_job and pending_job.get("model_id") == model_id)
        if pending_job and not resuming_job:
            continue
        job_id = pending_job.get("job_id") if resuming_job else None
        attempt_started = time.monotonic()
        candidate = candidate_map[model_id]
        artifact_instruction = worker_artifact_instruction(
            role="writer", model_id=model_id,
            input_signature=resume_signature or "", final_path=output_file,
        )
        task_prompt = prompt.replace("__WORKER_ARTIFACT_INSTRUCTION__", artifact_instruction)
        worker_session_id = active_job.get("session_id") if resuming_job else None
        try:
            if not resuming_job:
                output_file.unlink(missing_ok=True)
                for artifact_path in writer_artifact_paths.values():
                    artifact_path.unlink(missing_ok=True)
                _atomic_write_json(job_state_path, {
                    "state": "starting", "input_signature": resume_signature,
                    "model_id": model_id, "slot": slot_num, "started_at": datetime.now().astimezone().isoformat(),
                })
                print(f"  [Worker Writer Attempt {attempt_idx}/{len(cascade_chain)}] Trying {candidate.get('pricing_class', 'catalog')} model '{model_id}' for Slot {slot_num}...")
                start_res = core.CLIENT.start_worker(
                    raw_root=project_root,
                    role="writer",
                    task=task_prompt,
                    model_id=model_id,
                    worker_slot=f"writer_slot_{slot_num}",
                    session_strategy="new",
                    allow_over_limit=allow_over_limit,
                )
                job_id = start_res.get("job_id")
                worker_session_id = start_res.get("session_id") or start_res.get("sessionId")
                if not job_id:
                    last_error = str(start_res)
                    _atomic_write_json(job_state_path, {
                        "state": "outcome_unknown", "input_signature": resume_signature,
                        "model_id": model_id, "slot": slot_num, "error": last_error,
                    })
                    _record_model_attempt(
                        project_root, "writer", model_id, None, "start_outcome_unknown",
                        attempt_started, catalog_source, candidate,
                    )
                    raise RuntimeError(
                        f"Writer start for Slot {slot_num} returned no job_id; inspect the bridge before any retry."
                    )
                _atomic_write_json(job_state_path, {
                    "state": "running", "input_signature": resume_signature,
                    "model_id": model_id, "slot": slot_num, "job_id": job_id,
                    "session_id": worker_session_id,
                    "started_at": datetime.now().astimezone().isoformat(),
                })
            else:
                print(f"  [Worker Writer RESUME] Reattaching to existing job {job_id} for Slot {slot_num}.")

            deadline = time.monotonic() + timeout_seconds
            term_res = {}
            st = None
            artifact_receipt = None
            retry_delay = 1.0
            while time.monotonic() < deadline:
                remaining = max(1, int(deadline - time.monotonic()))
                chunk_wait = min(remaining, 45)
                try:
                    wait_info = core.CLIENT.wait_result(
                        job_id=job_id, raw_root=project_root,
                        timeout_seconds=chunk_wait, poll_interval=3.0,
                    )
                    st = wait_info.get("state") or wait_info.get("terminal_state")
                    retry_delay = 1.0
                except Exception as exc:
                    st = f"OUTCOME_UNKNOWN: {type(exc).__name__}: {str(exc)[:240]}"
                    artifact_receipt = consume_worker_artifact(
                        output_file, role="writer", model_id=model_id,
                        input_signature=resume_signature or "", job_id=job_id,
                        remote_job_state=st, session_id=worker_session_id,
                    )
                    file_text = output_file.read_text(encoding="utf-8", errors="ignore") if output_file.exists() else ""
                    cn_count = count_chinese_chars(file_text)
                    file_ok = output_file.exists() and cn_count >= min_chars and ("# " in file_text)
                    if artifact_receipt and file_ok:
                        break
                    time.sleep(min(retry_delay, max(0.0, deadline - time.monotonic())))
                    retry_delay = min(10.0, retry_delay * 2.0)
                    continue

                artifact_receipt = consume_worker_artifact(
                    output_file, role="writer", model_id=model_id,
                    input_signature=resume_signature or "", job_id=job_id,
                    remote_job_state=st, session_id=worker_session_id,
                )
                file_text = output_file.read_text(encoding="utf-8", errors="ignore") if output_file.exists() else ""
                cn_count = count_chinese_chars(file_text)
                file_ok = output_file.exists() and cn_count >= min_chars and ("# " in file_text)
                if st in ("completed", "failed", "interrupted"):
                    term_res = {}
                    for result_attempt in range(3):
                        try:
                            term_res = core.CLIENT.job_result(job_id=job_id, raw_root=project_root)
                            break
                        except Exception:
                            if result_attempt == 2:
                                term_res = {}
                            else:
                                time.sleep(1.0 * (result_attempt + 1))
                    st = term_res.get("state") or term_res.get("terminal_state") or st
                    if artifact_receipt:
                        artifact_receipt = consume_worker_artifact(
                            output_file, role="writer", model_id=model_id,
                            input_signature=resume_signature or "", job_id=job_id,
                            remote_job_state=st, session_id=worker_session_id,
                        )
                    break
                if artifact_receipt and file_ok:
                    break

            file_text = output_file.read_text(encoding="utf-8", errors="ignore") if output_file.exists() else ""
            cn_count = count_chinese_chars(file_text)
            file_ok = output_file.exists() and cn_count >= min_chars and ("# " in file_text)
            if artifact_receipt and file_ok and st not in ("failed", "interrupted") and st != "completed":
                _atomic_write_json(job_state_path, {
                    "state": "artifact_ready_unconfirmed",
                    "remote_job_state": st or "UNKNOWN",
                    "input_signature": resume_signature,
                    "model_id": model_id, "slot": slot_num, "job_id": job_id,
                    "session_id": worker_session_id,
                    "artifact_receipt": artifact_receipt,
                })
                append_pending_worker_job(project_root, {
                    "role": "writer", "model_id": model_id,
                    "job_id": job_id, "session_id": worker_session_id,
                    "input_signature": resume_signature,
                    "output_path": str(output_file),
                    "receipt_path": str(writer_artifact_paths["receipt"]),
                    "remote_job_state": st or "UNKNOWN",
                })
                _record_model_attempt(
                    project_root, "writer", model_id, job_id,
                    "artifact_ready_unconfirmed", attempt_started,
                    catalog_source, candidate,
                )
                return {
                    "success": True, "job_id": job_id, "model": model_id,
                    "terminal_state": st or "running",
                    "artifact_state": "ARTIFACT_READY_UNCONFIRMED",
                    "output_file": str(output_file), "usage": {},
                }
            if st == "completed" and file_ok:
                usage = term_res.get("usage_so_far", term_res.get("usage", {}))
                _record_model_attempt(project_root, "writer", model_id, job_id, "completed", attempt_started, catalog_source, candidate, usage)
                print(f"  [Worker Writer SUCCESS] Article authored by {model_id} ({output_file.stat().st_size} bytes, {cn_count} Chinese chars)!")
                _atomic_write_json(job_state_path, {
                    "state": "completed", "input_signature": resume_signature,
                    "model_id": model_id, "slot": slot_num, "job_id": job_id,
                    "output_sha256": _sha256_bytes(output_file.read_bytes()),
                })
                return {
                    "success": True,
                    "job_id": job_id,
                    "model": model_id,
                    "terminal_state": "completed",
                    "output_file": str(output_file),
                    "usage": term_res.get("usage_so_far", term_res.get("usage", {}))
                }
            else:
                last_error = f"State: {st}, file_exists: {output_file.exists()}, size: {output_file.stat().st_size if output_file.exists() else 0}"
                _record_model_attempt(project_root, "writer", model_id, job_id, str(st or "timeout"), attempt_started, catalog_source, candidate, term_res.get("usage_so_far", term_res.get("usage", {})))
                if st not in ("failed", "interrupted", "completed"):
                    _atomic_write_json(job_state_path, {
                        "state": "outcome_unknown", "input_signature": resume_signature,
                        "model_id": model_id, "slot": slot_num, "job_id": job_id,
                        "error": last_error,
                    })
                    return {"success": False, "error": f"Writer job {job_id} did not reach a terminal state; resume this exact job instead of dispatching a duplicate."}
                _atomic_write_json(job_state_path, {
                    "state": "failed", "input_signature": resume_signature,
                    "model_id": model_id, "slot": slot_num, "job_id": job_id,
                    "error": last_error,
                })
                pending_job = None
        except Exception as e:
            last_error = str(e)
            print(f"    [Worker Writer Exception with {model_id}]: {e}")
            if job_id:
                _atomic_write_json(job_state_path, {
                    "state": "outcome_unknown", "input_signature": resume_signature,
                    "model_id": model_id, "slot": slot_num, "job_id": job_id,
                    "error": last_error,
                })
                _record_model_attempt(project_root, "writer", model_id, job_id, "outcome_unknown", attempt_started, catalog_source, candidate)
                return {"success": False, "error": f"Writer job {job_id} may still be active; resume this exact job instead of dispatching a duplicate."}
            _atomic_write_json(job_state_path, {
                "state": "outcome_unknown", "input_signature": resume_signature,
                "model_id": model_id, "slot": slot_num, "error": last_error,
            })
            _record_model_attempt(project_root, "writer", model_id, None, "start_outcome_unknown", attempt_started, catalog_source, candidate)
            raise RuntimeError(
                f"Writer dispatch for Slot {slot_num} raised before returning a job_id; inspect the bridge before any retry."
            ) from e

    return {"success": False, "error": f"All authorized Writer models exhausted. Last error: {last_error}"}

def run_free_reviewer_worker(
    project_root: str,
    run_dir: Path,
    preferred_model: str | None = None,
    timeout_seconds: int = 240,
    model_candidates: list[dict] | None = None,
    catalog_source: str = "unknown",
    allow_over_limit: bool = False,
    resume_signature: str | None = None,
) -> dict:
    """Dispatch or resume a Reviewer job using a durable report/job record."""
    if not HAS_OPENCODE:
        return {"success": False, "error": "opencode-go-bridge not available"}
    try:
        if model_candidates is None:
            snapshot, policy, routes = _load_runtime_model_routes(project_root)
            model_candidates = routes.get("reviewer", [])
            catalog_source = snapshot.source
            allow_over_limit = bool(policy.get("allow_over_limit", False))
    except Exception as exc:
        return {"success": False, "error": f"OpenCode model governance failed: {exc}"}
    if not model_candidates:
        return {"success": False, "error": "No authorized Reviewer model is available."}
    candidate_map = {item["model_id"]: item for item in model_candidates}

    report_file = run_dir / "review_report.md"
    job_state_path = run_dir / "review_report.md.job.json"
    saved_job = {}
    if job_state_path.is_file():
        try:
            saved_job = json.loads(job_state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            raise RuntimeError(f"Unreadable Reviewer job checkpoint: {job_state_path}")
    active_job = saved_job if saved_job.get("state") in {"starting", "running", "outcome_unknown", "completed"} else None
    if active_job and active_job.get("state") == "completed" and active_job.get("input_signature") != resume_signature:
        # A terminal job for old inputs cannot still be running; it is safe to
        # perform a new review against the changed article set.
        active_job = None
    if active_job:
        if active_job.get("input_signature") != resume_signature:
            raise RuntimeError("An in-flight Reviewer job belongs to different article inputs; reconcile it before retrying.")
        if active_job and not active_job.get("job_id"):
            raise RuntimeError("Reviewer dispatch outcome is unknown because its in-flight job record has no job_id.")
        if active_job.get("model_id") not in {item["model_id"] for item in model_candidates}:
            raise RuntimeError("An in-flight Reviewer job uses a model outside the current authorized route.")
        if active_job.get("state") == "completed" and not report_file.is_file():
            # The job is known terminal; a missing report can be regenerated safely.
            active_job = None
        elif active_job.get("state") == "completed" and report_file.is_file():
            if active_job.get("output_sha256") != _sha256_bytes(report_file.read_bytes()):
                raise RuntimeError("Completed Reviewer report hash differs from its job checkpoint; refusing to reuse or overwrite it silently.")
            return {
                "success": True, "job_id": active_job.get("job_id"),
                "model": active_job.get("model_id"), "terminal_state": "completed",
                "report_file": str(report_file), "usage": {}, "reused_job": True,
            }
    if not active_job:
        try:
            report_file.unlink(missing_ok=True)
        except OSError as exc:
            return {"success": False, "error": f"Cannot remove stale Reviewer report: {exc}"}

    prompt = f"""[ROLE: REVIEWER] [THOROUGHNESS: VERY THOROUGH] [FILE-DROP MANDATE]
ZERO-SHELL INVARIANT:
Do NOT execute any bash, shell, terminal, or system commands. Use file tools (read_file / write_file) directly.

Inspect all slot markdown files in {run_dir.resolve()} (slot1.md, slot2.md, slot3.md, slot4.md).
Perform an exhaustive editorial, safety, and compliance audit across 4 mandatory dimensions:

1. 微信内容安全与合规词审查 (CONTENT SAFETY & COMPLIANCE)
2. 事实忠实度与严防虚构编造 (GROUNDING & ZERO-HALLUCINATION):
   - 核验 slot1.md 是否严格按 图 1 .. 图 N 顺序嵌入全部原图，且图注子图编号（a, b, c...）与原图注 100% 吻合，无任何虚构子图或元素错配。
3. 严格字数红线审查 (WORD COUNT COMPLIANCE):
   - slot1.md >= 1500 中文字符；slot2.md, slot3.md, slot4.md >= 1000 中文字符。
4. 微信排版与格式完整性审查 (TYPOGRAPHY & FORMATTING):
   - 图注必须遵循 `图 X ｜ 标题` 规范，严禁未替换占位符。

At the very top of your report, output:
AUDIT_STATUS: PASS
or
AUDIT_STATUS: FAIL

Drop your structured inspection report directly into:
{report_file.resolve()}
Do NOT execute shell commands."""

    cascade_chain = [item["model_id"] for item in model_candidates]
    last_error = ""

    pending_job = active_job
    for attempt_idx, model_id in enumerate(cascade_chain, 1):
        resuming_job = bool(pending_job and pending_job.get("model_id") == model_id)
        if pending_job and not resuming_job:
            continue
        job_id = pending_job.get("job_id") if resuming_job else None
        attempt_started = time.monotonic()
        candidate = candidate_map[model_id]
        try:
            if not resuming_job:
                _atomic_write_json(job_state_path, {
                    "state": "starting", "input_signature": resume_signature,
                    "model_id": model_id, "started_at": datetime.now().astimezone().isoformat(),
                })
                start_res = core.CLIENT.start_worker(
                    raw_root=project_root,
                    role="reviewer",
                    task=prompt,
                    model_id=model_id,
                    worker_slot="lead_reviewer",
                    session_strategy="new",
                    allow_over_limit=allow_over_limit,
                )
"""OpenCode Go Model-Governed Writer/Reviewer Orchestrator
Uses the shared live model catalogue and free-first role router.
File-Drop pattern: drafts are written directly to disk to eliminate Supervisor output tax.
Upgraded with Stage 2 -> Stage 3 Grounded Figure & Verbatim Caption Injection for Slot 1.
"""
from __future__ import annotations
import sys
import os
import json
import time
import re
import hashlib
import tempfile
from collections import Counter
from pathlib import Path
from datetime import datetime

from scripts.opencode_model_catalog import load_model_catalog
from scripts.opencode_model_router import load_model_policy, rank_models
from scripts.opencode_usage import append_usage_record
from scripts.worker_artifacts import (
    worker_artifact_paths,
    consume_worker_artifact,
    worker_artifact_instruction,
    append_pending_worker_job,
)

def count_chinese_chars(text: str) -> int:
    """Counts Chinese characters (CJK Unified Ideographs)."""
    return len(re.findall(r"[\u4e00-\u9fff]", text))

BRIDGE_DIR = os.environ.get("OPENCODE_GO_BRIDGE_DIR")
if BRIDGE_DIR:
    bridge_path = Path(BRIDGE_DIR).expanduser()
    if bridge_path.is_dir():
        sys.path.insert(0, str(bridge_path))

try:
    import opencode_go_worker_core as core
    HAS_OPENCODE = True
except ImportError:
    HAS_OPENCODE = False




_MODEL_ROUTE_CACHE: dict[str, tuple] = {}


def _load_runtime_model_routes(project_root: str):
    """Refresh once per process/project and share the same role-specific routes."""
    root = Path(project_root).resolve()
    cache_key = str(root)
    if cache_key in _MODEL_ROUTE_CACHE:
        return _MODEL_ROUTE_CACHE[cache_key]
    active_policy = root / "config" / "opencode_models_policy.json"
    example_policy = root / "config" / "opencode_models_policy.example.json"
    policy = load_model_policy(active_policy if active_policy.is_file() else example_policy)
    catalog = policy.get("catalog", {})
    if not isinstance(catalog, dict):
        catalog = {}

    def resolved(key: str, fallback: str) -> Path:
        value = Path(catalog.get(key) or fallback)
        return value if value.is_absolute() else root / value

    snapshot = load_model_catalog(
        cache_path=resolved("cache_path", "data/runtime/opencode/go_models_cost.json"),
        metadata_path=resolved("metadata_path", "data/runtime/opencode/go_models_cost.meta.json"),
        api_url=catalog.get("api_url", "https://opencode.ai/inference/go/v1/models"),
        timeout_seconds=int(catalog.get("timeout_seconds", 30)),
    )
    roles = ("translator", "writer", "reviewer", "recovery", "classification")
    routes = {role: rank_models(snapshot.models, role, policy) for role in roles}
    result = (snapshot, policy, routes)
    _MODEL_ROUTE_CACHE[cache_key] = result
    return result


def _record_model_attempt(
    project_root: str,
    role: str,
    model_id: str,
    job_id: str | None,
    state: str,
    started_at: float,
    catalog_source: str,
    candidate: dict,
    usage=None,
) -> None:
    append_usage_record(
        project_root,
        {
            "role": role,
            "model_id": model_id,
            "job_id": job_id,
            "state": state,
            "duration_seconds": round(max(0.0, time.monotonic() - started_at), 3),
            "catalog_source": catalog_source,
            "pricing_class": candidate.get("pricing_class"),
            "estimated_cost_usd": candidate.get("estimated_cost_usd"),
            "usage": usage if isinstance(usage, dict) else {},
        },
    )

TRANSLATION_PROMPT_VERSION = "academic-zh-chunk-v1"
_TRANSLATION_NUMBER_RE = re.compile(
    r"(?<![\w.])[-+]?\d+(?:,\d{3})*(?:\.\d+)?(?:[eE][+-]?\d+)?%?"
)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()

WRITER_PROMPT_VERSION = "wechat-writer-v2"


def _slot_cache_signature(
    slot_info: dict,
    paper_bundle_path: Path | None,
    full_translation_path: Path | None,
    translated_captions_path: Path | None,
    figures_cdn_map: dict[int, str] | None,
    writer_model_ids: list[str],
) -> str:
    """Fingerprint every input that can change a Writer slot's content."""
    def file_hash(path: Path | None) -> str | None:
        if path is None or not path.is_file():
            return None
        return _sha256_bytes(path.read_bytes())

    payload = {
        "prompt_version": WRITER_PROMPT_VERSION,
        "slot_info": slot_info,
        "paper_bundle_sha256": file_hash(paper_bundle_path),
        "translation_sha256": file_hash(full_translation_path),
        "captions_sha256": file_hash(translated_captions_path),
        "figures_cdn_map": figures_cdn_map or {},
        "writer_model_ids": writer_model_ids,
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str, separators=(",", ":"))
    return _sha256_bytes(encoded.encode("utf-8"))




def _atomic_write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, path)
    except Exception:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, path)
    except Exception:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def _split_translation_chunks(text: str, max_chars: int = 8000) -> list[str]:
    """Split on paragraph boundaries; split only exceptionally long paragraphs."""
    normalized = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    paragraphs = re.split(r"\n[ \t]*\n", normalized)
    chunks: list[str] = []
    buffer: list[str] = []
    buffer_len = 0

    def flush() -> None:
        nonlocal buffer, buffer_len
        if buffer:
            chunks.append("\n\n".join(buffer).strip())
            buffer = []
            buffer_len = 0

    for paragraph in paragraphs:
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        if len(paragraph) > max_chars:
            flush()
            start = 0
            while start < len(paragraph):
                end = min(start + max_chars, len(paragraph))
                if end < len(paragraph):
                    lower_bound = start + max(1, max_chars // 2)
                    sentence_cuts = [
                        paragraph.rfind(mark, lower_bound, end)
                        for mark in (". ", "? ", "! ", "。", "？", "！", "; ", "；")
                    ]
                    sentence_cut = max(sentence_cuts, default=-1)
                    if sentence_cut >= lower_bound:
                        end = sentence_cut + 1
                    else:
                        whitespace_cut = max(
                            paragraph.rfind(" ", lower_bound, end),
                            paragraph.rfind("\t", lower_bound, end),
                        )
                        if whitespace_cut >= lower_bound:
                            end = whitespace_cut + 1
                piece = paragraph[start:end]
                if piece.strip():
                    chunks.append(piece)
                start = end
            continue
        added = len(paragraph) + (2 if buffer else 0)
        if buffer and buffer_len + added > max_chars:
            flush()
        buffer.append(paragraph)
        buffer_len += len(paragraph) + (2 if len(buffer) > 1 else 0)
    flush()
    return chunks


def _translation_chunk_is_valid(source_text: str, translated_text: str) -> bool:
    if not translated_text or not re.search(r"[\u4e00-\u9fff]", translated_text):
        return False
    source_numbers = Counter(_TRANSLATION_NUMBER_RE.findall(source_text))
    translated_numbers = Counter(_TRANSLATION_NUMBER_RE.findall(translated_text))
    return translated_numbers == source_numbers


def _translate_text_asset(
    project_root: str,
    asset_name: str,
    source_text: str,
    output_dir: Path,
    model_candidates: list[dict],
    catalog_source: str,
    allow_over_limit: bool,
    timeout_seconds: int,
    previous_records: list[dict] | None = None,
) -> tuple[str, list[dict]]:
    chunks = _split_translation_chunks(source_text)
    if not chunks:
        return "", []

    progress_path = output_dir / "chunks_manifest.json"
    progress_records: list[dict] = []
    try:
        progress_payload = json.loads(progress_path.read_text(encoding="utf-8"))
        if (
            progress_payload.get("asset_name") == asset_name
            and progress_payload.get("prompt_version") == TRANSLATION_PROMPT_VERSION
        ):
            progress_records = progress_payload.get("chunks", [])
    except (OSError, json.JSONDecodeError, AttributeError):
        progress_records = []

    previous = {
        item.get("chunk_id"): item
        for item in (previous_records or [])
        if isinstance(item, dict) and item.get("chunk_id")
    }
    previous.update({
        item.get("chunk_id"): item
        for item in progress_records
        if isinstance(item, dict) and item.get("chunk_id")
    })
    new_records: list[dict] = []
    translated_parts: list[str] = []

    for index, source_chunk in enumerate(chunks, 1):
        input_sha = _sha256_bytes(source_chunk.encode("utf-8"))
        chunk_id = f"{asset_name}_{index:04d}_{input_sha[:10]}"
        output_path = output_dir / f"{chunk_id}.zh.md"
        old = previous.get(chunk_id)

        if old and old.get("input_sha256") == input_sha and output_path.is_file():
            existing_text = output_path.read_text(encoding="utf-8", errors="replace")
            output_sha = _sha256_bytes(existing_text.encode("utf-8"))
            if (
                old.get("output_sha256") == output_sha
                and _translation_chunk_is_valid(source_chunk, existing_text)
            ):
                new_records.append(old)
                translated_parts.append(existing_text.strip())
                _atomic_write_json(
                    progress_path,
                    {
                        "schema_version": 1,
                        "asset_name": asset_name,
                        "prompt_version": TRANSLATION_PROMPT_VERSION,
                        "chunks": new_records,
                    },
                )
                print(f"  [Translator] Reusing verified chunk {chunk_id}")
                continue

        last_error = "No model attempt completed."
        success_record = None
        active_resume = old if (
            old and old.get("input_sha256") == input_sha
            and old.get("state") in {"starting", "running", "outcome_unknown", "artifact_ready_unconfirmed"}
        ) else None
        if active_resume and not active_resume.get("job_id"):
            raise RuntimeError(
                f"Translation chunk {chunk_id} has an interrupted worker-start intent without a job_id. "
                "Reconcile the OpenCode bridge before dispatching another job."
            )
        if active_resume and active_resume.get("model_id") not in {x.get("model_id") for x in model_candidates}:
            raise RuntimeError(
                f"Translation chunk {chunk_id} has an in-flight job on a model no longer in the authorized route."
            )
        for attempt_index, candidate in enumerate(model_candidates, 1):
            model_id = candidate["model_id"]
            resuming_job = bool(active_resume and active_resume.get("model_id") == model_id)
            if active_resume and not resuming_job:
                continue
            attempt_started = time.monotonic()
            job_id = active_resume.get("job_id") if resuming_job else None
            terminal = {}
            artifact_paths = worker_artifact_paths(output_path)
            if not resuming_job:
                output_path.unlink(missing_ok=True)
                for artifact_path in artifact_paths.values():
                    artifact_path.unlink(missing_ok=True)
            artifact_instruction = worker_artifact_instruction(
                role="translator", model_id=model_id,
                input_signature=input_sha, final_path=output_path,
            )

            prompt = f"""[ROLE: TRANSLATOR] [TASK: COMPLETE ACADEMIC CHUNK TRANSLATION]
Translate the complete source chunk below into precise, natural Chinese academic language.

Non-negotiable rules:
- Translate every substantive sentence and paragraph. Do not summarize, shorten, omit, or add claims.
- Preserve paragraph order, headings, logical relations, uncertainty and limitations.
- Preserve all numeric values, effective digits, signs, units, variables, chemical formulae, subscripts/superscripts, equations and statistical information exactly.
- Preserve all citation markers and Figure/Table/Scheme/Equation identifiers.
- Keep technical terms consistent. Retain standard acronyms where appropriate and translate their surrounding explanation.
- If a source span is unreadable or genuinely ambiguous, mark it clearly as [原文无法辨认/需核验]; never invent replacement content.
- Output only the Chinese translation. Do not add commentary, a summary, or a preface.

Asset: {asset_name}
Chunk ID: {chunk_id}
Supervisor output: {output_path.resolve()} (do not write to this path)

{artifact_instruction}

SOURCE CHUNK BEGIN
{source_chunk}
SOURCE CHUNK END

Follow the file delivery protocol above exactly. Do not use shell commands.
"""
            try:
                if not resuming_job:
                    starting_record = {
                        "chunk_id": chunk_id, "input_sha256": input_sha,
                        "output_path": str(output_path), "model_id": model_id,
                        "attempt": attempt_index, "state": "starting",
                    }
                    _atomic_write_json(progress_path, {
                        "schema_version": 1, "asset_name": asset_name,
                        "prompt_version": TRANSLATION_PROMPT_VERSION,
                        "chunks": new_records + [starting_record],
                    })
                    start_result = core.CLIENT.start_worker(
                        raw_root=project_root,
                        role="translator",
                        task=prompt,
                        model_id=model_id,
                        worker_slot=f"translator_{asset_name}_{index}",
                        session_strategy="new",
                        allow_over_limit=allow_over_limit,
                    )
                    job_id = start_result.get("job_id")
                    if not job_id:
                        last_error = str(start_result)
                        _atomic_write_json(progress_path, {
                            "schema_version": 1, "asset_name": asset_name,
                            "prompt_version": TRANSLATION_PROMPT_VERSION,
                            "chunks": new_records + [{**starting_record, "state": "outcome_unknown"}],
                        })
                        _record_model_attempt(
                            project_root, "translator", model_id, None, "start_outcome_unknown",
                            attempt_started, catalog_source, candidate,
                        )
                        raise RuntimeError(
                            f"Translator start for chunk {chunk_id} returned no job_id; "
                            "inspect the bridge before any retry."
                        )
                    running_record = {
                        **starting_record, "job_id": job_id,
                        "session_id": start_result.get("session_id") or start_result.get("sessionId"),
                        "state": "running",
                    }
                    _atomic_write_json(progress_path, {
                        "schema_version": 1, "asset_name": asset_name,
                        "prompt_version": TRANSLATION_PROMPT_VERSION,
                        "chunks": new_records + [running_record],
                    })
                else:
                    running_record = dict(active_resume)

                deadline = time.monotonic() + timeout_seconds
                state = None
                artifact_receipt = None
                retry_delay = 1.0
                while time.monotonic() < deadline:
                    remaining = max(1, int(deadline - time.monotonic()))
                    try:
                        wait_result = core.CLIENT.wait_result(
                            job_id=job_id,
                            raw_root=project_root,
                            timeout_seconds=min(remaining, 45),
                            poll_interval=3.0,
                        )
                        state = wait_result.get("state") or wait_result.get("terminal_state")
                        retry_delay = 1.0
                    except Exception as exc:
                        state = f"OUTCOME_UNKNOWN: {type(exc).__name__}: {str(exc)[:240]}"
                        artifact_receipt = consume_worker_artifact(
                            output_path, role="translator", model_id=model_id,
                            input_signature=input_sha, job_id=job_id,
                            remote_job_state=state,
                            session_id=running_record.get("session_id"),
                        )
                        candidate_text = output_path.read_text(
                            encoding="utf-8", errors="replace"
                        ) if output_path.is_file() else ""
                        if artifact_receipt and _translation_chunk_is_valid(source_chunk, candidate_text):
                            break
                        time.sleep(min(retry_delay, max(0.0, deadline - time.monotonic())))
                        retry_delay = min(10.0, retry_delay * 2.0)
                        continue

                    artifact_receipt = consume_worker_artifact(
                        output_path, role="translator", model_id=model_id,
                        input_signature=input_sha, job_id=job_id, remote_job_state=state,
                        session_id=running_record.get("session_id"),
                    )
                    candidate_text = output_path.read_text(
                        encoding="utf-8", errors="replace"
                    ) if output_path.is_file() else ""
                    artifact_ok = bool(
                        artifact_receipt and _translation_chunk_is_valid(source_chunk, candidate_text)
                    )
                    if state in ("completed", "failed", "interrupted"):
                        terminal = {}
                        for result_attempt in range(3):
                            try:
                                terminal = core.CLIENT.job_result(job_id=job_id, raw_root=project_root)
                                break
                            except Exception:
                                if result_attempt == 2:
                                    terminal = {}
                                else:
                                    time.sleep(1.0 * (result_attempt + 1))
                        state = terminal.get("state") or terminal.get("terminal_state") or state
                        if artifact_receipt:
                            artifact_receipt = consume_worker_artifact(
                                output_path, role="translator", model_id=model_id,
                                input_signature=input_sha, job_id=job_id, remote_job_state=state,
                                session_id=running_record.get("session_id"),
                            )
                        break
                    if artifact_ok:
                        break

                translated_text = output_path.read_text(encoding="utf-8", errors="replace") if output_path.is_file() else ""
                usage = terminal.get("usage_so_far", terminal.get("usage", {}))
                artifact_ok = bool(
                    artifact_receipt and state not in ("failed", "interrupted")
                    and _translation_chunk_is_valid(source_chunk, translated_text)
                )
                if (state == "completed" or artifact_ok) and _translation_chunk_is_valid(source_chunk, translated_text):
                    output_sha = _sha256_bytes(translated_text.encode("utf-8"))
                    remote_confirmed = state == "completed"
                    if not remote_confirmed:
                        append_pending_worker_job(project_root, {
                            "role": "translator", "model_id": model_id, "job_id": job_id,
                            "session_id": running_record.get("session_id"),
                            "input_signature": input_sha, "output_path": str(output_path),
                            "receipt_path": str(artifact_paths["receipt"]),
                            "remote_job_state": state or "UNKNOWN",
                        })
                    _record_model_attempt(
                        project_root, "translator", model_id, job_id,
                        "completed" if remote_confirmed else "artifact_ready_unconfirmed",
                        attempt_started, catalog_source, candidate, usage,
                    )
                    success_record = {
                        "chunk_id": chunk_id, "input_sha256": input_sha,
                        "output_sha256": output_sha, "output_path": str(output_path),
                        "model_id": model_id, "job_id": job_id,
                        "session_id": running_record.get("session_id"),
                        "attempt": attempt_index,
                        "state": "complete" if remote_confirmed else "artifact_ready_unconfirmed",
                        "remote_job_state": state or "UNKNOWN",
                        "artifact_state": "ARTIFACT_READY_CONFIRMED" if remote_confirmed else "ARTIFACT_READY_UNCONFIRMED",
                    }
                    break

                if state not in ("completed", "failed", "interrupted"):
                    _atomic_write_json(progress_path, {
                        "schema_version": 1, "asset_name": asset_name,
                        "prompt_version": TRANSLATION_PROMPT_VERSION,
                        "chunks": new_records + [{**running_record, "state": "outcome_unknown"}],
                    })
                    raise RuntimeError(
                        f"Translation chunk {chunk_id} still has non-terminal Worker job {job_id}; "
                        "the job ID is saved and a later run must resume this exact job, not dispatch a duplicate."
                    )
                _atomic_write_json(progress_path, {
                    "schema_version": 1, "asset_name": asset_name,
                    "prompt_version": TRANSLATION_PROMPT_VERSION,
                    "chunks": new_records + [{**running_record, "state": "failed"}],
                })
                last_error = (
                    f"state={state}; output_exists={output_path.is_file()}; "
                    "translation validity/numeric-preservation check failed"
                )
                _record_model_attempt(
                    project_root, "translator", model_id, job_id,
                    f"{state or 'timeout'}_invalid_output",
                    attempt_started, catalog_source, candidate, usage,
                )
                if job_id:
                    try:
                        core.CLIENT.cancel_worker(job_id=job_id, raw_root=project_root)
                    except Exception:
                        pass
                if resuming_job:
                    active_resume = None
            except Exception as exc:
                last_error = str(exc)
                if job_id:
                    try:
                        _atomic_write_json(progress_path, {
                            "schema_version": 1, "asset_name": asset_name,
                            "prompt_version": TRANSLATION_PROMPT_VERSION,
                            "chunks": new_records + [{
                                **running_record,
                                "state": "outcome_unknown",
                            }],
                        })
                    except Exception as checkpoint_exc:
                        raise RuntimeError(
                            f"Translator job {job_id} exists but its checkpoint could not be persisted; "
                            "inspect the bridge before any retry."
                        ) from checkpoint_exc
                    _record_model_attempt(
                        project_root, "translator", model_id, job_id, "outcome_unknown",
                        attempt_started, catalog_source, candidate,
                    )
                    raise RuntimeError(
                        f"Translator job {job_id} may still be active after an exception; "
                        "resume this exact job instead of dispatching a duplicate."
                    ) from exc
                if "starting_record" in locals() and starting_record.get("chunk_id") == chunk_id:
                    _atomic_write_json(progress_path, {
                        "schema_version": 1, "asset_name": asset_name,
                        "prompt_version": TRANSLATION_PROMPT_VERSION,
                        "chunks": new_records + [{**starting_record, "state": "outcome_unknown"}],
                    })
                    _record_model_attempt(
                        project_root, "translator", model_id, None, "start_outcome_unknown",
                        attempt_started, catalog_source, candidate,
                    )
                    raise RuntimeError(
                        f"Translator dispatch for chunk {chunk_id} raised before a job_id was returned; "
                        "inspect the bridge before any retry."
                    ) from exc
                _record_model_attempt(
                    project_root, "translator", model_id, None, "exception",
                    attempt_started, catalog_source, candidate,
                )

        if success_record is None:
            raise RuntimeError(
                f"Translation chunk {chunk_id} failed across all authorized models: {last_error}"
            )
        new_records.append(success_record)
        translated_parts.append(output_path.read_text(encoding="utf-8").strip())
        _atomic_write_json(
            progress_path,
            {
                "schema_version": 1,
                "asset_name": asset_name,
                "prompt_version": TRANSLATION_PROMPT_VERSION,
                "chunks": new_records,
            },
        )

    return "\n\n".join(part for part in translated_parts if part).strip() + "\n", new_records


def run_full_translation_worker(
    project_root: str,
    paper_bundle_path: Path,
    translator_candidates: list[dict],
    reviewer_candidates: list[dict],
    catalog_source: str,
    allow_over_limit: bool = False,
    timeout_seconds: int = 600,
) -> dict:
    """Create/resume a full Chinese academic translation and require a Reviewer PASS."""
    if not HAS_OPENCODE:
        return {"success": False, "error": "opencode-go-bridge not available"}
    if not translator_candidates:
        return {"success": False, "error": "No authorized Translator model is available."}
    if not reviewer_candidates:
        return {"success": False, "error": "No authorized translation Reviewer model is available."}

    source_path = paper_bundle_path.parent / "full_text_extracted.md"
    if not source_path.is_file():
        return {"success": False, "error": f"Extracted full text is missing: {source_path}"}

    source_text = source_path.read_text(encoding="utf-8", errors="replace")
    source_sha = _sha256_bytes(source_text.encode("utf-8"))
    bundle = json.loads(paper_bundle_path.read_text(encoding="utf-8"))
    figures = sorted(
        bundle.get("figures", []),
        key=lambda item: int(item.get("fig_id", item.get("fig_num", 0))),
    )
    caption_source_parts = []
    for figure in figures:
        figure_id = int(figure.get("fig_id", figure.get("fig_num", 0)))
        allowed = figure.get("subpanels_detected", [])
        caption = " ".join((figure.get("full_caption") or "").split())
        caption_source_parts.append(
            f"FIGURE_ID: {figure_id}\n"
            f"ALLOWED_SUBPANELS: {', '.join(allowed)}\n"
            f"ORIGINAL_CAPTION:\n{caption}"
        )
    captions_source = "\n\n".join(caption_source_parts)
    caption_source_sha = _sha256_bytes(captions_source.encode("utf-8"))

    translation_dir = paper_bundle_path.parent.parent / "translation"
    sections_dir = translation_dir / "sections"
    captions_dir = translation_dir / "figure_caption_chunks"
    translation_dir.mkdir(parents=True, exist_ok=True)
    sections_dir.mkdir(parents=True, exist_ok=True)
    captions_dir.mkdir(parents=True, exist_ok=True)

    manifest_path = translation_dir / "translation_manifest.json"
    old_manifest = {}
    try:
        old_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if (
            old_manifest.get("source_sha256") != source_sha
            or old_manifest.get("caption_source_sha256") != caption_source_sha
            or old_manifest.get("prompt_version") != TRANSLATION_PROMPT_VERSION
        ):
            old_manifest = {}
    except (OSError, json.JSONDecodeError):
        old_manifest = {}

    full_translation_path = translation_dir / "full_translation.md"
    captions_source_path = translation_dir / "figure_captions_source.md"
    captions_translation_path = translation_dir / "figure_captions_zh.md"
    review_path = translation_dir / "translation_review.md"
    _atomic_write_text(captions_source_path, captions_source)

    if (
        old_manifest.get("complete") is True
        and old_manifest.get("status") == "complete"
        and old_manifest.get("review_status") == "PASS"
        and full_translation_path.is_file()
        and captions_translation_path.is_file()
        and review_path.is_file()
    ):
        body_sha = _sha256_bytes(full_translation_path.read_bytes())
        caption_sha = _sha256_bytes(captions_translation_path.read_bytes())
        cached_review = review_path.read_text(encoding="utf-8", errors="replace")
        cached_verdicts = re.findall(
            r"(?im)^\s*TRANSLATION_STATUS:\s*(PASS|FAIL)\s*$",
            cached_review,
        )
        if (
            body_sha == old_manifest.get("full_translation_sha256")
            and caption_sha == old_manifest.get("figure_captions_sha256")
            and cached_verdicts == ["PASS"]
        ):
            return {
                "success": True,
                "reused_cache": True,
                "model": old_manifest.get("review_model"),
                "job_id": old_manifest.get("review_job_id"),
                "full_translation_path": str(full_translation_path),
                "figure_captions_path": str(captions_translation_path),
                "manifest_path": str(manifest_path),
                "review_path": str(review_path),
                "body_chunks": len(old_manifest.get("body_chunks", [])),
                "caption_chunks": len(old_manifest.get("caption_chunks", [])),
                "usage": {},
            }

    manifest = {
        "schema_version": 1,
        "paper_bundle": str(paper_bundle_path),
        "source_path": str(source_path),
        "source_sha256": source_sha,
        "caption_source_sha256": caption_source_sha,
        "prompt_version": TRANSLATION_PROMPT_VERSION,
        "catalog_source": catalog_source,
        "status": "in_progress",
        "body_chunks": [],
        "caption_chunks": [],
        "review_status": "pending",
    }
    _atomic_write_json(manifest_path, manifest)

    translated_body, body_records = _translate_text_asset(
        project_root=project_root,
        asset_name="body",
        source_text=source_text,
        output_dir=sections_dir,
        model_candidates=translator_candidates,
        catalog_source=catalog_source,
        allow_over_limit=allow_over_limit,
        timeout_seconds=timeout_seconds,
        previous_records=old_manifest.get("body_chunks", []),
    )
    manifest["body_chunks"] = body_records
    _atomic_write_text(full_translation_path, translated_body)
    _atomic_write_json(manifest_path, manifest)

    if captions_source.strip():
        translated_captions, caption_records = _translate_text_asset(
            project_root=project_root,
            asset_name="figure_captions",
            source_text=captions_source,
            output_dir=captions_dir,
            model_candidates=translator_candidates,
            catalog_source=catalog_source,
            allow_over_limit=allow_over_limit,
            timeout_seconds=timeout_seconds,
            previous_records=old_manifest.get("caption_chunks", []),
        )
    else:
        translated_captions, caption_records = "", []
    _atomic_write_text(captions_translation_path, translated_captions)
    manifest["caption_chunks"] = caption_records
    manifest["full_translation_sha256"] = _sha256_bytes(
        translated_body.encode("utf-8")
    )
    manifest["figure_captions_sha256"] = _sha256_bytes(
        translated_captions.encode("utf-8")
    )
    _atomic_write_json(manifest_path, manifest)

    review_path.unlink(missing_ok=True)
    review_prompt = f"""[ROLE: REVIEWER] [TASK: ACADEMIC TRANSLATION QUALITY GATE]
Read and compare these files using read_file:
- Complete extracted source paper: {source_path.resolve()}
- Complete Chinese body translation: {full_translation_path.resolve()}
- Original figure-caption source: {captions_source_path.resolve()}
- Chinese figure-caption translation: {captions_translation_path.resolve()}

Audit:
1. Every substantive source section and paragraph is represented in the Chinese translation, in the same order. It is a translation, not a summary.
2. Scientific concepts, mechanisms, methods, causal statements, uncertainty and limitations are faithfully translated.
3. All numeric values, units, chemical formulae, variables, equations, citations and Figure/Table/Scheme identifiers are preserved.
4. Every FIGURE_ID and every ALLOWED_SUBPANELS inventory is retained; captions must not omit, reorder or invent panels.
5. No unsupported statements are added. Unreadable source content is marked for verification rather than invented.

At the very top of the report output exactly one verdict:
TRANSLATION_STATUS: PASS
or
TRANSLATION_STATUS: FAIL

A PASS is allowed only when the complete files have been read and no material omission or factual mistranslation is found. Add concise, actionable findings after the verdict.

Write the report directly to:
{review_path.resolve()}
Do not run shell commands.
"""
    review_job_path = translation_dir / "translation_review_job.json"
    review_input_signature = _sha256_bytes(json.dumps({
        "prompt_version": TRANSLATION_PROMPT_VERSION,
        "source_sha256": source_sha,
        "caption_source_sha256": caption_source_sha,
        "full_translation_sha256": _sha256_bytes(full_translation_path.read_bytes()),
        "figure_captions_sha256": _sha256_bytes(captions_translation_path.read_bytes()),
        "reviewer_models": [item["model_id"] for item in reviewer_candidates],
    }, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8"))
    saved_review_job = {}
    if review_job_path.is_file():
        try:
            saved_review_job = json.loads(review_job_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            raise RuntimeError(f"Unreadable translation Reviewer job checkpoint: {review_job_path}")
    completed_review_reusable = False
    if saved_review_job.get("state") == "completed" and saved_review_job.get("input_signature") == review_input_signature:
        if (review_path.is_file()
                and saved_review_job.get("output_sha256") == _sha256_bytes(review_path.read_bytes())):
            cached_text = review_path.read_text(encoding="utf-8", errors="replace")
            cached_verdicts = re.findall(
                r"(?im)^\s*TRANSLATION_STATUS:\s*(PASS|FAIL)\s*$", cached_text
            )
            if cached_verdicts == ["PASS"]:
                manifest["review_status"] = "PASS"
                manifest["review_model"] = saved_review_job.get("model_id")
                manifest["review_job_id"] = saved_review_job.get("job_id")
                manifest["review_path"] = str(review_path)
                manifest["status"] = "complete"
                manifest["complete"] = True
                _atomic_write_json(manifest_path, manifest)
                completed_review_reusable = True
            elif cached_verdicts == ["FAIL"]:
                manifest["review_status"] = "FAIL"
                manifest["status"] = "failed"
                manifest["complete"] = False
                manifest["review_error"] = "Previously completed Reviewer job returned TRANSLATION_STATUS: FAIL."
                _atomic_write_json(manifest_path, manifest)
                return {"success": False, "error": manifest["review_error"], "manifest_path": str(manifest_path)}
        else:
            saved_review_job = {}
    if completed_review_reusable:
        return {
            "success": True,
            "reused_cache": True,
            "model": manifest.get("review_model"),
            "job_id": manifest.get("review_job_id"),
            "full_translation_path": str(full_translation_path),
            "figure_captions_path": str(captions_translation_path),
            "manifest_path": str(manifest_path),
            "review_path": str(review_path),
            "body_chunks": len(body_records),
            "caption_chunks": len(caption_records),
            "usage": {},
        }

    active_review_job = saved_review_job if saved_review_job.get("state") in {"starting", "running", "outcome_unknown"} else None
    if active_review_job:
        if active_review_job.get("input_signature") != review_input_signature:
            raise RuntimeError("An in-flight translation Reviewer job has stale inputs; reconcile it before starting another.")
        if active_review_job and not active_review_job.get("job_id"):
            raise RuntimeError("Translation Reviewer dispatch is ambiguous: STARTING checkpoint has no job_id.")
        if active_review_job.get("model_id") not in {item["model_id"] for item in reviewer_candidates}:
            raise RuntimeError("In-flight translation Reviewer job is no longer in the authorized model route.")
    last_error = ""
    pending_review_job = active_review_job
    for attempt_index, candidate in enumerate(reviewer_candidates, 1):
        model_id = candidate["model_id"]
        resuming_review_job = bool(pending_review_job and pending_review_job.get("model_id") == model_id)
        if pending_review_job and not resuming_review_job:
            continue
        attempt_started = time.monotonic()
        job_id = pending_review_job.get("job_id") if resuming_review_job else None
        if not resuming_review_job:
            review_path.unlink(missing_ok=True)
        try:
            if not resuming_review_job:
                _atomic_write_json(review_job_path, {
                    "state": "starting", "input_signature": review_input_signature,
                    "model_id": model_id, "started_at": datetime.now().astimezone().isoformat(),
                })
                start_result = core.CLIENT.start_worker(
                    raw_root=project_root,
                    role="reviewer",
                    task=review_prompt,
                    model_id=model_id,
                    worker_slot="paper_translation_review",
                    session_strategy="new",
                    allow_over_limit=allow_over_limit,
                )
                job_id = start_result.get("job_id")
                review_session_id = start_result.get("session_id") or start_result.get("sessionId")
                if not job_id:
                    last_error = str(start_result)
                    _atomic_write_json(review_job_path, {
                        "state": "outcome_unknown", "input_signature": review_input_signature,
                        "model_id": model_id, "error": last_error,
                    })
                    _record_model_attempt(
                        project_root, "reviewer", model_id, None, "start_outcome_unknown",
                        attempt_started, catalog_source, candidate,
                    )
                    raise RuntimeError(
                        "Translation Reviewer start returned no job_id; inspect the bridge before any retry."
                    )
                _atomic_write_json(review_job_path, {
                    "state": "running", "input_signature": review_input_signature,
                    "model_id": model_id, "job_id": job_id,
                    "session_id": review_session_id,
                    "started_at": datetime.now().astimezone().isoformat(),
                })
            else:
                review_session_id = active_review_job.get("session_id")
                print(f"[Research Engine] Resuming translation Reviewer job {job_id}.")

            deadline = time.monotonic() + timeout_seconds
            state = None
            terminal = {}
            retry_delay = 1.0
            while time.monotonic() < deadline:
                try:
                    wait_result = core.CLIENT.wait_result(
                        job_id=job_id,
                        raw_root=project_root,
                        timeout_seconds=min(max(1, int(deadline - time.monotonic())), 45),
                        poll_interval=3.0,
                    )
                    state = wait_result.get("state") or wait_result.get("terminal_state")
                    retry_delay = 1.0
                except Exception as exc:
                    state = f"OUTCOME_UNKNOWN: {type(exc).__name__}: {str(exc)[:240]}"
                    time.sleep(min(retry_delay, max(0.0, deadline - time.monotonic())))
                    retry_delay = min(10.0, retry_delay * 2.0)
                    continue
                if state in ("completed", "failed", "interrupted"):
                    for result_attempt in range(3):
                        try:
                            terminal = core.CLIENT.job_result(job_id=job_id, raw_root=project_root)
                            break
                        except Exception:
                            if result_attempt == 2:
                                terminal = {}
                            else:
                                time.sleep(1.0 * (result_attempt + 1))
                    state = terminal.get("state") or terminal.get("terminal_state") or state
                    break

            report_text = (
                review_path.read_text(encoding="utf-8", errors="replace")
                if review_path.is_file()
                else ""
            )
            verdicts = re.findall(
                r"(?im)^\s*TRANSLATION_STATUS:\s*(PASS|FAIL)\s*$",
                report_text,
            )
            usage = terminal.get("usage_so_far", terminal.get("usage", {}))
            if state == "completed" and verdicts == ["PASS"]:
                _atomic_write_json(review_job_path, {
                    "state": "completed", "input_signature": review_input_signature,
                    "model_id": model_id, "job_id": job_id,
                    "output_sha256": _sha256_bytes(review_path.read_bytes()),
                })
                _record_model_attempt(
                    project_root, "reviewer", model_id, job_id, "translation_pass",
                    attempt_started, catalog_source, candidate, usage,
                )
                manifest["review_status"] = "PASS"
                manifest["review_model"] = model_id
                manifest["review_job_id"] = job_id
                manifest["review_path"] = str(review_path)
                manifest["status"] = "complete"
                manifest["complete"] = True
                _atomic_write_json(manifest_path, manifest)
                return {
                    "success": True,
                    "model": model_id,
                    "job_id": job_id,
                    "full_translation_path": str(full_translation_path),
                    "figure_captions_path": str(captions_translation_path),
                    "manifest_path": str(manifest_path),
                    "review_path": str(review_path),
                    "body_chunks": len(body_records),
                    "caption_chunks": len(caption_records),
                    "usage": usage,
                }

            if state not in ("completed", "failed", "interrupted"):
                _atomic_write_json(review_job_path, {
                    "state": "outcome_unknown", "input_signature": review_input_signature,
                    "model_id": model_id, "job_id": job_id,
                })
                raise RuntimeError(
                    f"Translation Reviewer job {job_id} is not terminal; a later run must resume this exact job."
                )
            _atomic_write_json(review_job_path, {
                "state": "completed" if state == "completed" else "failed",
                "input_signature": review_input_signature,
                "model_id": model_id, "job_id": job_id,
                "output_sha256": _sha256_bytes(review_path.read_bytes()) if review_path.is_file() else None,
            })
            last_error = (
                f"Reviewer state={state}; verdicts={verdicts or 'missing or malformed'}"
            )
            _record_model_attempt(
                project_root, "reviewer", model_id, job_id, "translation_review_failed",
                attempt_started, catalog_source, candidate, usage,
            )
            pending_review_job = None
            if verdicts == ["FAIL"]:
                break
        except Exception as exc:
            last_error = str(exc)
            if job_id:
                _atomic_write_json(review_job_path, {
                    "state": "outcome_unknown", "input_signature": review_input_signature,
                    "model_id": model_id, "job_id": job_id, "error": last_error,
                })
                _record_model_attempt(
                    project_root, "reviewer", model_id, job_id, "translation_review_exception",
                    attempt_started, catalog_source, candidate,
                )
                raise RuntimeError(
                    f"Translation Reviewer job {job_id} may still be active; preserve it and resume/reconcile the same job."
                ) from exc
            _atomic_write_json(review_job_path, {
                "state": "outcome_unknown", "input_signature": review_input_signature,
                "model_id": model_id, "error": last_error,
            })
            _record_model_attempt(
                project_root, "reviewer", model_id, None, "translation_review_start_outcome_unknown",
                attempt_started, catalog_source, candidate,
            )
            raise RuntimeError(
                "Translation Reviewer dispatch raised before returning a job_id; inspect the bridge before any retry."
            ) from exc

    manifest["review_status"] = "FAIL"
    manifest["status"] = "failed"
    manifest["complete"] = False
    manifest["review_error"] = last_error
    _atomic_write_json(manifest_path, manifest)
    return {"success": False, "error": last_error, "manifest_path": str(manifest_path)}


def run_free_writer_worker(
    project_root: str,
    slot_info: dict,
    output_file: Path,
    preferred_model: str | None = None,
    paper_bundle_path: Path | None = None,
    figures_cdn_map: dict[int, str] | None = None,
    full_translation_path: Path | None = None,
    translated_captions_path: Path | None = None,
    timeout_seconds: int = 360,
    model_candidates: list[dict] | None = None,
    catalog_source: str = "unknown",
    allow_over_limit: bool = False,
    resume_signature: str | None = None,
) -> dict:
    """Dispatch or resume a Writer job using a durable per-slot job record."""
    if not HAS_OPENCODE:
        return {"success": False, "error": "opencode-go-bridge not available"}
    try:
        if model_candidates is None:
            snapshot, policy, routes = _load_runtime_model_routes(project_root)
            model_candidates = routes.get("writer", [])
            catalog_source = snapshot.source
            allow_over_limit = bool(policy.get("allow_over_limit", False))
    except Exception as exc:
        return {"success": False, "error": f"OpenCode model governance failed: {exc}"}
    if not model_candidates:
        return {"success": False, "error": "No authorized Writer model is available."}
    candidate_map = {item["model_id"]: item for item in model_candidates}
    job_state_path = output_file.with_name(output_file.name + ".job.json")
    saved_job = {}
    if job_state_path.is_file():
        try:
            saved_job = json.loads(job_state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            raise RuntimeError(f"Unreadable Writer job checkpoint: {job_state_path}")
    if (saved_job.get("state") == "completed"
            and saved_job.get("input_signature") == resume_signature
            and output_file.is_file()
            and saved_job.get("output_sha256") == _sha256_bytes(output_file.read_bytes())):
        text_value = output_file.read_text(encoding="utf-8", errors="ignore")
        if count_chinese_chars(text_value) >= (1500 if slot_info.get("slot_type", "header") == "header" else 1000) and "# " in text_value:
            return {
                "success": True, "job_id": saved_job.get("job_id"),
                "model": saved_job.get("model_id"), "terminal_state": "completed",
                "output_file": str(output_file), "usage": {}, "reused_job": True,
            }
    active_job = saved_job if saved_job.get("state") in {
        "starting", "running", "outcome_unknown", "artifact_ready_unconfirmed"
    } else None
    if active_job:
        if active_job.get("input_signature") != resume_signature:
            raise RuntimeError(
                f"Writer slot {slot_info.get('slot')} has an in-flight job for different inputs; "
                "reconcile/cancel that exact job before changing the slot."
            )
        if active_job and not active_job.get("job_id"):
            raise RuntimeError(
                f"Writer slot {slot_info.get('slot')} has a dispatch intent but no job_id; "
                "inspect the OpenCode bridge before starting another job."
            )
        if active_job.get("model_id") not in candidate_map:
            raise RuntimeError("An in-flight Writer job uses a model outside the current authorized route.")

    slot_num = slot_info.get("slot", 1)
    if slot_num == 1 and paper_bundle_path:
        if (
            full_translation_path is None
            or not full_translation_path.is_file()
            or translated_captions_path is None
            or not translated_captions_path.is_file()
        ):
            return {
                "success": False,
                "error": "A QC-passed full translation and figure-caption translation are mandatory for academic deep-read writing.",
            }
    slot_type = slot_info.get("slot_type", "header")
    topic = slot_info.get("topic_name", "")
    micro_tags = slot_info.get("micro_tags", {})
    min_chars = 1500 if slot_type == "header" else 1000
    writer_artifact_paths = worker_artifact_paths(output_file)

    stage2_grounding_block = ""
    if slot_num == 1 and paper_bundle_path and paper_bundle_path.exists():
        bundle = json.loads(paper_bundle_path.read_text(encoding="utf-8"))
        meta = bundle.get("meta", {})
        figs = sorted(bundle.get("figures", []), key=lambda x: int(x["fig_id"]))
        fig_lines = []
        for f in figs:
            fid = int(f["fig_id"])
            cdn_u = (figures_cdn_map or {}).get(fid, f"{{{{FIG{fid}_URL}}}}")
            subs = f.get("subpanels_detected", [])
            en_cap = " ".join(f.get("full_caption", "").split())
            fig_lines.append(
                f"  - 图 {fid} (Allowed subpanels ONLY: {subs})\n"
                f"    CDN URL: {cdn_u}\n"
                f"    Original English Caption (source evidence; use the Reviewer-approved Chinese translation from the separate caption file):\n"
                f"    \"{en_cap}\""
            )
        stage2_grounding_block = (
            f"\nMANDATORY STAGE 2 & STAGE 3 GROUND-TRUTH LITERATURE REQUIREMENTS (SLOT 1):\n"
            f"- Source Paper Title: {meta.get('title')}\n"
            f"- Journal & Year: {meta.get('journal')} ({meta.get('year')})\n"
            f"- DOI: {meta.get('doi')}\n"
            f"- Authors: {', '.join(meta.get('authors', []))}\n"
            f"- Institutions: {', '.join(meta.get('institutions', []))}\n"
            f"- STRICT NATIVE FIGURE ORDER & 1:1 CAPTION TRANSLATION INVARIANT:\n"
            f"  You MUST embed ALL {len(figs)} figures in strict ascending order (图 1 -> 图 {len(figs)}) using `![图 X ｜ 中文标题。a，...；b，...](CDN_URL)`.\n"
            f"  Every single subpanel letter in Allowed subpanels MUST match the Reviewer-approved Chinese caption in the separate figure-caption translation file without omission or invention. "
            f"Use the corresponding already-translated caption text from the translation package; do not improvise or omit tail subpanels. "
            f"Do NOT stack untranslated English sentences in the caption. NEVER invent subpanel letters beyond the allowed list, NEVER swap chemical elements or characterization techniques between subpanels, and NEVER omit tail subpanels:\n"
            + "\n".join(fig_lines) + "\n\n"
            f"COMPLETE CHINESE ACADEMIC TRANSLATION (read the whole file using read_file before drafting):\n"
            f"{full_translation_path.resolve() if full_translation_path else '[MISSING TRANSLATION — DO NOT WRITE]'}\n"
            f"COMPLETE CHINESE FIGURE-CAPTION TRANSLATION (use the matching FIGURE_ID and ALLOWED_SUBPANELS entries):\n"
            f"{translated_captions_path.resolve() if translated_captions_path else '[MISSING CAPTION TRANSLATION]'}\n"
            f"The translation package has already passed deterministic checks and Reviewer semantic review. "
            f"Do not substitute a partial source excerpt or re-create missing translation text.\n"
        )

    prompt = f"""[ROLE: WRITER] [FILE-DROP MANDATE]
ZERO-SHELL INVARIANT:
You are strictly PROHIBITED from running any bash, shell, terminal, or system commands (such as cat, ls, python, etc.). All background information is provided above. You only need to author the article and save the deliverable using write_file.

You are an authoritative science & technology editor writing for the WeChat Official Account.
Topic: {topic} ({slot_type.upper()})
Planned collection pillar id: {slot_info.get("collection_pillar_id", "literature_manuscript" if slot_num == 1 else "scientific_agents")}
Use this exact collection pillar id in the generated metadata; do not invent or infer a different id.
Domain: {micro_tags.get('domain', '')}
Angle: {micro_tags.get('angle', '')}
Headline Syntax: {micro_tags.get('headline_syntax', '')}
Sentiment: {micro_tags.get('sentiment_archetype', '')}
{stage2_grounding_block}
Write a comprehensive, professional Chinese WeChat article in Markdown format.
CRITICAL WORD COUNT INVARIANT:
- This is a {slot_type.upper()} article.
- Absolute minimum boundary: strictly >= {min_chars} Chinese characters.
- Required target length: write at least {2200 if slot_type == 'header' else 1350} Chinese characters (主篇建议 2000-3000 字，次篇建议 1350-1800 字). Elaborate thoroughly on theoretical models, mathematical formulas, engineering implementation, and experimental details to ensure word count safely exceeds {min_chars}.
- Total Chinese character count MUST strictly exceed {min_chars} characters (严格字数红线：主篇 >= 1500字，次篇 >= 1000字，绝不得偷工减料或简写).

Collection routing metadata (mandatory, machine-readable, not reader-visible):
- Add exactly one HTML comment near the top: <!-- COLLECTION_PILLAR_ID: <id> -->
- Valid ids: scientific_agents, computational_chemistry, multiscale_simulation, scientific_ml, research_data, literature_manuscript, industrial_rd.

Formatting Requirements:
1. Top column tag: `🏷️ 专栏：【文献精读】` (for Slot 1) or `🏷️ 专栏：【科技要闻】`/`🏷️ 专栏：【基金指南】`/`🏷️ 专栏：【计算实战】`/`🏷️ 专栏：【前沿视野】` (for secondary slots).
2. Top-level # Title: Strictly use attractive scholar/journal syntax `[知名学者/团队] [最新/发表] [顶刊简称]：[纯中文核心机理与突破]`. Title must be 100% natural, complete, fluent Chinese (keep only standard chemical formulas, elements, or acronyms like DFT, XRD, CCSD(T)), and strictly between 28 and 54 characters in length so it fits WeChat's title limit naturally without any truncation.
3. An engaging blockquote `> ...` introduction / digest summarizing core insights in natural Chinese.
4. Structured sections with natural academic `## ` headers (e.g. `## 1. 科学背景与核心问题`, `## 2. 材料合成与微观形貌表征`, `## 3. 原位表征与反应机理揭示`, `## 4. 总结与展望`). Do NOT leak any internal workflow jargon such as '深度直译' or '原文摘录编译'. Write entirely in natural, authoritative Chinese prose without pasting raw English paragraphs into parentheses.
5. Use standard LaTeX formulas (`$$ ... $$` for centered equations, `$ ... $` for inline math).
6. Authentic Metadata Card (`文献信息：`, `项目信息：`, or `文件信息：`).
7. Clean human by-lines at the bottom: e.g. `撰文：林晨    审核：张斌    编辑：沈青`.

IMPORTANT: Write the entire markdown directly into the target file:
Supervisor output: {output_file.resolve()} (do not write to this path)
__WORKER_ARTIFACT_INSTRUCTION__
Follow the file delivery protocol exactly. Do NOT execute bash or shell commands.
Do NOT output large blocks of text in your reply message. Simply confirm the staging file and ready marker are saved."""

    cascade_chain = [item["model_id"] for item in model_candidates]
    last_error = ""

    pending_job = active_job
    for attempt_idx, model_id in enumerate(cascade_chain, 1):
        resuming_job = bool(pending_job and pending_job.get("model_id") == model_id)
        if pending_job and not resuming_job:
            continue
        job_id = pending_job.get("job_id") if resuming_job else None
        attempt_started = time.monotonic()
        candidate = candidate_map[model_id]
        artifact_instruction = worker_artifact_instruction(
            role="writer", model_id=model_id,
            input_signature=resume_signature or "", final_path=output_file,
        )
        task_prompt = prompt.replace("__WORKER_ARTIFACT_INSTRUCTION__", artifact_instruction)
        worker_session_id = active_job.get("session_id") if resuming_job else None
        try:
            if not resuming_job:
                output_file.unlink(missing_ok=True)
                for artifact_path in writer_artifact_paths.values():
                    artifact_path.unlink(missing_ok=True)
                _atomic_write_json(job_state_path, {
                    "state": "starting", "input_signature": resume_signature,
                    "model_id": model_id, "slot": slot_num, "started_at": datetime.now().astimezone().isoformat(),
                })
                print(f"  [Worker Writer Attempt {attempt_idx}/{len(cascade_chain)}] Trying {candidate.get('pricing_class', 'catalog')} model '{model_id}' for Slot {slot_num}...")
                start_res = core.CLIENT.start_worker(
                    raw_root=project_root,
                    role="writer",
                    task=task_prompt,
                    model_id=model_id,
                    worker_slot=f"writer_slot_{slot_num}",
                    session_strategy="new",
                    allow_over_limit=allow_over_limit,
                )
                job_id = start_res.get("job_id")
                worker_session_id = start_res.get("session_id") or start_res.get("sessionId")
                if not job_id:
                    last_error = str(start_res)
                    _atomic_write_json(job_state_path, {
                        "state": "outcome_unknown", "input_signature": resume_signature,
                        "model_id": model_id, "slot": slot_num, "error": last_error,
                    })
                    _record_model_attempt(
                        project_root, "writer", model_id, None, "start_outcome_unknown",
                        attempt_started, catalog_source, candidate,
                    )
                    raise RuntimeError(
                        f"Writer start for Slot {slot_num} returned no job_id; inspect the bridge before any retry."
                    )
                _atomic_write_json(job_state_path, {
                    "state": "running", "input_signature": resume_signature,
                    "model_id": model_id, "slot": slot_num, "job_id": job_id,
                    "session_id": worker_session_id,
                    "started_at": datetime.now().astimezone().isoformat(),
                })
            else:
                print(f"  [Worker Writer RESUME] Reattaching to existing job {job_id} for Slot {slot_num}.")

            deadline = time.monotonic() + timeout_seconds
            term_res = {}
            st = None
            artifact_receipt = None
            retry_delay = 1.0
            while time.monotonic() < deadline:
                remaining = max(1, int(deadline - time.monotonic()))
                chunk_wait = min(remaining, 45)
                try:
                    wait_info = core.CLIENT.wait_result(
                        job_id=job_id, raw_root=project_root,
                        timeout_seconds=chunk_wait, poll_interval=3.0,
                    )
                    st = wait_info.get("state") or wait_info.get("terminal_state")
                    retry_delay = 1.0
                except Exception as exc:
                    st = f"OUTCOME_UNKNOWN: {type(exc).__name__}: {str(exc)[:240]}"
                    artifact_receipt = consume_worker_artifact(
                        output_file, role="writer", model_id=model_id,
                        input_signature=resume_signature or "", job_id=job_id,
                        remote_job_state=st, session_id=worker_session_id,
                    )
                    file_text = output_file.read_text(encoding="utf-8", errors="ignore") if output_file.exists() else ""
                    cn_count = count_chinese_chars(file_text)
                    file_ok = output_file.exists() and cn_count >= min_chars and ("# " in file_text)
                    if artifact_receipt and file_ok:
                        break
                    time.sleep(min(retry_delay, max(0.0, deadline - time.monotonic())))
                    retry_delay = min(10.0, retry_delay * 2.0)
                    continue

                artifact_receipt = consume_worker_artifact(
                    output_file, role="writer", model_id=model_id,
                    input_signature=resume_signature or "", job_id=job_id,
                    remote_job_state=st, session_id=worker_session_id,
                )
                file_text = output_file.read_text(encoding="utf-8", errors="ignore") if output_file.exists() else ""
                cn_count = count_chinese_chars(file_text)
                file_ok = output_file.exists() and cn_count >= min_chars and ("# " in file_text)
                if st in ("completed", "failed", "interrupted"):
                    term_res = {}
                    for result_attempt in range(3):
                        try:
                            term_res = core.CLIENT.job_result(job_id=job_id, raw_root=project_root)
                            break
                        except Exception:
                            if result_attempt == 2:
                                term_res = {}
                            else:
                                time.sleep(1.0 * (result_attempt + 1))
                    st = term_res.get("state") or term_res.get("terminal_state") or st
                    if artifact_receipt:
                        artifact_receipt = consume_worker_artifact(
                            output_file, role="writer", model_id=model_id,
                            input_signature=resume_signature or "", job_id=job_id,
                            remote_job_state=st, session_id=worker_session_id,
                        )
                    break
                if artifact_receipt and file_ok:
                    break

            file_text = output_file.read_text(encoding="utf-8", errors="ignore") if output_file.exists() else ""
            cn_count = count_chinese_chars(file_text)
            file_ok = output_file.exists() and cn_count >= min_chars and ("# " in file_text)
            if artifact_receipt and file_ok and st not in ("failed", "interrupted") and st != "completed":
                _atomic_write_json(job_state_path, {
                    "state": "artifact_ready_unconfirmed",
                    "remote_job_state": st or "UNKNOWN",
                    "input_signature": resume_signature,
                    "model_id": model_id, "slot": slot_num, "job_id": job_id,
                    "session_id": worker_session_id,
                    "artifact_receipt": artifact_receipt,
                })
                append_pending_worker_job(project_root, {
                    "role": "writer", "model_id": model_id,
                    "job_id": job_id, "session_id": worker_session_id,
                    "input_signature": resume_signature,
                    "output_path": str(output_file),
                    "receipt_path": str(writer_artifact_paths["receipt"]),
                    "remote_job_state": st or "UNKNOWN",
                })
                _record_model_attempt(
                    project_root, "writer", model_id, job_id,
                    "artifact_ready_unconfirmed", attempt_started,
                    catalog_source, candidate,
                )
                return {
                    "success": True, "job_id": job_id, "model": model_id,
                    "terminal_state": st or "running",
                    "artifact_state": "ARTIFACT_READY_UNCONFIRMED",
                    "output_file": str(output_file), "usage": {},
                }
            if st == "completed" and file_ok:
                usage = term_res.get("usage_so_far", term_res.get("usage", {}))
                _record_model_attempt(project_root, "writer", model_id, job_id, "completed", attempt_started, catalog_source, candidate, usage)
                print(f"  [Worker Writer SUCCESS] Article authored by {model_id} ({output_file.stat().st_size} bytes, {cn_count} Chinese chars)!")
                _atomic_write_json(job_state_path, {
                    "state": "completed", "input_signature": resume_signature,
                    "model_id": model_id, "slot": slot_num, "job_id": job_id,
                    "output_sha256": _sha256_bytes(output_file.read_bytes()),
                })
                return {
                    "success": True,
                    "job_id": job_id,
                    "model": model_id,
                    "terminal_state": "completed",
                    "output_file": str(output_file),
                    "usage": term_res.get("usage_so_far", term_res.get("usage", {}))
                }
            else:
                last_error = f"State: {st}, file_exists: {output_file.exists()}, size: {output_file.stat().st_size if output_file.exists() else 0}"
                _record_model_attempt(project_root, "writer", model_id, job_id, str(st or "timeout"), attempt_started, catalog_source, candidate, term_res.get("usage_so_far", term_res.get("usage", {})))
                if st not in ("failed", "interrupted", "completed"):
                    _atomic_write_json(job_state_path, {
                        "state": "outcome_unknown", "input_signature": resume_signature,
                        "model_id": model_id, "slot": slot_num, "job_id": job_id,
                        "error": last_error,
                    })
                    return {"success": False, "error": f"Writer job {job_id} did not reach a terminal state; resume this exact job instead of dispatching a duplicate."}
                _atomic_write_json(job_state_path, {
                    "state": "failed", "input_signature": resume_signature,
                    "model_id": model_id, "slot": slot_num, "job_id": job_id,
                    "error": last_error,
                })
                pending_job = None
        except Exception as e:
            last_error = str(e)
            print(f"    [Worker Writer Exception with {model_id}]: {e}")
            if job_id:
                _atomic_write_json(job_state_path, {
                    "state": "outcome_unknown", "input_signature": resume_signature,
                    "model_id": model_id, "slot": slot_num, "job_id": job_id,
                    "error": last_error,
                })
                _record_model_attempt(project_root, "writer", model_id, job_id, "outcome_unknown", attempt_started, catalog_source, candidate)
                return {"success": False, "error": f"Writer job {job_id} may still be active; resume this exact job instead of dispatching a duplicate."}
            _atomic_write_json(job_state_path, {
                "state": "outcome_unknown", "input_signature": resume_signature,
                "model_id": model_id, "slot": slot_num, "error": last_error,
            })
            _record_model_attempt(project_root, "writer", model_id, None, "start_outcome_unknown", attempt_started, catalog_source, candidate)
            raise RuntimeError(
                f"Writer dispatch for Slot {slot_num} raised before returning a job_id; inspect the bridge before any retry."
            ) from e

    return {"success": False, "error": f"All authorized Writer models exhausted. Last error: {last_error}"}

def run_free_reviewer_worker(
    project_root: str,
    run_dir: Path,
    preferred_model: str | None = None,
    timeout_seconds: int = 240,
    model_candidates: list[dict] | None = None,
    catalog_source: str = "unknown",
    allow_over_limit: bool = False,
    resume_signature: str | None = None,
) -> dict:
    """Dispatch or resume a Reviewer job using a durable report/job record."""
    if not HAS_OPENCODE:
        return {"success": False, "error": "opencode-go-bridge not available"}
    try:
        if model_candidates is None:
            snapshot, policy, routes = _load_runtime_model_routes(project_root)
            model_candidates = routes.get("reviewer", [])
            catalog_source = snapshot.source
            allow_over_limit = bool(policy.get("allow_over_limit", False))
    except Exception as exc:
        return {"success": False, "error": f"OpenCode model governance failed: {exc}"}
    if not model_candidates:
        return {"success": False, "error": "No authorized Reviewer model is available."}
    candidate_map = {item["model_id"]: item for item in model_candidates}

    report_file = run_dir / "review_report.md"
    job_state_path = run_dir / "review_report.md.job.json"
    saved_job = {}
    if job_state_path.is_file():
        try:
            saved_job = json.loads(job_state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            raise RuntimeError(f"Unreadable Reviewer job checkpoint: {job_state_path}")
    active_job = saved_job if saved_job.get("state") in {"starting", "running", "outcome_unknown", "completed"} else None
    if active_job and active_job.get("state") == "completed" and active_job.get("input_signature") != resume_signature:
        # A terminal job for old inputs cannot still be running; it is safe to
        # perform a new review against the changed article set.
        active_job = None
    if active_job:
        if active_job.get("input_signature") != resume_signature:
            raise RuntimeError("An in-flight Reviewer job belongs to different article inputs; reconcile it before retrying.")
        if active_job and not active_job.get("job_id"):
            raise RuntimeError("Reviewer dispatch outcome is unknown because its in-flight job record has no job_id.")
        if active_job.get("model_id") not in {item["model_id"] for item in model_candidates}:
            raise RuntimeError("An in-flight Reviewer job uses a model outside the current authorized route.")
        if active_job.get("state") == "completed" and not report_file.is_file():
            # The job is known terminal; a missing report can be regenerated safely.
            active_job = None
        elif active_job.get("state") == "completed" and report_file.is_file():
            if active_job.get("output_sha256") != _sha256_bytes(report_file.read_bytes()):
                raise RuntimeError("Completed Reviewer report hash differs from its job checkpoint; refusing to reuse or overwrite it silently.")
            return {
                "success": True, "job_id": active_job.get("job_id"),
                "model": active_job.get("model_id"), "terminal_state": "completed",
                "report_file": str(report_file), "usage": {}, "reused_job": True,
            }
    if not active_job:
        try:
            report_file.unlink(missing_ok=True)
        except OSError as exc:
            return {"success": False, "error": f"Cannot remove stale Reviewer report: {exc}"}

    prompt = f"""[ROLE: REVIEWER] [THOROUGHNESS: VERY THOROUGH] [FILE-DROP MANDATE]
ZERO-SHELL INVARIANT:
Do NOT execute any bash, shell, terminal, or system commands. Use file tools (read_file / write_file) directly.

Inspect all slot markdown files in {run_dir.resolve()} (slot1.md, slot2.md, slot3.md, slot4.md).
Perform an exhaustive editorial, safety, and compliance audit across 4 mandatory dimensions:

1. 微信内容安全与合规词审查 (CONTENT SAFETY & COMPLIANCE)
2. 事实忠实度与严防虚构编造 (GROUNDING & ZERO-HALLUCINATION):
   - 核验 slot1.md 是否严格按 图 1 .. 图 N 顺序嵌入全部原图，且图注子图编号（a, b, c...）与原图注 100% 吻合，无任何虚构子图或元素错配。
3. 严格字数红线审查 (WORD COUNT COMPLIANCE):
   - slot1.md >= 1500 中文字符；slot2.md, slot3.md, slot4.md >= 1000 中文字符。
4. 微信排版与格式完整性审查 (TYPOGRAPHY & FORMATTING):
   - 图注必须遵循 `图 X ｜ 标题` 规范，严禁未替换占位符。

At the very top of your report, output:
AUDIT_STATUS: PASS
or
AUDIT_STATUS: FAIL

Drop your structured inspection report directly into:
{report_file.resolve()}
Do NOT execute shell commands."""

    cascade_chain = [item["model_id"] for item in model_candidates]
    last_error = ""

    pending_job = active_job
    for attempt_idx, model_id in enumerate(cascade_chain, 1):
        resuming_job = bool(pending_job and pending_job.get("model_id") == model_id)
        if pending_job and not resuming_job:
            continue
        job_id = pending_job.get("job_id") if resuming_job else None
        attempt_started = time.monotonic()
        candidate = candidate_map[model_id]
        try:
            if not resuming_job:
                _atomic_write_json(job_state_path, {
                    "state": "starting", "input_signature": resume_signature,
                    "model_id": model_id, "started_at": datetime.now().astimezone().isoformat(),
                })
                start_res = core.CLIENT.start_worker(
                    raw_root=project_root,
                    role="reviewer",
                    task=prompt,
                    model_id=model_id,
                    worker_slot="lead_reviewer",
                    session_strategy="new",
                    allow_over_limit=allow_over_limit,
                )
                job_id = start_res.get("job_id")
                reviewer_session_id = start_res.get("session_id") or start_res.get("sessionId")
                if not job_id:
                    last_error = str(start_res)
                    _atomic_write_json(job_state_path, {
                        "state": "outcome_unknown", "input_signature": resume_signature,
                        "model_id": model_id, "error": last_error,
                    })
                    _record_model_attempt(
                        project_root, "reviewer", model_id, None, "start_outcome_unknown",
                        attempt_started, catalog_source, candidate,
                    )
                    raise RuntimeError(
                        "Reviewer start returned no job_id; inspect the bridge before any retry."
                    )
                _atomic_write_json(job_state_path, {
                    "state": "running", "input_signature": resume_signature,
                    "model_id": model_id, "job_id": job_id,
                    "session_id": reviewer_session_id,
                    "started_at": datetime.now().astimezone().isoformat(),
                })
            else:
                reviewer_session_id = active_job.get("session_id")
                print(f"  [Worker Reviewer RESUME] Reattaching to existing job {job_id}.")

            deadline = time.monotonic() + timeout_seconds
            term_res = {}
            st = None
            retry_delay = 1.0
            while time.monotonic() < deadline:
                remaining = max(1, int(deadline - time.monotonic()))
                chunk_wait = min(remaining, 45)
                try:
                    wait_info = core.CLIENT.wait_result(
                        job_id=job_id, raw_root=project_root,
                        timeout_seconds=chunk_wait, poll_interval=3.0,
                    )
                    st = wait_info.get("state") or wait_info.get("terminal_state")
                    retry_delay = 1.0
                except Exception as exc:
                    st = f"OUTCOME_UNKNOWN: {type(exc).__name__}: {str(exc)[:240]}"
                    time.sleep(min(retry_delay, max(0.0, deadline - time.monotonic())))
                    retry_delay = min(10.0, retry_delay * 2.0)
                    continue
                if st in ("completed", "failed", "interrupted"):
                    for result_attempt in range(3):
                        try:
                            term_res = core.CLIENT.job_result(job_id=job_id, raw_root=project_root)
                            break
                        except Exception:
                            if result_attempt == 2:
                                term_res = {}
                            else:
                                time.sleep(1.0 * (result_attempt + 1))
                    st = term_res.get("state") or term_res.get("terminal_state") or st
                    break

            rep_ok = report_file.exists() and report_file.stat().st_size > 30
            if st == "completed" and rep_ok:
                usage = term_res.get("usage_so_far", term_res.get("usage", {}))
                _record_model_attempt(project_root, "reviewer", model_id, job_id, "completed", attempt_started, catalog_source, candidate, usage)
                _atomic_write_json(job_state_path, {
                    "state": "completed", "input_signature": resume_signature,
                    "model_id": model_id, "job_id": job_id,
                    "output_sha256": _sha256_bytes(report_file.read_bytes()),
                })
                return {
                    "success": True,
                    "job_id": job_id,
                    "model": model_id,
                    "terminal_state": "completed",
                    "report_file": str(report_file),
                    "usage": term_res.get("usage_so_far", term_res.get("usage", {}))
                }
            else:
                last_error = f"State: {st}, report_exists: {report_file.exists()}"
                _record_model_attempt(project_root, "reviewer", model_id, job_id, str(st or "timeout"), attempt_started, catalog_source, candidate, term_res.get("usage_so_far", term_res.get("usage", {})))
                if st not in ("failed", "interrupted", "completed"):
                    _atomic_write_json(job_state_path, {
                        "state": "outcome_unknown", "input_signature": resume_signature,
                        "model_id": model_id, "job_id": job_id, "error": last_error,
                    })
                    return {"success": False, "error": f"Reviewer job {job_id} is not terminal; resume this exact job rather than dispatching another."}
                _atomic_write_json(job_state_path, {
                    "state": "failed", "input_signature": resume_signature,
                    "model_id": model_id, "job_id": job_id, "error": last_error,
                })
                pending_job = None
        except Exception as e:
            last_error = str(e)
            if job_id:
                _atomic_write_json(job_state_path, {
                    "state": "outcome_unknown", "input_signature": resume_signature,
                    "model_id": model_id, "job_id": job_id, "error": last_error,
                })
                _record_model_attempt(project_root, "reviewer", model_id, job_id, "outcome_unknown", attempt_started, catalog_source, candidate)
                return {"success": False, "error": f"Reviewer job {job_id} may still be active; resume this exact job instead of dispatching a duplicate."}
            _atomic_write_json(job_state_path, {
                "state": "outcome_unknown", "input_signature": resume_signature,
                "model_id": model_id, "error": last_error,
            })
            _record_model_attempt(project_root, "reviewer", model_id, None, "start_outcome_unknown", attempt_started, catalog_source, candidate)
            raise RuntimeError(
                "Reviewer dispatch raised before returning a job_id; inspect the bridge before any retry."
            ) from e

    return {"success": False, "error": f"All authorized Reviewer models exhausted. Last error: {last_error}"}

def orchestrate_daily_bundle(
    project_root: str,
    bundle_plan: list[dict],
    target_dir: Path,
    paper_bundle_path: Path | None = None,
    figures_cdn_map: dict[int, str] | None = None,
    writer_timeout: int = 360,
    reviewer_timeout: int = 240,
    checkpoint_store=None,
) -> dict:
    """Resume verified translation chunks and Writer slots; cache Reviewer PASS by exact inputs."""
    target_dir.mkdir(parents=True, exist_ok=True)
    results = {"slots": [], "reviewer": None}
    try:
        snapshot, policy, routes = _load_runtime_model_routes(project_root)
    except Exception as exc:
        raise RuntimeError(f"[Model Governance] Catalog initialization failed: {exc}") from exc
    if not routes.get("writer") or not routes.get("reviewer"):
        raise RuntimeError("[Model Governance] No authorized Writer or Reviewer model is available.")
    if paper_bundle_path and not routes.get("translator"):
        raise RuntimeError("[Model Governance] No authorized Translator model is available for the academic deep-read task.")
    allow_over_limit = bool(policy.get("allow_over_limit", False))
    results["model_catalog"] = {
        "source": snapshot.source,
        "fetched_at": snapshot.fetched_at,
        "snapshot_sha256": snapshot.snapshot_sha256,
        "warning": snapshot.warning,
        "writer_order": [item["model_id"] for item in routes["writer"]],
        "reviewer_order": [item["model_id"] for item in routes["reviewer"]],
    }

    translation_result = None
    full_translation_path = None
    translated_captions_path = None
    if paper_bundle_path:
        translation_result = run_full_translation_worker(
            project_root=project_root,
            paper_bundle_path=paper_bundle_path,
            translator_candidates=routes["translator"],
            reviewer_candidates=routes["reviewer"],
            catalog_source=snapshot.source,
            allow_over_limit=allow_over_limit,
            timeout_seconds=max(600, writer_timeout),
        )
        results["translation"] = translation_result
        if not translation_result.get("success"):
            raise RuntimeError(
                "[Research Engine] Complete translation failed its required gate: "
                + str(translation_result.get("error"))
            )
        full_translation_path = Path(translation_result["full_translation_path"])
        translated_captions_path = Path(translation_result["figure_captions_path"])
        print(
            f"[Research Engine] Full translation PASS; "
            f"body chunks={translation_result.get('body_chunks')}, "
            f"caption chunks={translation_result.get('caption_chunks')}."
        )

    print(f"\n[Orchestrator] Starting resumable dual-worker generation in {target_dir}...")
    for idx, item in enumerate(bundle_plan, 1):
        slot_file = target_dir / f"slot{idx}.md"
        slot_manifest_path = target_dir / f"slot{idx}.manifest.json"
        req = 1500 if idx == 1 else 1000
        slot_signature = _slot_cache_signature(
            item,
            paper_bundle_path if idx == 1 else None,
            full_translation_path if idx == 1 else None,
            translated_captions_path if idx == 1 else None,
            figures_cdn_map if idx == 1 else None,
            [candidate["model_id"] for candidate in routes["writer"]],
        )
        cache_valid = False
        slot_manifest = {}
        if slot_file.is_file() and slot_manifest_path.is_file():
            try:
                slot_manifest = json.loads(slot_manifest_path.read_text(encoding="utf-8"))
                content = slot_file.read_text(encoding="utf-8")
                cn_count = count_chinese_chars(content)
                output_hash = _sha256_bytes(slot_file.read_bytes())
                cache_valid = (
                    slot_manifest.get("input_signature") == slot_signature
                    and slot_manifest.get("output_sha256") == output_hash
                    and cn_count >= req
                    and "# " in content
                    and slot_manifest.get("validation_status") == "WRITER_OUTPUT_VALID"
                )
            except (OSError, ValueError, json.JSONDecodeError):
                cache_valid = False
                cn_count = 0
        if cache_valid:
            print(f"  [Orchestrator] Slot {idx} verified cache reused ({cn_count} Chinese chars).")
            results["slots"].append({
                "success": True, "job_id": slot_manifest.get("job_id", "cached_disk"),
                "model": slot_manifest.get("model_id"), "terminal_state": "completed",
                "output_file": str(slot_file), "usage": {}, "reused_cache": True,
            })
            if checkpoint_store:
                checkpoint_store.checkpoint_article_stage(
                    idx, "WRITER", "COMPLETED", slot_signature,
                    [slot_file, slot_manifest_path],
                    {"job_id": slot_manifest.get("job_id"), "model_id": slot_manifest.get("model_id"),
                     "reused_cache": True},
                )
            continue

        if checkpoint_store:
            checkpoint_store.checkpoint_article_stage(
                idx, "WRITER", "RUNNING", slot_signature,
                details={"input_signature": slot_signature},
            )
        print(f"\n[Orchestrator] Dispatching Writer for Slot {idx}: {item.get('topic_name')}...")
        writer_res = run_free_writer_worker(
            project_root, item, slot_file,
            model_candidates=routes["writer"],
            catalog_source=snapshot.source,
            allow_over_limit=allow_over_limit,
            paper_bundle_path=paper_bundle_path if idx == 1 else None,
            figures_cdn_map=figures_cdn_map if idx == 1 else None,
            full_translation_path=full_translation_path if idx == 1 else None,
            translated_captions_path=translated_captions_path if idx == 1 else None,
            timeout_seconds=writer_timeout,
            resume_signature=slot_signature,
        )
        results["slots"].append(writer_res)
        if not writer_res.get("success"):
            if checkpoint_store:
                checkpoint_store.checkpoint_article_stage(
                    idx, "WRITER", "FAILED", slot_signature,
                    details={"error": writer_res.get("error", "writer failed")},
                )
            raise RuntimeError(
                f"[Option A Abort] Authorized Writer models exhausted for Slot {idx}: {writer_res.get('error')}"
            )
        if not slot_file.is_file():
            raise RuntimeError(f"[Writer Output Missing] Slot {idx} reported success but output file is absent.")
        output_text = slot_file.read_text(encoding="utf-8")
        output_chars = count_chinese_chars(output_text)
        if output_chars < req or "# " not in output_text:
            raise RuntimeError(f"[Writer Output Invalid] Slot {idx} failed deterministic structure/length validation.")
        _atomic_write_json(
            slot_manifest_path,
            {
                "slot": idx, "input_signature": slot_signature,
                "output_sha256": _sha256_bytes(slot_file.read_bytes()),
                "prompt_version": WRITER_PROMPT_VERSION,
                "model_id": writer_res.get("model"), "job_id": writer_res.get("job_id"),
                "remote_job_state": writer_res.get("terminal_state"),
                "artifact_state": writer_res.get("artifact_state", "ARTIFACT_READY_CONFIRMED"),
                "validation_status": "WRITER_OUTPUT_VALID", "chinese_char_count": output_chars,
            },
        )
        if writer_res.get("terminal_state") == "completed":
            (target_dir / f"slot{idx}.md.job.json").unlink(missing_ok=True)
        if checkpoint_store:
            checkpoint_store.checkpoint_article_stage(
                idx, "WRITER", "COMPLETED", slot_signature,
                [slot_file, slot_manifest_path],
                {"job_id": writer_res.get("job_id"), "model_id": writer_res.get("model"),
                 "reused_cache": False},
            )

    # The Reviewer result is reusable only when every reviewed input and the
    # active Reviewer route/prompt version are identical and the exact PASS
    # report still matches its recorded hash.
    review_report = target_dir / "review_report.md"
    review_manifest_path = target_dir / "review_report.manifest.json"
    review_inputs = {
        "prompt_version": "wechat-review-v2",
        "reviewer_models": [item["model_id"] for item in routes["reviewer"]],
        "slot_outputs": [
            {
                "slot": idx,
                "markdown_sha256": _sha256_bytes((target_dir / f"slot{idx}.md").read_bytes()),
                "writer_manifest_sha256": _sha256_bytes((target_dir / f"slot{idx}.manifest.json").read_bytes()),
            }
            for idx in range(1, len(bundle_plan) + 1)
        ],
        "translation_manifest_sha256": None,
    }
    if paper_bundle_path:
        translation_manifest = paper_bundle_path.parent.parent / "translation" / "translation_manifest.json"
        if translation_manifest.is_file():
            review_inputs["translation_manifest_sha256"] = _sha256_bytes(translation_manifest.read_bytes())
    review_signature = _sha256_bytes(
        json.dumps(review_inputs, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    )
    review_reused = False
    review_manifest = {}
    if review_report.is_file() and review_manifest_path.is_file():
        try:
            review_manifest = json.loads(review_manifest_path.read_text(encoding="utf-8"))
            verdicts = re.findall(
                r"(?im)^\s*AUDIT_STATUS:\s*(PASS|FAIL)\s*$",
                review_report.read_text(encoding="utf-8", errors="replace"),
            )
            review_reused = (
                review_manifest.get("input_signature") == review_signature
                and review_manifest.get("output_sha256") == _sha256_bytes(review_report.read_bytes())
                and review_manifest.get("validation_status") == "AUDIT_PASS"
                and verdicts == ["PASS"]
            )
        except (OSError, ValueError, json.JSONDecodeError):
            review_reused = False

    if review_reused:
        print("[Orchestrator] Reusing hash-verified Reviewer PASS; no duplicate Reviewer job.")
        rev_res = {
            "success": True, "job_id": review_manifest.get("job_id", "cached_disk"),
            "model": review_manifest.get("model_id"), "terminal_state": "completed",
            "report_file": str(review_report), "usage": {}, "reused_cache": True,
        }
    else:
        print("\n[Orchestrator] Dispatching Reviewer for quality assurance...")
        rev_res = run_free_reviewer_worker(
            project_root, target_dir,
            model_candidates=routes["reviewer"],
            catalog_source=snapshot.source,
            allow_over_limit=allow_over_limit,
            timeout_seconds=reviewer_timeout,
            resume_signature=review_signature,
        )
        if rev_res.get("success") and review_report.is_file():
            verdicts = re.findall(
                r"(?im)^\s*AUDIT_STATUS:\s*(PASS|FAIL)\s*$",
                review_report.read_text(encoding="utf-8", errors="replace"),
            )
            if verdicts == ["PASS"]:
                _atomic_write_json(
                    review_manifest_path,
                    {
                        "input_signature": review_signature,
                        "output_sha256": _sha256_bytes(review_report.read_bytes()),
                        "prompt_version": "wechat-review-v2",
                        "model_id": rev_res.get("model"), "job_id": rev_res.get("job_id"),
                        "validation_status": "AUDIT_PASS",
                        "inputs": review_inputs,
                    },
                )
                (target_dir / "review_report.md.job.json").unlink(missing_ok=True)
    results["reviewer"] = rev_res
    results["reviewer"]["reused_cache"] = review_reused
    return results

