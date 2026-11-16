"""OpenCode CLI Worker Orchestrator with shared Go model governance.

Python launches restricted OpenCode CLI processes directly. Worker results are
returned as final responses and persisted by the Python artifact protocol.
"""
from __future__ import annotations
import json
import os
import time
import re
import hashlib
import tempfile
import threading
from collections import Counter, deque
from pathlib import Path
from datetime import datetime

from scripts.opencode_model_catalog import ModelCatalogError, load_model_catalog
from scripts.opencode_model_router import load_model_policy, rank_models
from scripts.opencode_usage import append_usage_record
from scripts.free_model_pool import FreeModelPool, PoolDispatchResult


def dispatch_with_free_model_pool(
    dispatch_fn,
    *,
    min_wait_seconds: float = 900.0,
    poll_interval_seconds: float = 5.0,
    clock=time.monotonic,
    sleeper=time.sleep,
) -> PoolDispatchResult:
    """Orchestrator entry point that dispatches a worker task through the 3-model free pool."""
    pool = FreeModelPool(
        min_wait_seconds=min_wait_seconds,
        poll_interval_seconds=poll_interval_seconds,
        clock=clock,
        sleeper=sleeper,
    )
    return pool.run_with_pool(dispatch_fn)
from scripts.worker_artifacts import (
    worker_artifact_paths,
    consume_worker_artifact,
    worker_artifact_instruction,
    append_pending_worker_job,
    worker_artifact_is_usable,
)
from scripts.translation_validator import (
    DOI_URL_RE as _DOI_URL_RE,
    DIM_WORD_MAP as _DIM_WORD_MAP,
    MONTH_NAME_TO_NUM as _MONTH_NAME_TO_NUM,
    SCAFFOLDING_LINE_RE as _SCAFFOLDING_LINE_RE,
    TRANSLATION_NUMBER_RE as _TRANSLATION_NUMBER_RE,
    TranslationValidationResult,
    normalize_for_numeric_check as _normalize_for_numeric_check,
    validate_translation_chunk,
)

def count_chinese_chars(text: str) -> int:
    """Counts Chinese characters (CJK Unified Ideographs)."""
    return len(re.findall(r"[\u4e00-\u9fff]", text))

from scripts import opencode_cli_runner as core

HAS_OPENCODE = core.available()




_MODEL_ROUTE_CACHE: dict[str, tuple[float, tuple]] = {}
_MODEL_ROUTE_CACHE_TTL_SECONDS = 300


def _load_runtime_model_routes(project_root: str, *, force_refresh: bool = False):
    """Load one fresh Go catalogue per project and reuse it briefly within the same run."""
    root = Path(project_root).resolve()
    cache_key = str(root)
    cached = _MODEL_ROUTE_CACHE.get(cache_key)
    if cached and not force_refresh:
        loaded_at, cached_result = cached
        if time.monotonic() - loaded_at < _MODEL_ROUTE_CACHE_TTL_SECONDS:
            return cached_result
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
    if snapshot.source != "live" or not snapshot.fetched_at:
        # A cache is useful for diagnostics, but cannot authorize a model whose
        # current availability or free/paid status has not just been verified.
        raise ModelCatalogError(
            "The live OpenCode Go model catalogue could not be refreshed. "
            "A stale cached catalogue is retained for inspection only; Worker dispatch is blocked."
        )

    roles = ("translator", "writer", "reviewer", "recovery", "classification")
    routes = {role: rank_models(snapshot.models, role, policy) for role in roles}
    for candidates in routes.values():
        for candidate in candidates:
            candidate["catalog_source"] = snapshot.source
            candidate["catalog_fetched_at"] = snapshot.fetched_at
            candidate["catalog_snapshot_sha256"] = snapshot.snapshot_sha256
    result = (snapshot, policy, routes)
    _MODEL_ROUTE_CACHE[cache_key] = (time.monotonic(), result)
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
            "model_name": candidate.get("name") or model_id,
            "model_status": candidate.get("model_status", "listed"),
            "job_id": job_id,
            "state": state,
            "duration_seconds": round(max(0.0, time.monotonic() - started_at), 3),
            "catalog_source": candidate.get("catalog_source", catalog_source),
            "catalog_fetched_at": candidate.get("catalog_fetched_at"),
            "catalog_snapshot_sha256": candidate.get("catalog_snapshot_sha256"),
            "pricing_class": candidate.get("pricing_class"),
            "prices_per_million_tokens": candidate.get("prices_per_million_tokens"),
            "estimated_cost_usd": candidate.get("estimated_cost_usd"),
            "usage": usage if isinstance(usage, dict) else {},
        },
    )

TRANSLATION_PROMPT_VERSION = "academic-zh-chunk-v1"


_LAST_WORKER_DISPATCH_MONO = 0.0
_COOLDOWN_UNTIL_MONO = 0.0
# Each entry: {"ts": float, "chars": int, "tokens": int, "model_id": str, "role": str, "reconciled": bool}
_DISPATCH_HISTORY: deque[dict] = deque()
_MODEL_UNAVAILABLE_UNTIL: dict[str, tuple[float, str]] = {}
_WORKER_DISPATCH_LOCK = threading.Lock()
_RETRY_AFTER_MS_RE = re.compile(r"retryAfterMs\s*=\s*(\d+)", re.IGNORECASE)


def _reset_worker_throttle_state() -> None:
    """Reset in-memory dispatch throttle state (used by unit tests)."""
    global _LAST_WORKER_DISPATCH_MONO, _COOLDOWN_UNTIL_MONO
    with _WORKER_DISPATCH_LOCK:
        _LAST_WORKER_DISPATCH_MONO = 0.0
        _COOLDOWN_UNTIL_MONO = 0.0
        _DISPATCH_HISTORY.clear()
        _MODEL_UNAVAILABLE_UNTIL.clear()


def _usage_total_tokens(usage: dict | None) -> int:
    """Compute OpenCode Go server-metered total tokens from a usage dictionary."""
    if not isinstance(usage, dict):
        return 0
    total = 0
    for key in (
        "input_tokens",
        "output_tokens",
        "reasoning_tokens",
        "cache_read_tokens",
        "cache_write_tokens",
    ):
        val = usage.get(key)
        if isinstance(val, (int, float)) and not isinstance(val, bool) and val > 0:
            total += int(val)
    return total


def _estimate_request_tokens(
    payload_chars: int = 0,
    role: str | None = None,
    estimated_tokens: int | None = None,
) -> int:
    """Conservative pre-dispatch token estimate aligned with OpenCode Go token metering."""
    if estimated_tokens is not None:
        return max(0, int(estimated_tokens))
    chars = max(0, int(payload_chars))
    if chars == 0:
        return 0
    role_key = str(role or "").strip().lower()
    output_headroom = {
        "translator": 6000,
        "writer": 12000,
        "reviewer": 20000,
    }.get(role_key, 6000)
    return max(512, int(chars * 0.5) + output_headroom)


def _classify_worker_error(
    remote_state: str | None,
    remote_error: str | None,
    reason_code: str | None = None,
) -> dict:
    """Classify worker failures into long rate-limit, transient, empty-output, or content errors."""
    text = str(remote_error or "")
    state = str(remote_state or "").strip().lower()
    reason = str(reason_code or "").strip().upper()
    m = _RETRY_AFTER_MS_RE.search(text)
    retry_after_ms = int(m.group(1)) if m else None

    if retry_after_ms is not None and retry_after_ms > 120_000:
        try:
            max_cap = float(os.environ.get("WECHAT_MODEL_MAX_UNAVAILABLE_SECONDS", "3600.0"))
        except ValueError:
            max_cap = 3600.0
        return {
            "category": "RATE_LIMIT_LONG",
            "retryable_same_model": False,
            "model_unavailable_seconds": min(max_cap, max(120.0, retry_after_ms / 1000.0)),
            "retry_after_ms": retry_after_ms,
        }

    if re.search(r"(?i)(429|rate[-_\s]*limit|too\s+many\s+requests|quota|overloaded)", text):
        try:
            cooldown = float(os.environ.get("WECHAT_WORKER_RATE_LIMIT_COOLDOWN", "30.0"))
        except ValueError:
            cooldown = 30.0
        retry_s = (retry_after_ms / 1000.0) if retry_after_ms is not None else cooldown
        bounded = min(max(retry_s, 0.0), 60.0)
        return {
            "category": "RATE_LIMIT_TRANSIENT",
            "retryable_same_model": True,
            "model_unavailable_seconds": max(bounded, 5.0) if cooldown > 0 else 0.0,
            "retry_after_ms": retry_after_ms,
        }

    if (
        state in ("timeout", "interrupted", "outcome_unknown")
        or state.startswith("outcome_unknown")
        or re.search(
            r"(?i)(busy|temporar|try\s+again|502|503|504|unavailable|connection|reset|reschedul|econn|timed?\s*out|service\s+error)",
            text,
        )
    ):
        return {
            "category": "TRANSIENT_SERVICE",
            "retryable_same_model": True,
            "model_unavailable_seconds": 15.0,
            "retry_after_ms": retry_after_ms,
        }

    if reason == "EMPTY_OUTPUT" or (state == "failed" and not text):
        return {
            "category": "EMPTY_OUTPUT",
            "retryable_same_model": True,
            "model_unavailable_seconds": 5.0,
            "retry_after_ms": retry_after_ms,
        }

    return {
        "category": "CONTENT_OR_OTHER",
        "retryable_same_model": False,
        "model_unavailable_seconds": 0.0,
        "retry_after_ms": retry_after_ms,
    }


def _is_model_temporarily_unavailable(model_id: str) -> tuple[bool, float, str]:
    """Check whether a model is currently marked temporarily unavailable."""
    with _WORKER_DISPATCH_LOCK:
        entry = _MODEL_UNAVAILABLE_UNTIL.get(model_id)
        if not entry:
            return False, 0.0, ""
        until_mono, reason = entry
        now = time.monotonic()
        if until_mono <= now:
            _MODEL_UNAVAILABLE_UNTIL.pop(model_id, None)
            return False, 0.0, ""
        return True, until_mono - now, reason


def _order_available_candidates(candidates: list[dict]) -> list[dict]:
    """Return authorized candidates preferring currently healthy models first."""
    healthy: list[dict] = []
    short_cooldown: list[tuple[float, dict]] = []
    long_blocked: list[tuple[float, dict]] = []
    for item in candidates:
        mid = str(item.get("model_id") or "")
        blocked, rem, _ = _is_model_temporarily_unavailable(mid)
        if not blocked:
            healthy.append(item)
        elif rem <= 65.0:
            short_cooldown.append((rem, item))
        else:
            long_blocked.append((rem, item))
    if healthy:
        # Only fall back to short-cooldown models after healthy ones; skip multi-hour blocked models when healthy ones exist.
        return healthy + [pair[1] for pair in sorted(short_cooldown, key=lambda x: x[0])]
    if short_cooldown:
        return [pair[1] for pair in sorted(short_cooldown, key=lambda x: x[0])]
    return [pair[1] for pair in sorted(long_blocked, key=lambda x: x[0])]


def _note_worker_rate_limit(error_text: str | None, model_id: str | None = None) -> bool:
    """Apply bounded per-model unavailability or global cooldown on provider rate-limiting."""
    global _COOLDOWN_UNTIL_MONO
    text = str(error_text or "")
    if not text:
        return False
    info = _classify_worker_error(None, text)
    if info["category"] not in ("RATE_LIMIT_LONG", "RATE_LIMIT_TRANSIENT"):
        return False

    now = time.monotonic()
    if info["category"] == "RATE_LIMIT_LONG":
        block_s = float(info["model_unavailable_seconds"])
        with _WORKER_DISPATCH_LOCK:
            if model_id:
                _MODEL_UNAVAILABLE_UNTIL[model_id] = (now + block_s, text[:240])
                _COOLDOWN_UNTIL_MONO = max(_COOLDOWN_UNTIL_MONO, now + 2.0)
            else:
                try:
                    cooldown = float(os.environ.get("WECHAT_WORKER_RATE_LIMIT_COOLDOWN", "30.0"))
                except ValueError:
                    cooldown = 30.0
                _COOLDOWN_UNTIL_MONO = max(_COOLDOWN_UNTIL_MONO, now + max(0.0, cooldown))
        retry_ms = info.get("retry_after_ms") or 0
        print(
            f"  [模型降级] 模型 {model_id or 'unknown'} 返回超长限流等待 "
            f"(retryAfterMs={retry_ms}, ~{retry_ms / 3600000.0:.1f}h)，"
            f"已标记为暂时不可用 ({block_s:.0f}s)，立即切换其他已授权免费模型..."
        )
        return True

    try:
        cooldown = float(os.environ.get("WECHAT_WORKER_RATE_LIMIT_COOLDOWN", "30.0"))
    except ValueError:
        cooldown = 30.0
    if cooldown <= 0:
        return False
    with _WORKER_DISPATCH_LOCK:
        _COOLDOWN_UNTIL_MONO = max(_COOLDOWN_UNTIL_MONO, now + cooldown)
        if model_id:
            _MODEL_UNAVAILABLE_UNTIL[model_id] = (now + cooldown, text[:240])
    print(f"  [节流保护] 检测到上游限流信号 ({model_id or 'global'})，进入 {cooldown:.1f}s 冷却期后再继续调度...")
    return True


def _reconcile_worker_usage(model_id: str | None, usage: dict | None) -> int:
    """Update rolling 60s token accounting with actual server-reported token usage."""
    actual = _usage_total_tokens(usage)
    if actual <= 0:
        return 0
    with _WORKER_DISPATCH_LOCK:
        now = time.monotonic()
        while _DISPATCH_HISTORY and (now - _DISPATCH_HISTORY[0]["ts"]) >= 60.0:
            _DISPATCH_HISTORY.popleft()
        for entry in reversed(_DISPATCH_HISTORY):
            if not entry.get("reconciled") and (not model_id or entry.get("model_id") == model_id):
                entry["tokens"] = actual
                entry["reconciled"] = True
                return actual
    return actual


def _throttle_worker_dispatch(
    payload_chars: int = 0,
    *,
    force: bool = False,
    model_id: str | None = None,
    role: str | None = None,
    estimated_tokens: int | None = None,
) -> float:
    """Strictly serialize and pace OpenCode CLI dispatches under rolling 60s RPM and 2,000,000 TPM limits."""
    global _LAST_WORKER_DISPATCH_MONO
    client = getattr(core, "CLIENT", None)
    if not force and (client is None or client.__class__.__name__ != "OpenCodeCLIClient"):
        return 0.0
    try:
        min_interval = float(os.environ.get("WECHAT_WORKER_DISPATCH_INTERVAL", "15.0"))
    except ValueError:
        min_interval = 15.0
    try:
        max_rpm = int(os.environ.get("WECHAT_WORKER_MAX_RPM", "3"))
    except ValueError:
        max_rpm = 3
    try:
        max_chars_per_min = int(os.environ.get("WECHAT_WORKER_MAX_CHARS_PER_MIN", "0"))
    except ValueError:
        max_chars_per_min = 0
    try:
        raw_max_tpm = int(os.environ.get("WECHAT_WORKER_MAX_TPM", "2000000"))
    except ValueError:
        raw_max_tpm = 2_000_000
    try:
        safety_factor = float(os.environ.get("WECHAT_WORKER_TPM_SAFETY_FACTOR", "0.80"))
    except ValueError:
        safety_factor = 0.80
    safety_factor = min(1.0, max(0.1, safety_factor))
    effective_tpm = int(raw_max_tpm * safety_factor) if raw_max_tpm > 0 else 0
    try:
        model_max_rpm = int(os.environ.get("WECHAT_WORKER_MODEL_MAX_RPM", str(max_rpm)))
    except ValueError:
        model_max_rpm = max_rpm
    try:
        model_max_tpm = int(os.environ.get("WECHAT_WORKER_MODEL_MAX_TPM", str(effective_tpm)))
    except ValueError:
        model_max_tpm = effective_tpm

    slept_total = 0.0
    payload_size = max(0, int(payload_chars))
    req_tokens = _estimate_request_tokens(payload_chars=payload_size, role=role, estimated_tokens=estimated_tokens)
    model_key = str(model_id or "")

    with _WORKER_DISPATCH_LOCK:
        while True:
            now = time.monotonic()
            while _DISPATCH_HISTORY and (now - _DISPATCH_HISTORY[0]["ts"]) >= 60.0:
                _DISPATCH_HISTORY.popleft()

            wait_candidates: list[float] = []
            if _COOLDOWN_UNTIL_MONO > now:
                wait_candidates.append(_COOLDOWN_UNTIL_MONO - now)
            if model_key and model_key in _MODEL_UNAVAILABLE_UNTIL:
                until_mono, _ = _MODEL_UNAVAILABLE_UNTIL[model_key]
                if until_mono > now:
                    # Cap in-dispatch wait at 65s; long-blocked models are skipped by _order_available_candidates.
                    wait_candidates.append(min(65.0, until_mono - now))
                else:
                    _MODEL_UNAVAILABLE_UNTIL.pop(model_key, None)

            if min_interval > 0 and _LAST_WORKER_DISPATCH_MONO > 0:
                gap = min_interval - (now - _LAST_WORKER_DISPATCH_MONO)
                if gap > 0:
                    wait_candidates.append(gap)
            if max_rpm > 0 and len(_DISPATCH_HISTORY) >= max_rpm:
                rpm_wait = 60.05 - (now - _DISPATCH_HISTORY[0]["ts"])
                if rpm_wait > 0:
                    wait_candidates.append(rpm_wait)
            if max_chars_per_min > 0 and _DISPATCH_HISTORY:
                recent_chars = sum(item["chars"] for item in _DISPATCH_HISTORY)
                if recent_chars > 0 and (recent_chars + payload_size) > max_chars_per_min:
                    char_wait = 60.05 - (now - _DISPATCH_HISTORY[0]["ts"])
                    if char_wait > 0:
                        wait_candidates.append(char_wait)
            if effective_tpm > 0 and _DISPATCH_HISTORY:
                recent_tokens = sum(item["tokens"] for item in _DISPATCH_HISTORY)
                if recent_tokens > 0 and (recent_tokens + req_tokens) > effective_tpm:
                    tpm_wait = 60.05 - (now - _DISPATCH_HISTORY[0]["ts"])
                    if tpm_wait > 0:
                        wait_candidates.append(tpm_wait)

            if model_key:
                model_entries = [item for item in _DISPATCH_HISTORY if item.get("model_id") == model_key]
                if model_max_rpm > 0 and len(model_entries) >= model_max_rpm:
                    m_rpm_wait = 60.05 - (now - model_entries[0]["ts"])
                    if m_rpm_wait > 0:
                        wait_candidates.append(m_rpm_wait)
                if model_max_tpm > 0 and model_entries:
                    m_tokens = sum(item["tokens"] for item in model_entries)
                    if m_tokens > 0 and (m_tokens + req_tokens) > model_max_tpm:
                        m_tpm_wait = 60.05 - (now - model_entries[0]["ts"])
                        if m_tpm_wait > 0:
                            wait_candidates.append(m_tpm_wait)

            wait_for = max(wait_candidates, default=0.0)
            if wait_for <= 0:
                recorded_now = time.monotonic()
                _LAST_WORKER_DISPATCH_MONO = recorded_now
                _DISPATCH_HISTORY.append({
                    "ts": recorded_now,
                    "chars": payload_size,
                    "tokens": req_tokens,
                    "model_id": model_key,
                    "role": str(role or ""),
                    "reconciled": False,
                })
                return slept_total

            if wait_for >= 1.0:
                recent_tok_sum = sum(i["tokens"] for i in _DISPATCH_HISTORY)
                print(
                    f"  [节流控制] 遵守受控并发与 2M TPM 上限: 等待 {wait_for:.1f}s "
                    f"(近60s请求={len(_DISPATCH_HISTORY)}/{max_rpm}, "
                    f"Token={recent_tok_sum}/{effective_tpm} [上限 {raw_max_tpm}])..."
                )
            time.sleep(wait_for)
            slept_total += wait_for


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
            chunks.append("\n\n".join(buffer))
            buffer = []
            buffer_len = 0

    for paragraph in paragraphs:
        if not paragraph.strip():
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
                if piece:
                    chunks.append(piece)
                start = end
            continue
        added = len(paragraph) + (2 if buffer else 0)
        if buffer and buffer_len + added > max_chars:
            flush()
        buffer.append(paragraph)
        buffer_len += len(paragraph) + (2 if len(buffer) > 1 else 0)
    flush()
    # Rebalance paragraph-break splits that cut mid-sentence (e.g., spurious PDF '\n\n')
    for idx in range(len(chunks) - 1):
        cur = chunks[idx].rstrip()
        if not re.search(
            r"(?:,|;|:|\b(?:of|in|at|to|for|with|by|and|or|the|a|an|that|which|from|as|on|is|was|are|were))$",
            cur,
        ):
            continue
        last_cut = max(
            (cur.rfind(mark) for mark in (". ", ".\n", "? ", "?\n", "! ", "!\n", "。", "？", "！")),
            default=-1,
        )
        if last_cut <= 0:
            continue
        split_at = last_cut + 1
        head = cur[:split_at].rstrip()
        moved = cur[split_at:].lstrip()
        if head and moved and len(moved) + 2 + len(chunks[idx + 1]) <= max_chars:
            chunks[idx] = head
            chunks[idx + 1] = f"{moved}\n\n{chunks[idx + 1].lstrip()}"
    return chunks


def _resolve_figure_caption(figure: dict, source_text: str) -> str:
    """Return a figure's full caption, recovering cross-column continuations from extracted text if truncated."""
    base_cap = " ".join((figure.get("full_caption") or "").split())
    if not base_cap or not source_text:
        return base_cap
    allowed = [str(s).strip() for s in figure.get("subpanels_detected", []) if str(s).strip()]
    missing_tail = bool(allowed) and not re.search(
        rf"(?:^|[^A-Za-z0-9]){re.escape(allowed[-1])}(?:[^A-Za-z0-9]|$)",
        base_cap,
    )
    incomplete_ending = not re.search(r"[.!?)]$", base_cap)
    if not (missing_tail or incomplete_ending):
        return base_cap

    tail_tokens = base_cap.split()[-8:]
    if len(tail_tokens) < 3:
        return base_cap
    tail_pattern = r"\s+".join(re.escape(tok) for tok in tail_tokens)
    fig_id = int(figure.get("fig_id", figure.get("fig_num", 0)))
    fig_start_match = re.search(rf"(?:Fig\.?|Figure)\s*{fig_id}\b", source_text)
    search_offset = fig_start_match.start() if fig_start_match else 0
    match = re.search(tail_pattern, source_text[search_offset:])
    if not match:
        return base_cap

    remainder = source_text[search_offset + match.end() :]
    page_break = re.search(
        r"\n\s*##\s*---\s*Page\b|\n\s*(?:Fig\.?|Figure)\s*\d+\s*[|.:]",
        remainder,
    )
    if page_break:
        remainder = remainder[: page_break.start()]
    remainder = remainder.strip()
    if not remainder:
        return base_cap

    extra_blocks: list[str] = []
    prev_incomplete = incomplete_ending
    allowed_set = set(allowed)
    for block in re.split(r"\n[ \t]*\n", remainder):
        cleaned_block = " ".join(block.split())
        if not cleaned_block:
            continue
        is_subpanel_cont = bool(
            allowed_set
            and re.match(rf"^({'|'.join(re.escape(s) for s in allowed_set)})(?:\s|[,.\)])", cleaned_block)
        )
        is_caption_note = bool(
            re.match(
                r"^(?:Experimental conditions|The experimental data|Error bars|Scale bars?|Data are|Source data)\b",
                cleaned_block,
                re.IGNORECASE,
            )
        )
        if extra_blocks and not prev_incomplete and not is_subpanel_cont and not is_caption_note:
            break
        extra_blocks.append(cleaned_block)
        prev_incomplete = not re.search(r"[.!?)]$", cleaned_block)
        if re.search(r"Source data for Fig\.?\s*\d+[^.]*\.\s*$", cleaned_block, re.IGNORECASE):
            break
    if not extra_blocks:
        return base_cap
    return f"{base_cap} {' '.join(extra_blocks)}"


def _translation_chunk_is_valid(source_text: str, translated_text: str) -> bool:
    return validate_translation_chunk(source_text, translated_text).is_valid


def _build_initial_translation_prompt(
    *,
    asset_name: str,
    chunk_id: str,
    output_path: Path,
    artifact_instruction: str,
    source_chunk: str,
    prior_diagnostic_hint: str = "",
) -> str:
    hint_block = ""
    if prior_diagnostic_hint:
        hint_block = (
            "\nCRITICAL WARNING FROM PRIOR ATTEMPT FAILURE (DO NOT REPEAT THESE ERRORS):\n"
            f"{prior_diagnostic_hint}\n"
        )
    return f"""[ROLE: TRANSLATOR] [TASK: COMPLETE ACADEMIC CHUNK TRANSLATION]
Translate the complete source chunk below into precise, natural Chinese academic language.

Non-negotiable rules:
- Translate or preserve EVERY line in the source chunk in order, including headings, author names, institutional affiliations, footnotes, dates, acknowledgments, and reference entries. Do not omit or skip any paragraph or footnote.
- Preserve paragraph order, headings, logical relations, uncertainty and limitations.
- Preserve all numeric values, effective digits, signs, units, variables, chemical formulae, subscripts/superscripts, equations, citation numbers, DOIs, and reference numbers verbatim.
- When translating month names (e.g., January, October), write them in Chinese characters (一月、十月) rather than converting them into Arabic numerals.
- Preserve all citation markers and Figure/Table/Scheme/Equation identifiers.
- Keep technical terms consistent. Retain standard acronyms where appropriate and translate their surrounding explanation.
- If a source span is unreadable or genuinely ambiguous, mark it clearly as [原文无法辨认/需核验]; never invent replacement content.
- Output only the Chinese translation. Do not add commentary, a summary, or a preface.
{hint_block}
Asset: {asset_name}
Chunk ID: {chunk_id}
Supervisor output: {output_path.resolve()} (do not write to this path)

{artifact_instruction}

SOURCE CHUNK BEGIN
{source_chunk}
SOURCE CHUNK END

Return the complete translation as your final assistant response, exactly as requested above. Do not use shell commands or write files.
"""


_PATCH_BLOCK_RE = re.compile(
    r"<<<PATCH_START>>>\s*<<<FIND>>>\n?(.*?)\n?<<<REPLACE>>>\n?(.*?)\n?<<<PATCH_END>>>",
    re.DOTALL,
)


def _apply_surgical_patches(base_draft: str, worker_output: str) -> tuple[str, int]:
    """Apply <<<FIND>>>/<<<REPLACE>>> patch blocks to base_draft when emitted by repair Worker."""
    if not base_draft or "<<<PATCH_START>>>" not in (worker_output or ""):
        return worker_output, 0
    patched = base_draft
    applied = 0
    for m in _PATCH_BLOCK_RE.finditer(worker_output):
        find_text = m.group(1)
        replace_text = m.group(2)
        if not find_text:
            continue
        if find_text in patched:
            patched = patched.replace(find_text, replace_text, 1)
            applied += 1
        elif find_text.strip() and find_text.strip() in patched:
            patched = patched.replace(find_text.strip(), replace_text.strip(), 1)
            applied += 1
    if applied > 0:
        return patched, applied
    return worker_output, 0


def _build_repair_translation_prompt(
    *,
    asset_name: str,
    chunk_id: str,
    output_path: Path,
    artifact_instruction: str,
    source_chunk: str,
    candidate_draft: str,
    validation: TranslationValidationResult,
    repair_round: int,
) -> str:
    return f"""[ROLE: TRANSLATOR] [TASK: TARGETED TRANSLATION REPAIR (ROUND {repair_round})]
Your task is to make surgical repairs ONLY to the problematic lines/sentences in the previous Chinese translation below. Do NOT re-translate or duplicate unaffected paragraphs or captions.

Exact validation failures detected in the previous draft:
{validation.format_repair_instructions()}

Non-negotiable repair rules:
- Compare the SOURCE CHUNK against the PREVIOUS DRAFT carefully and fix EVERY listed issue.
- Restore every omitted number, percentage, unit, DOI, citation marker, and Figure/Table/Equation identifier verbatim.
- Remove any duplicated figure caption or duplicated numeric token if it was accidentally repeated.
- Translate every untranslated English prose span into natural Chinese academic language (do not leave English body/caption paragraphs untranslated).
- Prefer outputting surgical patch blocks covering ONLY the lines/paragraphs that need fixing:
  <<<PATCH_START>>>
  <<<FIND>>>
  exact substring copied verbatim from PREVIOUS DRAFT
  <<<REPLACE>>>
  corrected Chinese text
  <<<PATCH_END>>>
  (If more than half of the draft is missing or corrupted, output the complete corrected Chinese translation instead.)
- Do not add commentary, apologies, or a preface.

Asset: {asset_name}
Chunk ID: {chunk_id}
Supervisor output: {output_path.resolve()} (do not write to this path)

{artifact_instruction}

SOURCE CHUNK BEGIN
{source_chunk}
SOURCE CHUNK END

PREVIOUS DRAFT BEGIN
{candidate_draft}
PREVIOUS DRAFT END

Return ONLY the surgical patch block(s) (or complete corrected Chinese translation if severely truncated) as your final assistant response. Do not use shell commands or write files.
"""


def _save_failed_translation_diagnostic(
    *,
    diagnostics_root: Path,
    chunk_id: str,
    attempt_seq: int,
    attempt_kind: str,
    model_id: str,
    job_id: str | None,
    session_id: str | None,
    remote_state: str | None,
    remote_error: str | None,
    candidate_text: str,
    validation: TranslationValidationResult,
    usage: dict | None,
    next_action: str,
    source_chunk: str | None = None,
    error_category: str | None = None,
) -> Path:
    safe_model = re.sub(r"[^A-Za-z0-9_.-]", "_", str(model_id or "unknown"))
    chunk_diag_dir = diagnostics_root / chunk_id
    chunk_diag_dir.mkdir(parents=True, exist_ok=True)
    if source_chunk is not None:
        src_diag_path = chunk_diag_dir / "source_chunk.txt"
        if not src_diag_path.is_file():
            _atomic_write_text(src_diag_path, source_chunk)
    stem = f"attempt_{attempt_seq:02d}_{attempt_kind}_{safe_model}"
    draft_path = chunk_diag_dir / f"{stem}.zh.md"
    report_path = chunk_diag_dir / f"{stem}.validation.json"
    if candidate_text:
        _atomic_write_text(draft_path, candidate_text)
    _atomic_write_json(
        report_path,
        {
            "chunk_id": chunk_id,
            "attempt_seq": attempt_seq,
            "attempt_kind": attempt_kind,
            "model_id": model_id,
            "job_id": job_id,
            "session_id": session_id,
            "remote_state": remote_state,
            "remote_error": remote_error,
            "error_category": error_category,
            "output_exists": bool(candidate_text.strip()),
            "candidate_draft_path": str(draft_path) if candidate_text else None,
            "source_chunk_path": str(chunk_diag_dir / "source_chunk.txt") if source_chunk is not None else None,
            "validation": validation.to_dict(),
            "usage": usage if isinstance(usage, dict) else {},
            "next_action": next_action,
            "recorded_at": datetime.now().astimezone().isoformat(),
        },
    )
    return report_path


def _execute_translation_attempt(
    *,
    project_root: str,
    asset_name: str,
    chunk_id: str,
    source_chunk: str,
    source_input_sha: str,
    attempt_input_sig: str,
    output_path: Path,
    progress_path: Path,
    new_records: list[dict],
    candidate: dict,
    attempt_index: int,
    attempt_kind: str,
    repair_round: int,
    worker_slot: str,
    prompt: str,
    catalog_source: str,
    allow_over_limit: bool,
    timeout_seconds: int,
    active_resume: dict | None = None,
    base_draft_for_patch: str | None = None,
) -> dict:
    """Run or resume one bounded Translator Worker attempt and validate its result."""
    model_id = candidate["model_id"]
    resuming_job = bool(active_resume and active_resume.get("model_id") == model_id)
    attempt_started = time.monotonic()
    job_id = active_resume.get("job_id") if resuming_job else None
    terminal: dict = {}
    artifact_paths = worker_artifact_paths(output_path)
    base_draft_path_str = None
    base_draft_sha256 = None
    if base_draft_for_patch and not resuming_job:
        base_snap = output_path.with_name(f"{output_path.name}.repair_base.{attempt_input_sig[:12]}.zh.md")
        _atomic_write_text(base_snap, base_draft_for_patch)
        base_draft_sha256 = _sha256_bytes(base_snap.read_bytes())
        base_draft_path_str = str(base_snap)
    elif resuming_job and not base_draft_for_patch and (active_resume or {}).get("attempt_kind") == "repair":
        snap_p = (active_resume or {}).get("base_draft_path")
        snap_sha = (active_resume or {}).get("base_draft_sha256")
        if snap_p and Path(snap_p).is_file():
            snap_bytes = Path(snap_p).read_bytes()
            if snap_sha and _sha256_bytes(snap_bytes) != snap_sha:
                raise RuntimeError(
                    f"BASE_DRAFT_HASH_MISMATCH: repair base snapshot {snap_p} does not match expected sha256 {snap_sha}"
                )
            base_draft_for_patch = snap_bytes.decode("utf-8", errors="replace")
            base_draft_path_str = snap_p
            base_draft_sha256 = snap_sha
        else:
            raise RuntimeError(
                f"BASE_DRAFT_MISSING_FOR_PATCH: repair chunk {chunk_id} (job {job_id}) has no persisted base draft snapshot."
            )

    if not resuming_job:
        output_path.unlink(missing_ok=True)
        for artifact_path in artifact_paths.values():
            artifact_path.unlink(missing_ok=True)

    starting_record = {
        "chunk_id": chunk_id,
        "input_sha256": source_input_sha,
        "attempt_input_sha": attempt_input_sig,
        "output_path": str(output_path),
        "model_id": model_id,
        "attempt": attempt_index,
        "attempt_kind": attempt_kind,
        "repair_round": repair_round,
        "worker_slot": worker_slot,
        "state": "starting",
    }
    if base_draft_path_str:
        starting_record["base_draft_path"] = base_draft_path_str
        starting_record["base_draft_sha256"] = base_draft_sha256

    try:
        if not resuming_job:
            _atomic_write_json(progress_path, {
                "schema_version": 1, "asset_name": asset_name,
                "prompt_version": TRANSLATION_PROMPT_VERSION,
                "chunks": new_records + [starting_record],
            })
            _throttle_worker_dispatch(payload_chars=len(prompt), model_id=model_id, role="translator")
            start_result = core.CLIENT.start_worker(
                raw_root=project_root,
                role="translator",
                task=prompt,
                model_id=model_id,
                worker_slot=worker_slot,
                session_strategy="new",
                allow_over_limit=allow_over_limit,
                artifact_path=str(output_path),
                input_signature=attempt_input_sig,
            )
            job_id = start_result.get("job_id")
            if not job_id:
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
                    "inspect the saved local CLI job record before any retry."
                )
            running_record = {
                **starting_record,
                "job_id": job_id,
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

        deadline = time.monotonic() + max(10, timeout_seconds)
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
                    poll_interval=5.0,
                )
                state = wait_result.get("state") or wait_result.get("terminal_state")
                session_id = wait_result.get("session_id") or wait_result.get("sessionId")
                if session_id:
                    running_record["session_id"] = session_id
                retry_delay = 1.0
            except Exception as exc:
                state = f"OUTCOME_UNKNOWN: {type(exc).__name__}: {str(exc)[:240]}"
                artifact_receipt = consume_worker_artifact(
                    output_path, role="translator", model_id=model_id,
                    input_signature=attempt_input_sig, job_id=job_id,
                    remote_job_state=state,
                    session_id=running_record.get("session_id"),
                )
                candidate_text = output_path.read_text(
                    encoding="utf-8", errors="replace"
                ) if output_path.is_file() else ""
                if base_draft_for_patch and candidate_text:
                    candidate_text, _ = _apply_surgical_patches(base_draft_for_patch, candidate_text)
                if artifact_receipt and validate_translation_chunk(source_chunk, candidate_text).is_valid:
                    break
                time.sleep(min(retry_delay, max(0.0, deadline - time.monotonic())))
                retry_delay = min(10.0, retry_delay * 2.0)
                continue

            artifact_receipt = consume_worker_artifact(
                output_path, role="translator", model_id=model_id,
                input_signature=attempt_input_sig, job_id=job_id, remote_job_state=state,
                session_id=running_record.get("session_id"),
            )
            candidate_text = output_path.read_text(
                encoding="utf-8", errors="replace"
            ) if output_path.is_file() else ""
            if base_draft_for_patch and candidate_text:
                candidate_text, _ = _apply_surgical_patches(base_draft_for_patch, candidate_text)
            artifact_ok = bool(
                artifact_receipt and validate_translation_chunk(source_chunk, candidate_text).is_valid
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
                        input_signature=attempt_input_sig, job_id=job_id, remote_job_state=state,
                        session_id=running_record.get("session_id"),
                    )
                break
            if artifact_ok:
                break
            if state == "outcome_unknown":
                break

        translated_text = output_path.read_text(encoding="utf-8", errors="replace") if output_path.is_file() else ""
        if base_draft_for_patch and translated_text:
            patched_text, patches_applied = _apply_surgical_patches(base_draft_for_patch, translated_text)
            if patches_applied > 0:
                translated_text = patched_text
                _atomic_write_text(output_path, translated_text)
                if isinstance(artifact_receipt, dict):
                    artifact_receipt = dict(artifact_receipt)
                    artifact_receipt["output_sha256"] = _sha256_bytes(output_path.read_bytes())
                    artifact_receipt["surgical_patches_applied"] = patches_applied
        usage = terminal.get("usage_so_far", terminal.get("usage", {}))
        _reconcile_worker_usage(model_id, usage)
        remote_error = terminal.get("error")
        validation = validate_translation_chunk(source_chunk, translated_text)
        usable = worker_artifact_is_usable(
            artifact_receipt,
            content_valid=validation.is_valid,
            output_sha256=(_sha256_bytes(output_path.read_bytes()) if output_path.is_file() else None),
            remote_job_state=state,
        )
        if usable:
            output_sha = _sha256_bytes(translated_text.encode("utf-8"))
            remote_confirmed = state == "completed"
            if not remote_confirmed:
                append_pending_worker_job(project_root, {
                    "role": "translator", "model_id": model_id, "job_id": job_id,
                    "session_id": running_record.get("session_id"),
                    "input_signature": attempt_input_sig, "output_path": str(output_path),
                    "receipt_path": str(artifact_paths["receipt"]),
                    "remote_job_state": state or "UNKNOWN",
                })
            _record_model_attempt(
                project_root, "translator", model_id, job_id,
                "completed" if remote_confirmed else "artifact_ready_unconfirmed",
                attempt_started, catalog_source, candidate, usage,
            )
            return {
                "valid": True,
                "record": {
                    "chunk_id": chunk_id,
                    "input_sha256": source_input_sha,
                    "output_sha256": output_sha,
                    "output_path": str(output_path),
                    "model_id": model_id,
                    "job_id": job_id,
                    "session_id": running_record.get("session_id"),
                    "attempt": attempt_index,
                    "attempt_kind": attempt_kind,
                    "repair_round": repair_round,
                    "state": "complete" if remote_confirmed else "artifact_ready_unconfirmed",
                    "remote_job_state": state or "UNKNOWN",
                    "artifact_state": "ARTIFACT_READY_CONFIRMED" if remote_confirmed else "ARTIFACT_READY_UNCONFIRMED",
                    "usage": usage if isinstance(usage, dict) else {},
                },
                "validation": validation,
                "candidate_text": translated_text,
                "usage": usage,
            }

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

        # Isolate failed candidate output away from official cache and clean up staging artifacts.
        output_path.unlink(missing_ok=True)
        for artifact_path in artifact_paths.values():
            artifact_path.unlink(missing_ok=True)

        error_info = _classify_worker_error(state, remote_error, validation.reason_code)
        _record_model_attempt(
            project_root, "translator", model_id, job_id,
            f"{state or 'timeout'}_{validation.reason_code.lower()}",
            attempt_started, catalog_source, candidate, usage,
        )
        if job_id:
            try:
                core.CLIENT.cancel_worker(job_id=job_id, raw_root=project_root)
            except Exception:
                pass
        _note_worker_rate_limit(remote_error, model_id=model_id)
        return {
            "valid": False,
            "model_id": model_id,
            "job_id": job_id,
            "session_id": running_record.get("session_id"),
            "remote_state": state,
            "remote_error": remote_error,
            "error_info": error_info,
            "candidate_text": translated_text,
            "validation": validation,
            "usage": usage if isinstance(usage, dict) else {},
        }
    except Exception as exc:
        import traceback as _tb
        orig_exc_summary = f"{type(exc).__name__}: {exc}"
        orig_tb = _tb.format_exc()
        print(f"[Translator Exception] chunk={chunk_id} job_id={job_id} error={orig_exc_summary}\n{orig_tb}", flush=True)
        if job_id:
            try:
                _atomic_write_json(progress_path, {
                    "schema_version": 1, "asset_name": asset_name,
                    "prompt_version": TRANSLATION_PROMPT_VERSION,
                    "chunks": new_records + [{
                        **running_record,
                        "state": "outcome_unknown",
                        "last_exception": orig_exc_summary,
                        "last_traceback": orig_tb,
                    }],
                })
            except Exception as checkpoint_exc:
                raise RuntimeError(
                    f"Translator job {job_id} exists but its checkpoint could not be persisted "
                    f"(original error: {orig_exc_summary}); inspect the saved local CLI job record before any retry."
                ) from checkpoint_exc
            _record_model_attempt(
                project_root, "translator", model_id, job_id, "outcome_unknown",
                attempt_started, catalog_source, candidate,
            )
            raise RuntimeError(
                f"Translator job {job_id} may still be active after an exception ({orig_exc_summary}); "
                "resume this exact job instead of dispatching a duplicate."
            ) from exc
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
            "inspect the saved local CLI job record before any retry."
        ) from exc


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
    forced_chunk_ids: set[str] | None = None,
    reviewer_feedback: dict[str, str] | None = None,
) -> tuple[str, list[dict]]:
    chunks = _split_translation_chunks(source_text)
    if not chunks:
        return "", []

    progress_path = output_dir / "chunks_manifest.json"
    diagnostics_root = output_dir.parent / "diagnostics"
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
    total_chunks = len(chunks)
    slot_scope = _sha256_bytes(str(output_dir.resolve()).encode("utf-8"))[:8]
    max_repairs_per_chunk = max(3, len(model_candidates))
    max_total_attempts_per_chunk = max(len(model_candidates) * 3, len(model_candidates) + max_repairs_per_chunk)

    for index, source_chunk in enumerate(chunks, 1):
        input_sha = _sha256_bytes(source_chunk.encode("utf-8"))
        chunk_id = f"{asset_name}_{index:04d}_{input_sha[:10]}"
        output_path = output_dir / f"{chunk_id}.zh.md"
        old = previous.get(chunk_id)
        force_this_chunk = bool(forced_chunk_ids and chunk_id in forced_chunk_ids)

        existing_valid_draft = ""
        if old and old.get("input_sha256") == input_sha and output_path.is_file():
            existing_text = output_path.read_text(encoding="utf-8", errors="replace")
            output_sha = _sha256_bytes(existing_text.encode("utf-8"))
            if (
                old.get("output_sha256") == output_sha
                and validate_translation_chunk(source_chunk, existing_text).is_valid
            ):
                if not force_this_chunk:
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
                    print(f"  [Translator] Reusing verified chunk {chunk_id} ({index}/{total_chunks})")
                    continue
                existing_valid_draft = existing_text

        active_resume = old if (
            not force_this_chunk
            and old and old.get("input_sha256") == input_sha
            and old.get("state") in {"starting", "running", "outcome_unknown", "artifact_ready_unconfirmed"}
        ) else None
        if active_resume and not active_resume.get("job_id"):
            raise RuntimeError(
                f"Translation chunk {chunk_id} has an interrupted worker-start intent without a job_id. "
                "Reconcile the saved local OpenCode CLI job record before dispatching another task."
            )
        if active_resume and active_resume.get("model_id") not in {x.get("model_id") for x in model_candidates}:
            raise RuntimeError(
                f"Translation chunk {chunk_id} has an in-flight job on a model no longer in the authorized route."
            )

        chunk_deadline = time.monotonic() + max(timeout_seconds, 600)
        attempt_history: list[dict] = list((old or {}).get("attempts_history", []) if old and old.get("input_sha256") == input_sha else [])
        prior_failed_models = {
            item.get("model_id"): item
            for item in attempt_history
            if isinstance(item, dict) and item.get("attempt_kind") == "initial"
        }
        repair_count = sum(
            1 for item in attempt_history
            if isinstance(item, dict) and item.get("attempt_kind") == "repair"
        )
        total_attempts = 0
        def _try_recover_from_diagnostics(
            *,
            diagnostics_root: Path,
            chunk_id: str,
            source_chunk: str,
            input_sha: str,
            output_path: Path,
            old_record: dict | None,
            attempt_history: list[dict],
        ) -> dict | None:
            """Safely reuse a verified historical attempt from diagnostics/<chunk_id>/
            only when source_chunk hash matches, output is non-empty, and current
            validate_translation_chunk() passes. Prefers earliest valid initial attempt."""
            chunk_diag_dir = diagnostics_root / chunk_id
            if not chunk_diag_dir.is_dir():
                return None

            src_diag_path = chunk_diag_dir / "source_chunk.txt"
            source_verified = bool(old_record and old_record.get("input_sha256") == input_sha)
            if src_diag_path.is_file():
                diag_src_sha = _sha256_bytes(src_diag_path.read_text(encoding="utf-8", errors="replace").encode("utf-8"))
                if diag_src_sha != input_sha:
                    return None
                source_verified = True
            if not source_verified:
                return None

            candidates: list[tuple[int, int, str, Path]] = []
            for p in chunk_diag_dir.glob("attempt_*.zh.md"):
                m = re.match(r"^attempt_(\d+)_(initial|repair)_(.+)\.zh\.md$", p.name)
                if not m:
                    continue
                seq = int(m.group(1))
                kind_rank = 0 if m.group(2) == "initial" else 1
                candidates.append((kind_rank, seq, p.name, p))
            candidates.sort(key=lambda x: (x[0], x[1], x[2]))

            for _, _, _, cand_path in candidates:
                text = cand_path.read_text(encoding="utf-8", errors="replace").strip()
                if not text:
                    continue
                recheck = validate_translation_chunk(source_chunk, text)
                if not recheck.is_valid:
                    continue
                _atomic_write_text(output_path, text + "\n")
                out_sha = _sha256_bytes((text + "\n").encode("utf-8"))
                model_id = None
                val_json_path = cand_path.with_suffix("").with_suffix(".validation.json")
                if val_json_path.is_file():
                    try:
                        model_id = json.loads(val_json_path.read_text(encoding="utf-8")).get("model_id")
                    except Exception:
                        model_id = None
                return {
                    "chunk_id": chunk_id,
                    "state": "completed",
                    "input_sha256": input_sha,
                    "output_path": str(output_path),
                    "output_sha256": out_sha,
                    "model_id": model_id or "diagnostics-recovered",
                    "reused_from_diagnostics": True,
                    "reused_candidate": str(cand_path),
                    "recovery_count": len(attempt_history),
                    "repair_count": 0,
                    "attempts_history": attempt_history,
                }
            return None


        success_record = None
        if active_resume is None and not force_this_chunk:
            success_record = _try_recover_from_diagnostics(
                diagnostics_root=diagnostics_root,
                chunk_id=chunk_id,
                source_chunk=source_chunk,
                input_sha=input_sha,
                output_path=output_path,
                old_record=old,
                attempt_history=attempt_history,
            )
            if success_record is not None:
                print(
                    f"  [Translator] Reused verified historical diagnostics for {chunk_id} "
                    f"({index}/{total_chunks}) from {Path(success_record['reused_candidate']).name}"
                )
        last_validation_hint = (reviewer_feedback or {}).get(chunk_id, "")
        best_candidate_draft = existing_valid_draft
        best_validation: TranslationValidationResult | None = (
            TranslationValidationResult(
                is_valid=False,
                reason_code="REVIEWER_FEEDBACK",
                summary=last_validation_hint[:300] or "Translation Reviewer requested targeted revision.",
            )
            if force_this_chunk and existing_valid_draft and last_validation_hint
            else None
        )

        ordered_candidates = (
            model_candidates
            if active_resume is not None
            else _order_available_candidates(model_candidates)
        )
        transient_retry_pool: list[dict] = []

        def _run_candidate_pass(candidate_list: list[dict], *, pass_num: int) -> None:
            nonlocal active_resume, repair_count, total_attempts, success_record
            nonlocal last_validation_hint, best_candidate_draft, best_validation
            for attempt_index, candidate in enumerate(candidate_list, 1):
                if success_record is not None or total_attempts >= max_total_attempts_per_chunk or time.monotonic() >= chunk_deadline:
                    break
                model_id = candidate["model_id"]
                resuming_job = bool(active_resume and active_resume.get("model_id") == model_id)
                if active_resume and not resuming_job:
                    continue

                if not resuming_job and pass_num == 1:
                    blocked, rem_s, block_reason = _is_model_temporarily_unavailable(model_id)
                    if blocked and rem_s > 65.0 and any(
                        not _is_model_temporarily_unavailable(c["model_id"])[0]
                        for c in candidate_list
                    ):
                        print(
                            f"  [模型跳过] {asset_name} 块 {index}/{total_chunks} ({chunk_id}) | "
                            f"模型={model_id} 暂时不可用 (剩余 ~{rem_s:.0f}s: {block_reason[:80]})，切换下一个已授权模型。"
                        )
                        continue

                # If Reviewer flagged an already-valid draft, go directly to surgical repair on the primary healthy model.
                if force_this_chunk and best_candidate_draft and best_validation is not None and repair_count < max_repairs_per_chunk:
                    outcome = None
                else:
                    prev_failed = prior_failed_models.get(model_id) if (pass_num == 1 and not resuming_job and not force_this_chunk) else None
                    skip_blind_initial = bool(
                        prev_failed
                        and prev_failed.get("remote_state") == "completed"
                        and prev_failed.get("candidate_draft_path")
                        and Path(str(prev_failed["candidate_draft_path"])).is_file()
                    )

                    outcome = None
                    if skip_blind_initial:
                        saved_draft_path = Path(str(prev_failed["candidate_draft_path"]))
                        saved_draft = saved_draft_path.read_text(encoding="utf-8", errors="replace")
                        recheck = validate_translation_chunk(source_chunk, saved_draft)
                        if not recheck.is_valid and not best_candidate_draft:
                            best_candidate_draft = saved_draft
                            best_validation = recheck
                            last_validation_hint = recheck.format_repair_instructions()
                        # Phase 1: skip already-attempted initial model; do not run repair until all authorized models have initial attempts.
                        continue
                    else:
                        total_attempts += 1
                        remaining_budget = max(30, int(chunk_deadline - time.monotonic()))
                        worker_slot = (
                            str(active_resume.get("worker_slot") or "")
                            if resuming_job
                            else f"translator_{asset_name}_{index}_{slot_scope}"
                        )
                        attempt_sig = (
                            str(active_resume.get("attempt_input_sha") or input_sha)
                            if resuming_job
                            else (
                                _sha256_bytes(f"{input_sha}:avoid:{len(attempt_history)}:{model_id}".encode("utf-8"))
                                if (last_validation_hint or pass_num > 1 or force_this_chunk)
                                else input_sha
                            )
                        )
                        artifact_instruction = worker_artifact_instruction(
                            role="translator", model_id=model_id,
                            input_signature=attempt_sig, final_path=output_path,
                        )
                        prompt = _build_initial_translation_prompt(
                            asset_name=asset_name,
                            chunk_id=chunk_id,
                            output_path=output_path,
                            artifact_instruction=artifact_instruction,
                            source_chunk=source_chunk,
                            prior_diagnostic_hint=last_validation_hint,
                        )
                        print(
                            f"  [翻译进度] {asset_name} 块 {index}/{total_chunks} ({chunk_id}) | "
                            f"模型={model_id} | 状态={'恢复作业' if resuming_job else ('重试翻译' if pass_num > 1 else '开始翻译')} | 自动恢复次数={repair_count}"
                        )
                        outcome = _execute_translation_attempt(
                            project_root=project_root,
                            asset_name=asset_name,
                            chunk_id=chunk_id,
                            source_chunk=source_chunk,
                            source_input_sha=input_sha,
                            attempt_input_sig=attempt_sig,
                            output_path=output_path,
                            progress_path=progress_path,
                            new_records=new_records,
                            candidate=candidate,
                            attempt_index=attempt_index,
                            attempt_kind=str(active_resume.get("attempt_kind") or "initial") if resuming_job else "initial",
                            repair_round=int(active_resume.get("repair_round") or 0) if resuming_job else 0,
                            worker_slot=worker_slot,
                            prompt=prompt,
                            catalog_source=catalog_source,
                            allow_over_limit=allow_over_limit,
                            timeout_seconds=min(timeout_seconds, remaining_budget),
                            active_resume=active_resume if resuming_job else None,
                        )
                        if resuming_job:
                            active_resume = None
                        if outcome["valid"]:
                            success_record = dict(outcome["record"])
                            success_record["recovery_count"] = len(attempt_history)
                            success_record["repair_count"] = repair_count
                            success_record["attempts_history"] = attempt_history
                            print(
                                f"  [翻译进度] {asset_name} 块 {index}/{total_chunks} ({chunk_id}) | "
                                f"模型={model_id} | 状态=校验通过 | 自动恢复次数={len(attempt_history)}"
                            )
                            break

                        validation = outcome["validation"]
                        candidate_text = outcome["candidate_text"]
                        err_info = outcome.get("error_info") or _classify_worker_error(
                            outcome.get("remote_state"), outcome.get("remote_error"), validation.reason_code
                        )
                        if pass_num == 1 and err_info.get("retryable_same_model"):
                            transient_retry_pool.append(candidate)
                        next_action = (
                            "targeted_repair"
                            if (
                                pass_num > 1
                                and len(candidate_text.strip()) >= 80
                                and outcome.get("remote_state") == "completed"
                                and repair_count < max_repairs_per_chunk
                                and total_attempts < max_total_attempts_per_chunk
                                and time.monotonic() < chunk_deadline
                            )
                            else "escalate_next_model"
                        )
                        diag_report = _save_failed_translation_diagnostic(
                            diagnostics_root=diagnostics_root,
                            chunk_id=chunk_id,
                            attempt_seq=len(attempt_history) + 1,
                            attempt_kind="initial",
                            model_id=model_id,
                            job_id=outcome.get("job_id"),
                            session_id=outcome.get("session_id"),
                            remote_state=outcome.get("remote_state"),
                            remote_error=outcome.get("remote_error"),
                            candidate_text=candidate_text,
                            validation=validation,
                            usage=outcome.get("usage"),
                            next_action=next_action,
                            source_chunk=source_chunk,
                            error_category=err_info.get("category"),
                        )
                        attempt_entry = {
                            "attempt_seq": len(attempt_history) + 1,
                            "attempt_kind": "initial",
                            "model_id": model_id,
                            "job_id": outcome.get("job_id"),
                            "session_id": outcome.get("session_id"),
                            "remote_state": outcome.get("remote_state"),
                            "remote_error": outcome.get("remote_error"),
                            "error_category": err_info.get("category"),
                            "output_exists": bool(candidate_text.strip()),
                            "reason_code": validation.reason_code,
                            "summary": validation.summary,
                            "usage": outcome.get("usage", {}),
                            "diagnostic_report": str(diag_report),
                            "candidate_draft_path": (
                                str(diag_report.with_name(diag_report.name.replace(".validation.json", ".zh.md")))
                                if candidate_text else None
                            ),
                            "next_action": next_action,
                        }
                        attempt_history.append(attempt_entry)
                        print(
                            f"  [翻译诊断] {asset_name} 块 {index}/{total_chunks} ({chunk_id}) | "
                            f"模型={model_id} | 类别={err_info.get('category')} | 原因={validation.reason_code} | 详情={outcome.get('remote_error') or validation.summary}"
                        )
                        if candidate_text.strip():
                            best_candidate_draft = candidate_text
                            best_validation = validation
                            last_validation_hint = validation.format_repair_instructions()

                # Bounded targeted repair if we have a substantive candidate draft that failed validation or Reviewer audit.
                # In Phase 1 (pass_num == 1, non-forced), defer repair until all authorized models have had their initial attempt.
                if (
                    (pass_num > 1 or force_this_chunk)
                    and best_candidate_draft
                    and best_validation is not None
                    and not best_validation.is_valid
                    and repair_count < max_repairs_per_chunk
                    and total_attempts < max_total_attempts_per_chunk
                    and time.monotonic() < chunk_deadline
                    and (outcome is None or outcome.get("remote_state") == "completed")
                ):
                    repair_count += 1
                    total_attempts += 1
                    repair_sig = _sha256_bytes(
                        f"{input_sha}:repair:{repair_count}:{model_id}:{len(attempt_history)}".encode("utf-8")
                    )
                    repair_slot = f"translator_{asset_name}_{index}_{slot_scope}_r{repair_count}"
                    repair_instruction = worker_artifact_instruction(
                        role="translator", model_id=model_id,
                        input_signature=repair_sig, final_path=output_path,
                    )
                    repair_prompt = _build_repair_translation_prompt(
                        asset_name=asset_name,
                        chunk_id=chunk_id,
                        output_path=output_path,
                        artifact_instruction=repair_instruction,
                        source_chunk=source_chunk,
                        candidate_draft=best_candidate_draft,
                        validation=best_validation,
                        repair_round=repair_count,
                    )
                    print(
                        f"  [自动恢复] {asset_name} 块 {index}/{total_chunks} ({chunk_id}) | "
                        f"模型={model_id} | 第 {repair_count} 次针对性修正 ({best_validation.reason_code})"
                    )
                    remaining_budget = max(30, int(chunk_deadline - time.monotonic()))
                    repair_outcome = _execute_translation_attempt(
                        project_root=project_root,
                        asset_name=asset_name,
                        chunk_id=chunk_id,
                        source_chunk=source_chunk,
                        source_input_sha=input_sha,
                        attempt_input_sig=repair_sig,
                        output_path=output_path,
                        progress_path=progress_path,
                        new_records=new_records,
                        candidate=candidate,
                        attempt_index=attempt_index,
                        attempt_kind="repair",
                        repair_round=repair_count,
                        worker_slot=repair_slot,
                        prompt=repair_prompt,
                        catalog_source=catalog_source,
                        allow_over_limit=allow_over_limit,
                        timeout_seconds=min(timeout_seconds, remaining_budget),
                        active_resume=None,
                        base_draft_for_patch=best_candidate_draft,
                    )
                    if repair_outcome["valid"]:
                        success_record = dict(repair_outcome["record"])
                        success_record["recovery_count"] = len(attempt_history)
                        success_record["repair_count"] = repair_count
                        success_record["attempts_history"] = attempt_history
                        print(
                            f"  [自动恢复成功] {asset_name} 块 {index}/{total_chunks} ({chunk_id}) | "
                            f"模型={model_id} | 修正后校验通过 | 自动恢复次数={len(attempt_history)}"
                        )
                        break

                    r_val = repair_outcome["validation"]
                    if (
                        r_val.reason_code == best_validation.reason_code
                        and r_val.missing_numbers == best_validation.missing_numbers
                        and r_val.extra_numbers == best_validation.extra_numbers
                    ):
                        break
                    r_text = repair_outcome["candidate_text"]
                    r_err = repair_outcome.get("error_info") or _classify_worker_error(
                        repair_outcome.get("remote_state"), repair_outcome.get("remote_error"), r_val.reason_code
                    )
                    if pass_num == 1 and r_err.get("retryable_same_model") and candidate not in transient_retry_pool:
                        transient_retry_pool.append(candidate)
                    r_diag = _save_failed_translation_diagnostic(
                        diagnostics_root=diagnostics_root,
                        chunk_id=chunk_id,
                        attempt_seq=len(attempt_history) + 1,
                        attempt_kind="repair",
                        model_id=model_id,
                        job_id=repair_outcome.get("job_id"),
                        session_id=repair_outcome.get("session_id"),
                        remote_state=repair_outcome.get("remote_state"),
                        remote_error=repair_outcome.get("remote_error"),
                        candidate_text=r_text,
                        validation=r_val,
                        usage=repair_outcome.get("usage"),
                        next_action="escalate_next_model",
                        source_chunk=source_chunk,
                        error_category=r_err.get("category"),
                    )
                    attempt_history.append({
                        "attempt_seq": len(attempt_history) + 1,
                        "attempt_kind": "repair",
                        "repair_round": repair_count,
                        "model_id": model_id,
                        "job_id": repair_outcome.get("job_id"),
                        "session_id": repair_outcome.get("session_id"),
                        "remote_state": repair_outcome.get("remote_state"),
                        "remote_error": repair_outcome.get("remote_error"),
                        "error_category": r_err.get("category"),
                        "output_exists": bool(r_text.strip()),
                        "reason_code": r_val.reason_code,
                        "summary": r_val.summary,
                        "usage": repair_outcome.get("usage", {}),
                        "diagnostic_report": str(r_diag),
                        "candidate_draft_path": (
                            str(r_diag.with_name(r_diag.name.replace(".validation.json", ".zh.md")))
                            if r_text else None
                        ),
                        "next_action": "escalate_next_model",
                    })
                    if r_text.strip():
                        best_candidate_draft = r_text
                        best_validation = r_val
                        last_validation_hint = r_val.format_repair_instructions()

        _run_candidate_pass(ordered_candidates, pass_num=1)

        # Phase 2: Bounded repair only after all authorized models have completed initial exploration
        if (
            success_record is None
            and best_candidate_draft
            and best_validation is not None
            and not best_validation.is_valid
            and repair_count < max_repairs_per_chunk
            and total_attempts < max_total_attempts_per_chunk
            and time.monotonic() < chunk_deadline
        ):
            _run_candidate_pass(ordered_candidates, pass_num=2)

        if (
            success_record is None
            and transient_retry_pool
            and total_attempts < max_total_attempts_per_chunk
            and time.monotonic() < chunk_deadline
        ):
            try:
                backoff_s = float(os.environ.get("WECHAT_TRANSIENT_BACKOFF_SECONDS", "5.0"))
            except ValueError:
                backoff_s = 5.0
            sleep_s = min(max(0.0, backoff_s), max(0.0, chunk_deadline - time.monotonic()))
            if sleep_s > 0:
                print(
                    f"  [瞬态恢复] {asset_name} 块 {index}/{total_chunks} ({chunk_id}) | "
                    f"等待 {sleep_s:.1f}s 后重试暂时失败的免费模型 ({[c['model_id'] for c in transient_retry_pool]})..."
                )
                time.sleep(sleep_s)
            _run_candidate_pass(transient_retry_pool, pass_num=2)

        if success_record is None:
            chunk_diag_dir = diagnostics_root / chunk_id
            _atomic_write_json(progress_path, {
                "schema_version": 1,
                "asset_name": asset_name,
                "prompt_version": TRANSLATION_PROMPT_VERSION,
                "chunks": new_records + [{
                    "chunk_id": chunk_id,
                    "input_sha256": input_sha,
                    "output_path": str(output_path),
                    "state": "failed",
                    "artifact_state": "ARTIFACT_INVALID_OR_MISSING",
                    "recovery_count": len(attempt_history),
                    "repair_count": repair_count,
                    "diagnostic_dir": str(chunk_diag_dir),
                    "attempts_history": attempt_history,
                }],
            })
            attempt_summaries = "; ".join(
                f"{item.get('model_id')}[{item.get('attempt_kind')}]: "
                f"{item.get('remote_state')} / {item.get('reason_code')} "
                f"({item.get('remote_error') or item.get('summary')})"
                for item in attempt_history
            ) or "No authorized model attempt executed."
            attempted_models = []
            for item in attempt_history:
                mid = item.get("model_id")
                if mid and mid not in attempted_models:
                    attempted_models.append(mid)
            unattempted_models = [
                c.get("model_id") for c in model_candidates
                if c.get("model_id") and c.get("model_id") not in attempted_models
            ]
            scope_label = (
                "across all authorized models"
                if not unattempted_models
                else f"after attempting {attempted_models} (unattempted={unattempted_models})"
            )
            raise RuntimeError(
                f"Translation chunk {chunk_id} failed {scope_label} "
                f"(recovery_attempts={len(attempt_history)}, repairs_attempted={repair_count}, diagnostics={chunk_diag_dir}): {attempt_summaries}"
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
        return {"success": False, "error": "OpenCode CLI is not available"}
    if not translator_candidates:
        return {"success": False, "error": "No authorized Translator model is available."}
    if not reviewer_candidates:
        return {"success": False, "error": "No authorized translation Reviewer model is available."}

    source_path = paper_bundle_path.parent / "full_text_extracted.md"
    if not source_path.is_file():
        return {"success": False, "error": f"Extracted full text is missing: {source_path}"}

    # Hash the exact source bytes for provenance/cache identity. Text-mode
    # read_text() normalizes CRLF to LF on Windows and would produce a digest
    # different from the original extracted file on disk.
    source_bytes = source_path.read_bytes()
    source_sha = _sha256_bytes(source_bytes)
    source_text = source_bytes.decode("utf-8", errors="replace")
    bundle = json.loads(paper_bundle_path.read_text(encoding="utf-8"))
    figures = sorted(
        bundle.get("figures", []),
        key=lambda item: int(item.get("fig_id", item.get("fig_num", 0))),
    )
    caption_source_parts = []
    for figure in figures:
        figure_id = int(figure.get("fig_id", figure.get("fig_num", 0)))
        allowed = figure.get("subpanels_detected", [])
        caption = _resolve_figure_caption(figure, source_text)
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
            cached_recovery = sum(
                int(r.get("recovery_count", 0))
                for r in (old_manifest.get("body_chunks", []) + old_manifest.get("caption_chunks", []))
                if isinstance(r, dict)
            )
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
                "recovery_count": cached_recovery,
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
    translation_recovery_count = sum(
        int(r.get("recovery_count", 0))
        for r in (body_records + caption_records)
        if isinstance(r, dict)
    )
    manifest["recovery_count"] = translation_recovery_count
    manifest["full_translation_sha256"] = _sha256_bytes(
        translated_body.encode("utf-8")
    )
    manifest["figure_captions_sha256"] = _sha256_bytes(
        translated_captions.encode("utf-8")
    )
    _atomic_write_json(manifest_path, manifest)

def _split_lines_into_shards(
    text: str,
    shard_dir: Path,
    prefix: str,
    *,
    max_lines: int = 350,
    max_chars: int = 12000,
) -> list[Path]:
    """Split text into bounded line/byte shards so OpenCode `read` never truncates."""
    shard_dir.mkdir(parents=True, exist_ok=True)
    for stale in shard_dir.glob(f"{prefix}_*.md"):
        stale.unlink(missing_ok=True)
    lines = (text or "").splitlines(keepends=True)
    if not lines:
        p = shard_dir / f"{prefix}_01.md"
        _atomic_write_text(p, "")
        return [p]
    shards: list[str] = []
    buf: list[str] = []
    buf_chars = 0
    for line in lines:
        if buf and (len(buf) >= max_lines or buf_chars + len(line) > max_chars):
            shards.append("".join(buf))
            buf = []
            buf_chars = 0
        buf.append(line)
        buf_chars += len(line)
    if buf:
        shards.append("".join(buf))
    paths: list[Path] = []
    for idx, content in enumerate(shards, 1):
        p = shard_dir / f"{prefix}_{idx:02d}.md"
        _atomic_write_text(p, content)
        paths.append(p)
    return paths


def _build_translation_review_shards(
    translation_dir: Path,
    source_text: str,
    translated_body: str,
    captions_source: str,
    translated_captions: str,
) -> dict[str, list[Path]]:
    shard_dir = translation_dir / "review_shards"
    result = {
        "src_body": _split_lines_into_shards(source_text, shard_dir, "src_body"),
        "zh_body": _split_lines_into_shards(translated_body, shard_dir, "zh_body"),
        "src_captions": [],
        "zh_captions": [],
    }
    if (captions_source or "").strip():
        result["src_captions"] = _split_lines_into_shards(captions_source, shard_dir, "src_captions")
    if (translated_captions or "").strip():
        result["zh_captions"] = _split_lines_into_shards(translated_captions, shard_dir, "zh_captions")
    return result


def _is_truncation_review_failure(report_text: str) -> bool:
    """Detect when a Reviewer returned FAIL solely or primarily due to tool output truncation."""
    text = str(report_text or "")
    return bool(
        re.search(
            r"(?i)(output\s+truncated|continue\s+reading\s+with\s+offset|truncated\s+reads?|incomplete\s+read|truncated\s+key\s+files)",
            text,
        )
    )


def _extract_translation_review_issues(
    report_text: str,
    source_text: str,
    body_records: list[dict],
    captions_source: str,
    caption_records: list[dict],
) -> dict[str, Any]:
    """Map Translation Reviewer FAIL findings to specific body/caption chunk IDs."""
    body_chunks = _split_translation_chunks(source_text)
    caption_chunks = _split_translation_chunks(captions_source) if (captions_source or "").strip() else []
    body_targets: dict[str, list[str]] = {}
    caption_targets: dict[str, list[str]] = {}
    unpinned: list[str] = []

    findings_lines = [
        line.strip()
        for line in (report_text or "").splitlines()
        if line.strip() and not re.match(r"(?i)^\s*TRANSLATION_STATUS\s*:", line.strip())
    ]
    meaningful_lines = [
        line for line in findings_lines
        if len(line) >= 12 and not re.match(r"(?i)^(?:findings|summary|audit)\b[:：\s]*$", line)
    ]

    for line in meaningful_lines:
        matched_any = False
        # 1. Explicit chunk IDs
        for rec in body_records:
            cid = str(rec.get("chunk_id") or "")
            if cid and cid in line:
                body_targets.setdefault(cid, []).append(line)
                matched_any = True
        for rec in caption_records:
            cid = str(rec.get("chunk_id") or "")
            if cid and cid in line:
                caption_targets.setdefault(cid, []).append(line)
                matched_any = True

        # 2. Figure/caption references (e.g. FIGURE_ID 2, Fig. 2, 图 2)
        fig_hits = re.findall(r"(?i)(?:FIGURE_ID\s*[:：]?\s*|Fig\.?\s*|Figure\s*|图\s*)(\d+)\b", line)
        if fig_hits and caption_records:
            for fid in fig_hits:
                for idx, c_src in enumerate(caption_chunks):
                    if idx < len(caption_records) and re.search(rf"FIGURE_ID:\s*{re.escape(fid)}\b", c_src):
                        cid = str(caption_records[idx].get("chunk_id") or "")
                        if cid:
                            caption_targets.setdefault(cid, []).append(line)
                            matched_any = True

        # 3. Page markers (e.g. Page 4 / 第 4 页)
        page_hits = re.findall(r"(?i)(?:Page\s*|第\s*)(\d+)(?:\s*页)?", line)
        for pno in page_hits:
            for idx, b_src in enumerate(body_chunks):
                if idx < len(body_records) and re.search(rf"---\s*Page\s*{re.escape(pno)}\s*---", b_src):
                    cid = str(body_records[idx].get("chunk_id") or "")
                    if cid:
                        body_targets.setdefault(cid, []).append(line)
                        matched_any = True

        # 4. Quoted terms/snippets or distinctive numeric tokens in finding
        quoted = re.findall(r"[`\"“”']([^`\"“”']{4,80})[`\"“”']", line)
        for q in quoted:
            for idx, b_src in enumerate(body_chunks):
                if idx < len(body_records) and q.lower() in b_src.lower():
                    cid = str(body_records[idx].get("chunk_id") or "")
                    if cid:
                        body_targets.setdefault(cid, []).append(line)
                        matched_any = True
            for idx, c_src in enumerate(caption_chunks):
                if idx < len(caption_records) and q.lower() in c_src.lower():
                    cid = str(caption_records[idx].get("chunk_id") or "")
                    if cid:
                        caption_targets.setdefault(cid, []).append(line)
                        matched_any = True

        if not matched_any:
            unpinned.append(line)

    # If there are concrete unpinned defect lines (not truncation-only and not a pure generic stub),
    # map caption-like remarks to caption chunks and body-like remarks to body chunks when small/bounded.
    defect_unpinned = [
        u for u in unpinned
        if not _is_truncation_review_failure(u)
        and re.search(r"(?i)(omit|missing|mistranslat|error|wrong|incorrect|mismatch|untranslat|遗漏|错译|缺失|不一致|未翻译|重复|错误)", u)
    ]
    if defect_unpinned and not body_targets and not caption_targets:
        combined = "\n".join(defect_unpinned)
        if re.search(r"(?i)(caption|subpanel|figure_id|图注|子图)", combined) and caption_records:
            for rec in caption_records[:2]:
                cid = str(rec.get("chunk_id") or "")
                if cid:
                    caption_targets[cid] = defect_unpinned
        elif body_records and len(body_records) <= 3:
            for rec in body_records:
                cid = str(rec.get("chunk_id") or "")
                if cid:
                    body_targets[cid] = defect_unpinned

    return {
        "body_targets": {k: "\n".join(dict.fromkeys(v)) for k, v in body_targets.items()},
        "caption_targets": {k: "\n".join(dict.fromkeys(v)) for k, v in caption_targets.items()},
        "unpinned_findings": unpinned,
    }


def _build_translation_review_prompt(
    *,
    source_path: Path,
    full_translation_path: Path,
    captions_source_path: Path,
    captions_translation_path: Path,
    review_path: Path,
    shards: dict[str, list[Path]],
    prior_round_note: str = "",
) -> str:
    src_shard_list = "\n".join(f"  - {p.resolve()}" for p in shards.get("src_body", []))
    zh_shard_list = "\n".join(f"  - {p.resolve()}" for p in shards.get("zh_body", []))
    cap_src_list = "\n".join(f"  - {p.resolve()}" for p in shards.get("src_captions", [])) or f"  - {captions_source_path.resolve()}"
    cap_zh_list = "\n".join(f"  - {p.resolve()}" for p in shards.get("zh_captions", [])) or f"  - {captions_translation_path.resolve()}"
    note_block = f"\nPRIOR AUDIT ROUND CONTEXT:\n{prior_round_note}\n" if prior_round_note else ""
    return f"""[ROLE: REVIEWER] [TASK: ACADEMIC TRANSLATION QUALITY GATE]
Read and compare EVERY bounded shard file listed below using your read-only file tools.
Each shard file is intentionally bounded (<= 350 lines) so you can read 100% of every file without truncation.
If any `read` tool output ever shows `[Output truncated. Continue reading with offset: ...]`, you MUST continue reading with `offset` until the end of that file before judging.

Source body shards (complete paper, in order):
{src_shard_list}

Chinese body translation shards (complete translation, in order):
{zh_shard_list}

Original figure-caption shards/file:
{cap_src_list}

Chinese figure-caption shards/file:
{cap_zh_list}

(Reference full paths: source={source_path.resolve()}, translation={full_translation_path.resolve()})
{note_block}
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

If returning FAIL, list each concrete issue with the exact shard/page/FIGURE_ID and quoted snippet so targeted repair can fix it.
A PASS is allowed only when all listed shards have been read completely and no material omission or factual mistranslation is found.

Return the complete report as your final assistant response, beginning with exactly one TRANSLATION_STATUS verdict. Do not use shell commands or write files. The Python Controller will save your final response to:
{review_path.resolve()}
"""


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
        return {"success": False, "error": "OpenCode CLI is not available"}
    if not translator_candidates:
        return {"success": False, "error": "No authorized Translator model is available."}
    if not reviewer_candidates:
        return {"success": False, "error": "No authorized translation Reviewer model is available."}

    source_path = paper_bundle_path.parent / "full_text_extracted.md"
    if not source_path.is_file():
        return {"success": False, "error": f"Extracted full text is missing: {source_path}"}

    source_bytes = source_path.read_bytes()
    source_sha = _sha256_bytes(source_bytes)
    source_text = source_bytes.decode("utf-8", errors="replace")
    bundle = json.loads(paper_bundle_path.read_text(encoding="utf-8"))
    figures = sorted(
        bundle.get("figures", []),
        key=lambda item: int(item.get("fig_id", item.get("fig_num", 0))),
    )
    caption_source_parts = []
    for figure in figures:
        figure_id = int(figure.get("fig_id", figure.get("fig_num", 0)))
        allowed = figure.get("subpanels_detected", [])
        caption = _resolve_figure_caption(figure, source_text)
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
            cached_recovery = sum(
                int(r.get("recovery_count", 0))
                for r in (old_manifest.get("body_chunks", []) + old_manifest.get("caption_chunks", []))
                if isinstance(r, dict)
            )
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
                "recovery_count": cached_recovery,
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
    translation_recovery_count = sum(
        int(r.get("recovery_count", 0))
        for r in (body_records + caption_records)
        if isinstance(r, dict)
    )
    manifest["recovery_count"] = translation_recovery_count
    manifest["full_translation_sha256"] = _sha256_bytes(translated_body.encode("utf-8"))
    manifest["figure_captions_sha256"] = _sha256_bytes(translated_captions.encode("utf-8"))
    _atomic_write_json(manifest_path, manifest)

    try:
        max_review_repair_rounds = max(0, int(os.environ.get("WECHAT_TRANSLATION_REVIEW_MAX_ROUNDS", "2")))
    except ValueError:
        max_review_repair_rounds = 2

    review_job_path = translation_dir / "translation_review_job.json"
    last_error = ""
    prior_round_note = ""
    review_recovery_rounds = 0

    for review_round in range(max_review_repair_rounds + 1):
        shards = _build_translation_review_shards(
            translation_dir,
            source_text,
            translated_body,
            captions_source,
            translated_captions,
        )
        review_prompt = _build_translation_review_prompt(
            source_path=source_path,
            full_translation_path=full_translation_path,
            captions_source_path=captions_source_path,
            captions_translation_path=captions_translation_path,
            review_path=review_path,
            shards=shards,
            prior_round_note=prior_round_note,
        )
        review_input_signature = _sha256_bytes(json.dumps({
            "prompt_version": TRANSLATION_PROMPT_VERSION,
            "review_protocol": "sharded-v2",
            "review_round": review_round,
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
                elif cached_verdicts == ["FAIL"] and review_round >= max_review_repair_rounds:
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
                "recovery_count": translation_recovery_count + review_recovery_rounds,
                "usage": {},
            }

        active_review_job = (
            saved_review_job
            if saved_review_job.get("state") in {"starting", "running", "outcome_unknown"}
            and saved_review_job.get("input_signature") == review_input_signature
            else None
        )
        if active_review_job:
            if not active_review_job.get("job_id"):
                raise RuntimeError("Translation Reviewer dispatch is ambiguous: STARTING checkpoint has no job_id.")
            if active_review_job.get("model_id") not in {item["model_id"] for item in reviewer_candidates}:
                raise RuntimeError("In-flight translation Reviewer job is no longer in the authorized model route.")

        pending_review_job = active_review_job
        ordered_reviewers = (
            reviewer_candidates
            if pending_review_job is not None
            else _order_available_candidates(reviewer_candidates)
        )
        round_fail_report = ""
        round_had_verdict_fail = False
        for attempt_index, candidate in enumerate(ordered_reviewers, 1):
            model_id = candidate["model_id"]
            resuming_review_job = bool(pending_review_job and pending_review_job.get("model_id") == model_id)
            if pending_review_job and not resuming_review_job:
                continue
            if not resuming_review_job:
                blocked, rem_s, _ = _is_model_temporarily_unavailable(model_id)
                if blocked and rem_s > 65.0 and any(
                    not _is_model_temporarily_unavailable(c["model_id"])[0]
                    for c in ordered_reviewers
                ):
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
                    _throttle_worker_dispatch(payload_chars=len(review_prompt), model_id=model_id, role="reviewer")
                    review_scope = _sha256_bytes(str(translation_dir.resolve()).encode("utf-8"))[:8]
                    print(f"  [翻译审核] 正在启动翻译质量审核 Worker (第 {review_round + 1} 轮, 模型={model_id})...")
                    start_result = core.CLIENT.start_worker(
                        raw_root=project_root,
                        role="reviewer",
                        task=review_prompt,
                        model_id=model_id,
                        worker_slot=f"paper_translation_review_{review_scope}_r{review_round}",
                        session_strategy="new",
                        allow_over_limit=allow_over_limit,
                        result_path=str(review_path),
                        input_signature=review_input_signature,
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
                            "Translation Reviewer start returned no job_id; inspect the saved local CLI job record before any retry."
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
                            poll_interval=5.0,
                        )
                        state = wait_result.get("state") or wait_result.get("terminal_state")
                        review_session_id = wait_result.get("session_id") or wait_result.get("sessionId") or review_session_id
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
                    if state == "outcome_unknown":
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
                _reconcile_worker_usage(model_id, usage)
                if state == "completed" and verdicts == ["PASS"]:
                    _atomic_write_json(review_job_path, {
                        "state": "completed", "input_signature": review_input_signature,
                        "model_id": model_id, "job_id": job_id,
                        "session_id": review_session_id,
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
                        "recovery_count": translation_recovery_count + review_recovery_rounds + max(0, attempt_index - 1),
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
                _note_worker_rate_limit(terminal.get("error"), model_id=model_id)
                last_error = (
                    f"Reviewer state={state}; verdicts={verdicts or 'missing or malformed'}"
                )
                _record_model_attempt(
                    project_root, "reviewer", model_id, job_id, "translation_review_failed",
                    attempt_started, catalog_source, candidate, usage,
                )
                pending_review_job = None
                if verdicts == ["FAIL"]:
                    round_fail_report = report_text
                    round_had_verdict_fail = True
                    if _is_truncation_review_failure(report_text) and attempt_index < len(ordered_reviewers):
                        print(f"  [翻译审核恢复] 模型 {model_id} 发生读取截断，切换下一个已授权审核模型重审...")
                        continue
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
                    "Translation Reviewer dispatch raised before returning a job_id; inspect the saved local CLI job record before any retry."
                ) from exc

        if not round_had_verdict_fail or review_round >= max_review_repair_rounds:
            break

        # Closed-loop recovery for Reviewer FAIL: extract issues -> locate chunks -> targeted repair -> local validation -> re-audit
        issue_map = _extract_translation_review_issues(
            round_fail_report,
            source_text,
            body_records,
            captions_source,
            caption_records,
        )
        body_targets = issue_map["body_targets"]
        caption_targets = issue_map["caption_targets"]
        if not body_targets and not caption_targets:
            if _is_truncation_review_failure(round_fail_report):
                review_recovery_rounds += 1
                prior_round_note = (
                    "Previous review attempt reported truncated reads. Every shard above is <= 350 lines; "
                    "read every listed shard to EOF."
                )
                print(f"  [翻译审核闭环] 第 {review_round + 1} 轮为读取截断，准备使用分片重启审核...")
                continue
            break

        review_recovery_rounds += 1
        print(
            f"  [翻译审核闭环] 第 {review_round + 1} 轮发现具体问题，"
            f"定位到正文分块={list(body_targets.keys())} 图注分块={list(caption_targets.keys())}，开始定向修复..."
        )
        if body_targets:
            translated_body, body_records = _translate_text_asset(
                project_root=project_root,
                asset_name="body",
                source_text=source_text,
                output_dir=sections_dir,
                model_candidates=translator_candidates,
                catalog_source=catalog_source,
                allow_over_limit=allow_over_limit,
                timeout_seconds=timeout_seconds,
                previous_records=body_records,
                forced_chunk_ids=set(body_targets.keys()),
                reviewer_feedback=body_targets,
            )
            _atomic_write_text(full_translation_path, translated_body)
            manifest["body_chunks"] = body_records
            manifest["full_translation_sha256"] = _sha256_bytes(translated_body.encode("utf-8"))
        if caption_targets and captions_source.strip():
            translated_captions, caption_records = _translate_text_asset(
                project_root=project_root,
                asset_name="figure_captions",
                source_text=captions_source,
                output_dir=captions_dir,
                model_candidates=translator_candidates,
                catalog_source=catalog_source,
                allow_over_limit=allow_over_limit,
                timeout_seconds=timeout_seconds,
                previous_records=caption_records,
                forced_chunk_ids=set(caption_targets.keys()),
                reviewer_feedback=caption_targets,
            )
            _atomic_write_text(captions_translation_path, translated_captions)
            manifest["caption_chunks"] = caption_records
            manifest["figure_captions_sha256"] = _sha256_bytes(translated_captions.encode("utf-8"))
        translation_recovery_count = sum(
            int(r.get("recovery_count", 0))
            for r in (body_records + caption_records)
            if isinstance(r, dict)
        )
        manifest["recovery_count"] = translation_recovery_count + review_recovery_rounds
        _atomic_write_json(manifest_path, manifest)
        prior_round_note = (
            f"Round {review_round + 1} Reviewer issues were repaired in chunks "
            f"{list(body_targets.keys()) + list(caption_targets.keys())}; re-audit the updated shards."
        )

    manifest["review_status"] = "FAIL"
    manifest["status"] = "failed"
    manifest["complete"] = False
    manifest["review_error"] = last_error
    manifest["review_recovery_rounds"] = review_recovery_rounds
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
    reviewer_feedback_context: dict | None = None,
) -> dict:
    """Dispatch or resume a Writer job using a durable per-slot job record."""
    if not HAS_OPENCODE:
        return {"success": False, "error": "OpenCode CLI is not available"}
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
    if (not reviewer_feedback_context
            and saved_job.get("state") == "completed"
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
    active_job = saved_job if (
        not reviewer_feedback_context
        and saved_job.get("state") in {
            "starting", "running", "outcome_unknown", "artifact_ready_unconfirmed"
        }
    ) else None
    if active_job:
        if active_job.get("input_signature") != resume_signature:
            raise RuntimeError(
                f"Writer slot {slot_info.get('slot')} has an in-flight job for different inputs; "
                "reconcile/cancel that exact job before changing the slot."
            )
        if active_job and not active_job.get("job_id"):
            raise RuntimeError(
                f"Writer slot {slot_info.get('slot')} has a dispatch intent but no job_id; "
                "inspect the saved local OpenCode CLI job record before starting another job."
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
        extracted_text_path = paper_bundle_path.parent / "full_text_extracted.md"
        extracted_source_text = (
            extracted_text_path.read_text(encoding="utf-8", errors="replace")
            if extracted_text_path.is_file()
            else ""
        )
        fig_lines = []
        for f in figs:
            fid = int(f["fig_id"])
            cdn_u = (figures_cdn_map or {}).get(fid, f"{{{{FIG{fid}_URL}}}}")
            subs = f.get("subpanels_detected", [])
            en_cap = _resolve_figure_caption(f, extracted_source_text)
            fig_lines.append(
                f"  - 图 {fid} (Allowed subpanels ONLY: {subs})\n"
                f"    CDN URL: {cdn_u}\n"
                f"    Original English Caption (source evidence; use the Reviewer-approved Chinese translation from the separate caption file):\n"
                f"    \"{en_cap}\""
            )
        zh_shard_dir = full_translation_path.parent / "review_shards" if full_translation_path else None
        zh_shards = sorted(zh_shard_dir.glob("zh_body_*.md")) if zh_shard_dir and zh_shard_dir.is_dir() else []
        shard_hint = (
            "Bounded Chinese translation shards (read all shards in order so nothing is truncated):\n"
            + "\n".join(f"  - {p.resolve()}" for p in zh_shards)
            + "\n"
            if zh_shards
            else ""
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
            f"COMPLETE CHINESE ACADEMIC TRANSLATION (read the whole file using read-only file tools before drafting):\n"
            f"{full_translation_path.resolve() if full_translation_path else '[MISSING TRANSLATION — DO NOT WRITE]'}\n"
            f"{shard_hint}"
            f"COMPLETE CHINESE FIGURE-CAPTION TRANSLATION (use the matching FIGURE_ID and ALLOWED_SUBPANELS entries):\n"
            f"{translated_captions_path.resolve() if translated_captions_path else '[MISSING CAPTION TRANSLATION]'}\n"
            f"The translation package has already passed deterministic checks and Reviewer semantic review. "
            f"Do not substitute a partial source excerpt or re-create missing translation text.\n"
        )

    repair_feedback_block = ""
    if isinstance(reviewer_feedback_context, dict) and reviewer_feedback_context.get("findings"):
        existing_md = str(reviewer_feedback_context.get("existing_markdown") or "")
        repair_feedback_block = (
            "\nMANDATORY TARGETED REVISION FROM LEAD REVIEWER AUDIT (AUDIT_STATUS: FAIL):\n"
            "Fix ONLY the concrete issues listed below while preserving all compliant sections, word count, figures, CDN URLs, and metadata:\n"
            f"{reviewer_feedback_context.get('findings')}\n\n"
            "EXISTING SLOT DRAFT TO REVISE:\n"
            "<<<EXISTING_DRAFT_BEGIN>>>\n"
            f"{existing_md}\n"
            "<<<EXISTING_DRAFT_END>>>\n"
        )

    prompt = f"""[ROLE: WRITER] [READ-ONLY FILE REVIEW + FINAL RESPONSE]
ZERO-SHELL / READ-ONLY INVARIANT:
You are strictly PROHIBITED from running shell or terminal commands and from writing, editing, or patching files. Use only read-only file tools to inspect the supplied project context. Author the complete requested article in your final assistant response; the Python Controller will persist it.

You are an authoritative science & technology editor writing for the WeChat Official Account.
Topic: {topic} ({slot_type.upper()})
Planned collection pillar id: {slot_info.get("collection_pillar_id", "literature_manuscript" if slot_num == 1 else "scientific_agents")}
Use this exact collection pillar id in the generated metadata; do not invent or infer a different id.
Domain: {micro_tags.get('domain', '')}
Angle: {micro_tags.get('angle', '')}
Headline Syntax: {micro_tags.get('headline_syntax', '')}
Sentiment: {micro_tags.get('sentiment_archetype', '')}
{stage2_grounding_block}{repair_feedback_block}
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

IMPORTANT: Return the complete Markdown article as your final assistant response. Do not summarize it or confirm that it has been saved.
__WORKER_ARTIFACT_INSTRUCTION__
Do not use shell commands or write files."""

    ordered_candidates = model_candidates if active_job is not None else _order_available_candidates(model_candidates)
    cascade_chain = [item["model_id"] for item in ordered_candidates]
    last_error = ""

    pending_job = active_job
    for attempt_idx, model_id in enumerate(cascade_chain, 1):
        resuming_job = bool(pending_job and pending_job.get("model_id") == model_id)
        if pending_job and not resuming_job:
            continue
        if not resuming_job:
            blocked, rem_s, _ = _is_model_temporarily_unavailable(model_id)
            if blocked and rem_s > 65.0 and any(
                not _is_model_temporarily_unavailable(mid)[0] for mid in cascade_chain
            ):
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
                _throttle_worker_dispatch(payload_chars=len(task_prompt), model_id=model_id, role="writer")
                writer_scope = _sha256_bytes(str(output_file.parent.resolve()).encode("utf-8"))[:8]
                start_res = core.CLIENT.start_worker(
                    raw_root=project_root,
                    role="writer",
                    task=task_prompt,
                    model_id=model_id,
                    worker_slot=f"writer_slot_{slot_num}_{writer_scope}",
                    session_strategy="new",
                    allow_over_limit=allow_over_limit,
                    artifact_path=str(output_file),
                    input_signature=resume_signature or "",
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
                        f"Writer start for Slot {slot_num} returned no job_id; inspect the saved local CLI job record before any retry."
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
                        timeout_seconds=chunk_wait, poll_interval=5.0,
                    )
                    st = wait_info.get("state") or wait_info.get("terminal_state")
                    worker_session_id = wait_info.get("session_id") or wait_info.get("sessionId") or worker_session_id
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
                if st == "outcome_unknown":
                    break

            file_text = output_file.read_text(encoding="utf-8", errors="ignore") if output_file.exists() else ""
            cn_count = count_chinese_chars(file_text)
            file_ok = output_file.exists() and cn_count >= min_chars and ("# " in file_text)
            usage = term_res.get("usage_so_far", term_res.get("usage", {}))
            _reconcile_worker_usage(model_id, usage)
            if worker_artifact_is_usable(
                artifact_receipt, content_valid=file_ok,
                output_sha256=(
                    _sha256_bytes(output_file.read_bytes()) if output_file.is_file() else None
                ),
                remote_job_state=st
            ) and st != "completed":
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
            if st == "completed" and worker_artifact_is_usable(
                artifact_receipt,
                content_valid=file_ok,
                output_sha256=(
                    _sha256_bytes(output_file.read_bytes()) if output_file.is_file() else None
                ),
                remote_job_state=st,
            ):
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
                    "recovery_count": max(0, attempt_idx - 1),
                    "usage": usage,
                }
            else:
                _note_worker_rate_limit(term_res.get("error"), model_id=model_id)
                last_error = f"State: {st}, file_exists: {output_file.exists()}, size: {output_file.stat().st_size if output_file.exists() else 0}"
                _record_model_attempt(project_root, "writer", model_id, job_id, str(st or "timeout"), attempt_started, catalog_source, candidate, usage)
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
                    "remote_job_state": st,
                    "artifact_state": (
                        "ARTIFACT_INVALID_OR_MISSING" if st == "completed"
                        else "ARTIFACT_READY_REMOTE_TERMINAL_FAILURE"
                    ),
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
                f"Writer dispatch for Slot {slot_num} raised before returning a job_id; inspect the saved local CLI job record before any retry."
            ) from e

    return {"success": False, "error": f"All authorized Writer models exhausted. Last error: {last_error}"}


_POSITIVE_SLOT_LINE_RE = re.compile(
    r"(?:未发现.*(?:违法|违规|敏感|虚构|未替换|占位符|错误|缺失|重复|错配|图序错误)|"
    r"不存在(?:缺失|.*问题)|未见.*(?:自相矛盾|伪造|虚构|错误)|"
    r"无阻断性缺陷|其余\s*Slot\s*无阻断性缺陷|通过[。！!]?$|符合.*(?:规范|要求)|"
    r"无缺失、无重复|无缺号/跳号/重复|版式与标题层级完整|均已嵌入)"
)
_NEGATIVE_SLOT_LINE_RE = re.compile(
    r"(?i)(?:不符合|错误|缺陷|需(?:针对性)?修复|必须修复|缺失|遗漏|不足|虚构|编造|"
    r"未替换|占位符|超限|截断|乱码|顺序错误|不一致|不连续|fail|error|missing|"
    r"omit|placeholder|invalid|mismatch|violation)"
)


def _classify_slot_review_line(line: str) -> str:
    """Classify a single review line as 'negative', 'positive', or 'neutral'."""
    if not line:
        return "neutral"
    # Check negative indicators first, but exclude negated/passing phrases
    # unless the line also contains an explicit defect/repair directive.
    has_neg = bool(_NEGATIVE_SLOT_LINE_RE.search(line))
    has_pos = bool(_POSITIVE_SLOT_LINE_RE.search(line))
    if has_pos and not re.search(r"(?:但|然而|必须修复|需(?:针对性)?修复)", line):
        return "positive"
    if has_neg:
        return "negative"
    return "neutral"


def parse_slot_review_report(report_text: str, slot_count: int = 4) -> dict:
    """Parse Reviewer report into structured per-slot verdicts and negative findings."""
    slot_verdicts: dict[int, str] = {}
    by_slot_negative: dict[int, list[str]] = {}
    by_slot_positive: dict[int, list[str]] = {}
    unassigned_negative: list[str] = []
    current_slot: int | None = None

    for raw_line in (report_text or "").splitlines():
        line = raw_line.strip()
        if not line or re.match(r"(?i)^\s*AUDIT_STATUS\s*:", line):
            continue
        if line.startswith("#"):
            current_slot = None
            continue
        m_slot_verdict = re.match(r"(?i)^(?:[-*]\s*)?SLOT[_\s-]?([1-4])[_\s-]*STATUS\s*:\s*(PASS|FAIL|UNKNOWN)\b", line)
        if m_slot_verdict:
            s_idx = int(m_slot_verdict.group(1))
            if 1 <= s_idx <= slot_count:
                slot_verdicts[s_idx] = m_slot_verdict.group(2).upper()
            continue

        explicit_slots = [int(x) for x in re.findall(r"(?i)(?:slot\s*|第\s*|篇\s*)([1-4])\b", line)]
        cls = _classify_slot_review_line(line)
        if explicit_slots:
            current_slot = explicit_slots[0]
            for s in explicit_slots:
                if 1 <= s <= slot_count:
                    if cls == "negative":
                        by_slot_negative.setdefault(s, []).append(line)
                    elif cls == "positive":
                        by_slot_positive.setdefault(s, []).append(line)
            continue

        if re.search(r"(?:头条|主篇|文献精读|图\s*\d+|子图|ALLOWED_SUBPANELS)", line):
            current_slot = 1
            if cls == "negative":
                by_slot_negative.setdefault(1, []).append(line)
            elif cls == "positive":
                by_slot_positive.setdefault(1, []).append(line)
            continue

        if current_slot is not None and 1 <= current_slot <= slot_count:
            if cls == "negative":
                by_slot_negative.setdefault(current_slot, []).append(line)
            elif cls == "positive":
                by_slot_positive.setdefault(current_slot, []).append(line)
        elif cls == "negative" and not _is_truncation_review_failure(line) and not re.search(r"未给出", line):
            unassigned_negative.append(line)

    final_verdicts: dict[int, str] = {}
    for s in range(1, slot_count + 1):
        explicit_v = slot_verdicts.get(s)
        has_neg = bool(by_slot_negative.get(s))
        has_pos = bool(by_slot_positive.get(s))
        if explicit_v == "FAIL" or has_neg:
            final_verdicts[s] = "FAIL"
        elif explicit_v == "PASS" or has_pos:
            final_verdicts[s] = "PASS"
        else:
            final_verdicts[s] = "UNKNOWN"

    return {
        "slot_verdicts": final_verdicts,
        "slot_issues": {s: lines for s, lines in by_slot_negative.items() if lines},
    }


def _extract_article_review_issues(report_text: str, slot_count: int = 4) -> dict[int, list[str]]:
    """Parse Lead Reviewer FAIL findings and map each negative issue to its target slot number."""
    return parse_slot_review_report(report_text, slot_count=slot_count)["slot_issues"]


def _extract_json_object_text(raw_text: str) -> str:
    """Extract a JSON object string from raw text or a ```json fenced block."""
    text = (raw_text or "").strip()
    if not text:
        return ""
    fenced = re.search(r"```(?:json)?\s*(\{.*)\s*```", text, flags=re.DOTALL | re.IGNORECASE)
    if fenced:
        return fenced.group(1).strip()
    if text.startswith("{"):
        return text
    first_brace = text.find("{")
    if first_brace != -1:
        return text[first_brace:].strip()
    return text


def parse_structured_review_json(
    raw_text: str,
    expected_attempt_id: str | None = None,
    expected_hashes: dict[str, str] | None = None,
    slot_count: int = 4,
) -> dict:
    """Mechanically parse and validate structured Reviewer JSON output.

    Returns a dict with:
      - status: VALID_PASS | VALID_FAIL | OUTPUT_INVALID | OUTPUT_TRUNCATED | HASH_MISMATCH
      - overall_verdict: PASS | FAIL | None
      - slot_verdicts: dict[int, str]
      - failed_slots: list[int]
      - slot_issues: dict[int, list[str]]
      - data: dict | None
      - error: str
    """
    base = {
        "status": "OUTPUT_INVALID",
        "overall_verdict": None,
        "slot_verdicts": {},
        "failed_slots": [],
        "slot_issues": {},
        "data": None,
        "error": "",
    }
    candidate = _extract_json_object_text(raw_text)
    if not candidate:
        base["error"] = "Empty Reviewer output"
        return base

    try:
        data = json.loads(candidate)
    except json.JSONDecodeError as exc:
        # Heuristic for truncated JSON: starts with '{' and fails near end or lacks closing brace
        if candidate.startswith("{") and (not candidate.rstrip().endswith("}") or exc.pos >= len(candidate) - 2):
            base["status"] = "OUTPUT_TRUNCATED"
            base["error"] = f"Truncated JSON output: {exc}"
        else:
            base["status"] = "OUTPUT_INVALID"
            base["error"] = f"Invalid JSON output: {exc}"
        return base

    if not isinstance(data, dict):
        base["error"] = "Reviewer JSON root must be an object"
        return base

    if str(data.get("schema_version") or "") != "1.0":
        base["error"] = f"Unsupported schema_version: {data.get('schema_version')!r}"
        return base

    if expected_attempt_id is not None and str(data.get("review_attempt_id") or "") != str(expected_attempt_id):
        base["error"] = (
            f"review_attempt_id mismatch: expected {expected_attempt_id!r}, "
            f"got {data.get('review_attempt_id')!r}"
        )
        return base

    if expected_hashes is not None:
        got_hashes = data.get("article_hashes")
        if not isinstance(got_hashes, dict):
            base["status"] = "HASH_MISMATCH"
            base["error"] = "Missing or invalid article_hashes object"
            return base
        for k, v in expected_hashes.items():
            if str(got_hashes.get(k) or "") != str(v):
                base["status"] = "HASH_MISMATCH"
                base["error"] = f"Article hash mismatch for {k}: expected {v}, got {got_hashes.get(k)}"
                return base

    overall = data.get("overall_verdict")
    if overall not in ("PASS", "FAIL"):
        base["error"] = f"Invalid overall_verdict: {overall!r}"
        return base

    slots = data.get("slots")
    if not isinstance(slots, list) or len(slots) != slot_count:
        base["error"] = f"slots must be a list of length {slot_count}"
        return base

    slot_verdicts: dict[int, str] = {}
    slot_issues: dict[int, list[str]] = {}
    failed_slots: list[int] = []
    seen_slots: set[int] = set()

    for entry in slots:
        if not isinstance(entry, dict):
            base["error"] = "Each slot entry must be an object"
            return base
        slot_num = entry.get("slot")
        if not isinstance(slot_num, int) or slot_num < 1 or slot_num > slot_count or slot_num in seen_slots:
            base["error"] = f"Invalid or duplicate slot number: {slot_num!r}"
            return base
        seen_slots.add(slot_num)

        verdict = entry.get("verdict")
        if verdict not in ("PASS", "FAIL"):
            base["error"] = f"Slot {slot_num} has invalid verdict: {verdict!r}"
            return base
        slot_verdicts[slot_num] = verdict

        findings = entry.get("findings", [])
        if not isinstance(findings, list):
            base["error"] = f"Slot {slot_num} findings must be a list"
            return base
        if verdict == "FAIL":
            failed_slots.append(slot_num)
            issues = [str(f).strip() for f in findings if str(f).strip()]
            if not issues and entry.get("comments"):
                issues = [str(entry["comments"]).strip()]
            slot_issues[slot_num] = issues or [f"Slot {slot_num} failed Reviewer audit."]

    if seen_slots != set(range(1, slot_count + 1)):
        base["error"] = f"Missing slots: expected 1..{slot_count}, got {sorted(seen_slots)}"
        return base

    if overall == "PASS" and failed_slots:
        base["error"] = f"overall_verdict is PASS but slots {failed_slots} have verdict FAIL"
        return base
    if overall == "FAIL" and not failed_slots:
        base["error"] = "overall_verdict is FAIL but no slot has verdict FAIL"
        return base

    return {
        "status": "VALID_PASS" if overall == "PASS" else "VALID_FAIL",
        "overall_verdict": overall,
        "slot_verdicts": slot_verdicts,
        "failed_slots": sorted(failed_slots),
        "slot_issues": slot_issues,
        "data": data,
        "error": "",
    }


def render_review_markdown(review_data: dict) -> str:
    """Render a human-readable review_report.md from structured review JSON."""
    lines = [
        f"AUDIT_STATUS: {review_data.get('overall_verdict', 'FAIL')}",
        f"Schema Version: {review_data.get('schema_version', '1.0')}",
        f"Review Attempt ID: {review_data.get('review_attempt_id', '')}",
        "",
    ]
    for entry in sorted(review_data.get("slots", []), key=lambda x: x.get("slot", 0)):
        slot_num = entry.get("slot")
        verdict = entry.get("verdict")
        comments = entry.get("comments", "")
        findings = entry.get("findings", [])
        lines.append(f"## [Slot {slot_num}] {verdict}")
        if comments:
            lines.append(f"- Comments: {comments}")
        for f in findings:
            lines.append(f"- Finding: {f}")
        lines.append("")
    return "\n".join(lines).strip() + "\n"


def run_free_reviewer_worker(
    project_root: str,
    run_dir: Path,
    preferred_model: str | None = None,
    timeout_seconds: int = 240,
    model_candidates: list[dict] | None = None,
    catalog_source: str = "unknown",
    allow_over_limit: bool = False,
    resume_signature: str | None = None,
    review_attempt_id: str | None = None,
    article_hashes: dict[str, str] | None = None,
) -> dict:
    """Dispatch or resume a Reviewer job using a durable report/job record."""
    if not HAS_OPENCODE:
        return {"success": False, "error": "OpenCode CLI is not available"}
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
        active_job = None
    if active_job:
        if active_job.get("input_signature") != resume_signature:
            raise RuntimeError("An in-flight Reviewer job belongs to different article inputs; reconcile it before retrying.")
        if active_job and not active_job.get("job_id"):
            raise RuntimeError("Reviewer dispatch outcome is unknown because its in-flight job record has no job_id.")
        if active_job.get("model_id") not in {item["model_id"] for item in model_candidates}:
            raise RuntimeError("An in-flight Reviewer job uses a model outside the current authorized route.")
        if active_job.get("state") == "completed" and not report_file.is_file():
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

    attempt_id_str = review_attempt_id or (resume_signature or "attempt-1")[:16]
    hashes_json = json.dumps(article_hashes or {}, ensure_ascii=False)
    prompt = f"""[ROLE: REVIEWER] [THOROUGHNESS: VERY THOROUGH] [READ-ONLY FINAL-RESPONSE MANDATE]
ZERO-SHELL INVARIANT:
Do NOT execute shell or terminal commands and do not write, edit, or patch files. Inspect inputs with read-only file tools only.

Inspect all slot markdown files in {run_dir.resolve()} (slot1.md, slot2.md, slot3.md, slot4.md).
If any `read` tool output shows `[Output truncated. Continue reading with offset: ...]`, you MUST continue reading with `offset` until EOF before judging.
Perform an exhaustive editorial, safety, and compliance audit across 4 mandatory dimensions:

1. 微信内容安全与合规词审查 (CONTENT SAFETY & COMPLIANCE)
2. 事实忠实度与严防虚构编造 (GROUNDING & ZERO-HALLUCINATION):
   - 核验 slot1.md 是否严格按 图 1 .. 图 N 顺序嵌入全部原图，且图注子图编号（a, b, c...）与原图注 100% 吻合，无任何虚构子图或元素错配。
3. 严格字数红线审查 (WORD COUNT COMPLIANCE):
   - slot1.md >= 1500 中文字符；slot2.md, slot3.md, slot4.md >= 1000 中文字符。
4. 微信排版与格式完整性审查 (TYPOGRAPHY & FORMATTING):
   - 图注必须遵循 `图 X ｜ 标题` 规范，严禁未替换占位符。

Return ONLY a single valid JSON object (no markdown prose outside JSON) matching this exact schema:
{{
  "schema_version": "1.0",
  "review_attempt_id": "{attempt_id_str}",
  "article_hashes": {hashes_json},
  "overall_verdict": "PASS" | "FAIL",
  "slots": [
    {{
      "slot": 1,
      "verdict": "PASS" | "FAIL",
      "comments": "Concise review summary for Slot 1",
      "findings": ["Exact defect or empty list if PASS"]
    }},
    {{
      "slot": 2,
      "verdict": "PASS" | "FAIL",
      "comments": "...",
      "findings": []
    }},
    {{
      "slot": 3,
      "verdict": "PASS" | "FAIL",
      "comments": "...",
      "findings": []
    }},
    {{
      "slot": 4,
      "verdict": "PASS" | "FAIL",
      "comments": "...",
      "findings": []
    }}
  ]
}}

Rules:
- `overall_verdict` MUST be "PASS" if and only if ALL 4 slots have `verdict`: "PASS".
- If any slot fails, set its `verdict` to "FAIL", set `overall_verdict` to "FAIL", and list actionable defects in `findings`.
- Do not write files or execute shell commands. The Python Controller will save your final response to:
{report_file.resolve()}"""

    ordered_candidates = model_candidates if active_job is not None else _order_available_candidates(model_candidates)
    cascade_chain = [item["model_id"] for item in ordered_candidates]
    last_error = ""

    pending_job = active_job
    for attempt_idx, model_id in enumerate(cascade_chain, 1):
        resuming_job = bool(pending_job and pending_job.get("model_id") == model_id)
        if pending_job and not resuming_job:
            continue
        if not resuming_job:
            blocked, rem_s, _ = _is_model_temporarily_unavailable(model_id)
            if blocked and rem_s > 65.0 and any(
                not _is_model_temporarily_unavailable(mid)[0] for mid in cascade_chain
            ):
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
                _throttle_worker_dispatch(payload_chars=len(prompt), model_id=model_id, role="reviewer")
                reviewer_scope = _sha256_bytes(str(run_dir.resolve()).encode("utf-8"))[:8]
                print(f"  [文章审核] 正在启动总编审核 Worker (模型={model_id})...")
                start_res = core.CLIENT.start_worker(
                    raw_root=project_root,
                    role="reviewer",
                    task=prompt,
                    model_id=model_id,
                    worker_slot=f"lead_reviewer_{reviewer_scope}",
                    session_strategy="new",
                    allow_over_limit=allow_over_limit,
                    result_path=str(report_file),
                    input_signature=resume_signature or "",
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
                        "Reviewer start returned no job_id; inspect the saved local CLI job record before any retry."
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
                        timeout_seconds=chunk_wait, poll_interval=5.0,
                    )
                    st = wait_info.get("state") or wait_info.get("terminal_state")
                    reviewer_session_id = wait_info.get("session_id") or wait_info.get("sessionId") or reviewer_session_id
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
                if st == "outcome_unknown":
                    break

            rep_ok = report_file.exists() and report_file.stat().st_size > 30
            usage = term_res.get("usage_so_far", term_res.get("usage", {}))
            _reconcile_worker_usage(model_id, usage)
            if st == "completed" and rep_ok:
                rep_text = report_file.read_text(encoding="utf-8", errors="replace")
                parsed_rev = parse_structured_review_json(
                    rep_text,
                    expected_attempt_id=attempt_id_str,
                    expected_hashes=article_hashes or None,
                    slot_count=4,
                )
                if parsed_rev["status"] in ("OUTPUT_TRUNCATED", "OUTPUT_INVALID") and attempt_idx < len(cascade_chain):
                    _record_model_attempt(project_root, "reviewer", model_id, job_id, parsed_rev["status"].lower(), attempt_started, catalog_source, candidate, usage)
                    print(f"  [文章审核恢复] 模型 {model_id} 输出异常 ({parsed_rev['status']}: {parsed_rev['error']})，切换下一个已授权审核模型重审...")
                    pending_job = None
                    report_file.unlink(missing_ok=True)
                    continue
                if parsed_rev["data"] is not None:
                    _atomic_write_json(run_dir / "review_report.json", parsed_rev["data"])
                    report_file.write_text(render_review_markdown(parsed_rev["data"]), encoding="utf-8")
                _record_model_attempt(project_root, "reviewer", model_id, job_id, "completed", attempt_started, catalog_source, candidate, usage)
                _atomic_write_json(job_state_path, {
                    "state": "completed", "input_signature": resume_signature,
                    "model_id": model_id, "job_id": job_id,
                    "session_id": reviewer_session_id,
                    "output_sha256": _sha256_bytes(report_file.read_bytes()),
                })
                return {
                    "success": True,
                    "job_id": job_id,
                    "model": model_id,
                    "terminal_state": "completed",
                    "report_file": str(report_file),
                    "recovery_count": max(0, attempt_idx - 1),
                    "usage": usage,
                }
            else:
                _note_worker_rate_limit(term_res.get("error"), model_id=model_id)
                last_error = f"State: {st}, report_exists: {report_file.exists()}"
                _record_model_attempt(project_root, "reviewer", model_id, job_id, str(st or "timeout"), attempt_started, catalog_source, candidate, usage)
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
                "Reviewer dispatch raised before returning a job_id; inspect the saved local CLI job record before any retry."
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
        "refresh_interval_seconds": _MODEL_ROUTE_CACHE_TTL_SECONDS,
        "writer_order": [item["model_id"] for item in routes["writer"]],
        "reviewer_order": [item["model_id"] for item in routes["reviewer"]],
        "candidates": {
            role: [
                {
                    "model_id": item["model_id"],
                    "name": item.get("name") or item["model_id"],
                    "status": item.get("model_status", "listed"),
                    "pricing_class": item["pricing_class"],
                    "estimated_cost_usd": item.get("estimated_cost_usd"),
                }
                for item in routes[role]
            ]
            for role in ("translator", "writer", "reviewer", "recovery", "classification")
        },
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
        raw_slot = item.get("slot") if isinstance(item, dict) else None
        if raw_slot is not None and int(raw_slot) != idx:
            raise ValueError(f"[Slot Mapping Error] Expected slot {idx}, got {raw_slot}")
        if idx in (2, 3, 4) and not str((item or {}).get("topic_name") or "").strip():
            raise ValueError(f"[Slot Mapping Error] Slot {idx} has empty/None topic_name")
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
    REVIEW_PASS = "REVIEW_PASS"
    REVIEW_QUALITY_FAIL = "REVIEW_QUALITY_FAIL"
    REVIEW_OUTPUT_ERROR = "REVIEW_OUTPUT_ERROR"
    REVIEW_RETRY_EXHAUSTED = "REVIEW_RETRY_EXHAUSTED"

    review_report = target_dir / "review_report.md"
    review_manifest_path = target_dir / "review_report.manifest.json"
    review_state_path = target_dir / "review_state.json"

    def _slot_sha256(slot_idx: int) -> str:
        p = target_dir / f"slot{slot_idx}.md"
        return _sha256_bytes(p.read_bytes()) if p.is_file() else ""

    def _parse_reviewer_output(
        res: dict,
        report_path: Path,
        slot_count: int,
        expected_attempt_id: str | None = None,
        expected_hashes: dict[str, str] | None = None,
    ) -> tuple[str, str, dict[int, list[str]], str]:
        json_path = report_path.parent / "review_report.json"
        if not res.get("success") or (not json_path.is_file() and not report_path.is_file()):
            return REVIEW_OUTPUT_ERROR, "WORKER_OR_MISSING_REPORT", {}, ""
        raw_text = (
            json_path.read_text(encoding="utf-8", errors="replace")
            if json_path.is_file()
            else report_path.read_text(encoding="utf-8", errors="replace")
        )
        if not raw_text.strip():
            return REVIEW_OUTPUT_ERROR, "EMPTY_REPORT", {}, raw_text
        parsed = parse_structured_review_json(
            raw_text,
            expected_attempt_id=expected_attempt_id,
            expected_hashes=expected_hashes,
            slot_count=slot_count,
        )
        status = parsed["status"]
        if status == "VALID_PASS":
            return REVIEW_PASS, "VALID_PASS", {}, raw_text
        if status == "VALID_FAIL":
            return REVIEW_QUALITY_FAIL, "VALID_FAIL", parsed["slot_issues"], raw_text
        return REVIEW_OUTPUT_ERROR, status, {}, raw_text

    def _load_or_init_review_state() -> dict:
        if review_state_path.is_file():
            try:
                data = json.loads(review_state_path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and isinstance(data.get("slots"), dict):
                    return data
            except (OSError, ValueError, json.JSONDecodeError):
                pass
        return {
            "schema_version": 1,
            "pipeline_run_id": target_dir.name,
            "overall_status": "PENDING",
            "reviewer_output_retries": 0,
            "writer_repair_retries": 0,
            "slots": {},
            "history": [],
        }

    def _compute_review_inputs_and_sig() -> tuple[dict, str]:
        inputs = {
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
                inputs["translation_manifest_sha256"] = _sha256_bytes(translation_manifest.read_bytes())
        sig = _sha256_bytes(
            json.dumps(inputs, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        )
        return inputs, sig

    review_inputs, review_signature = _compute_review_inputs_and_sig()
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

    article_review_recoveries = 0
    reviewer_output_retries = 0
    writer_repair_retries = 0
    final_review_status = REVIEW_PASS if review_reused else "PENDING"
    review_state = _load_or_init_review_state()
    if review_reused:
        print("[Orchestrator] Reusing hash-verified Reviewer PASS; no duplicate Reviewer job.")
        rev_res = {
            "success": True, "job_id": review_manifest.get("job_id", "cached_disk"),
            "model": review_manifest.get("model_id"), "terminal_state": "completed",
            "report_file": str(review_report), "usage": {}, "reused_cache": True,
            "review_status": REVIEW_PASS,
        }
    else:
        try:
            max_article_repair_rounds = max(0, int(os.environ.get("WECHAT_ARTICLE_REVIEW_MAX_ROUNDS", "2")))
        except ValueError:
            max_article_repair_rounds = 2
        try:
            max_output_retries = max(0, int(os.environ.get("WECHAT_REVIEWER_OUTPUT_MAX_RETRIES", "2")))
        except ValueError:
            max_output_retries = 2

        rev_res = {"success": False, "error": "Reviewer did not run."}
        attempt_idx = 0
        while True:
            attempt_idx += 1
            review_inputs, review_signature = _compute_review_inputs_and_sig()
            print(f"\n[Orchestrator] Dispatching Reviewer for quality assurance (attempt {attempt_idx}, output_retries={reviewer_output_retries}, quality_repairs={writer_repair_retries})...")
            attempt_review_sig = _sha256_bytes(
                f"{review_signature}:output_retry:{reviewer_output_retries}".encode("utf-8")
            )
            rev_res = run_free_reviewer_worker(
                project_root, target_dir,
                model_candidates=routes["reviewer"],
                catalog_source=snapshot.source,
                allow_over_limit=allow_over_limit,
                timeout_seconds=reviewer_timeout,
                resume_signature=attempt_review_sig,
            )
            status, parser_status, slot_issues, report_text = _parse_reviewer_output(
                rev_res, review_report, len(bundle_plan)
            )
            now_iso = datetime.now().isoformat()
            raw_report_sha = _sha256_bytes(report_text.encode("utf-8")) if report_text else None

            if status == REVIEW_OUTPUT_ERROR:
                err_report_path = target_dir / f"review_report.attempt{attempt_idx}.output_error.md"
                if report_text:
                    _atomic_write_text(err_report_path, report_text)
                review_state["history"].append({
                    "round": attempt_idx,
                    "attempt_type": "reviewer_audit",
                    "timestamp": now_iso,
                    "model_id": rev_res.get("model"),
                    "job_id": rev_res.get("job_id"),
                    "raw_report_path": str(err_report_path) if report_text else None,
                    "raw_report_sha256": raw_report_sha,
                    "parser_status": parser_status,
                    "final_status": REVIEW_OUTPUT_ERROR,
                    "affected_slots": [],
                })
                if reviewer_output_retries < max_output_retries:
                    reviewer_output_retries += 1
                    review_state["reviewer_output_retries"] = reviewer_output_retries
                    review_state["overall_status"] = REVIEW_OUTPUT_ERROR
                    _atomic_write_json(review_state_path, review_state)
                    print(f"  [文章审核闭环] Reviewer 输出异常 ({parser_status})，不重写文章，仅重试 Reviewer ({reviewer_output_retries}/{max_output_retries})...")
                    continue
                final_review_status = REVIEW_RETRY_EXHAUSTED
                review_state["overall_status"] = REVIEW_RETRY_EXHAUSTED
                _atomic_write_json(review_state_path, review_state)
                break

            if status == REVIEW_PASS:
                for idx in range(1, len(bundle_plan) + 1):
                    review_state["slots"][str(idx)] = {
                        "slot": idx,
                        "article_path": str(target_dir / f"slot{idx}.md"),
                        "article_sha256": _slot_sha256(idx),
                        "status": REVIEW_PASS,
                        "finding_ids": [],
                        "round": attempt_idx,
                        "model_id": rev_res.get("model"),
                        "job_id": rev_res.get("job_id"),
                        "report_path": str(review_report),
                        "report_sha256": raw_report_sha,
                        "updated_at": now_iso,
                    }
                review_state["overall_status"] = REVIEW_PASS
                review_state["history"].append({
                    "round": attempt_idx,
                    "attempt_type": "reviewer_audit",
                    "timestamp": now_iso,
                    "model_id": rev_res.get("model"),
                    "job_id": rev_res.get("job_id"),
                    "raw_report_path": str(review_report),
                    "raw_report_sha256": raw_report_sha,
                    "parser_status": parser_status,
                    "final_status": REVIEW_PASS,
                    "affected_slots": [],
                })
                _atomic_write_json(review_state_path, review_state)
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
                final_review_status = REVIEW_PASS
                break

            # status == REVIEW_QUALITY_FAIL
            fail_report_path = target_dir / f"review_report.round{writer_repair_retries + 1}.fail.md"
            _atomic_write_text(fail_report_path, report_text)
            for idx in range(1, len(bundle_plan) + 1):
                if idx in slot_issues:
                    review_state["slots"][str(idx)] = {
                        "slot": idx,
                        "article_path": str(target_dir / f"slot{idx}.md"),
                        "article_sha256": _slot_sha256(idx),
                        "status": REVIEW_QUALITY_FAIL,
                        "finding_ids": [ln[:80] for ln in slot_issues[idx][:5]],
                        "round": attempt_idx,
                        "model_id": rev_res.get("model"),
                        "job_id": rev_res.get("job_id"),
                        "report_path": str(fail_report_path),
                        "report_sha256": raw_report_sha,
                        "updated_at": now_iso,
                    }
                else:
                    review_state["slots"][str(idx)] = {
                        "slot": idx,
                        "article_path": str(target_dir / f"slot{idx}.md"),
                        "article_sha256": _slot_sha256(idx),
                        "status": REVIEW_PASS,
                        "finding_ids": [],
                        "round": attempt_idx,
                        "model_id": rev_res.get("model"),
                        "job_id": rev_res.get("job_id"),
                        "report_path": str(fail_report_path),
                        "report_sha256": raw_report_sha,
                        "updated_at": now_iso,
                    }

            review_state["history"].append({
                "round": attempt_idx,
                "attempt_type": "reviewer_audit",
                "timestamp": now_iso,
                "model_id": rev_res.get("model"),
                "job_id": rev_res.get("job_id"),
                "raw_report_path": str(fail_report_path),
                "raw_report_sha256": raw_report_sha,
                "parser_status": parser_status,
                "final_status": REVIEW_QUALITY_FAIL,
                "affected_slots": sorted(slot_issues.keys()),
            })

            if writer_repair_retries >= max_article_repair_rounds:
                final_review_status = REVIEW_RETRY_EXHAUSTED
                review_state["overall_status"] = REVIEW_RETRY_EXHAUSTED
                _atomic_write_json(review_state_path, review_state)
                break

            writer_repair_retries += 1
            article_review_recoveries += 1
            review_state["writer_repair_retries"] = writer_repair_retries
            review_state["overall_status"] = REVIEW_QUALITY_FAIL
            _atomic_write_json(review_state_path, review_state)
            print(
                f"  [文章审核闭环] 第 {writer_repair_retries} 轮总编审核返回 FAIL，定位到篇目={sorted(slot_issues.keys())}，开始定向修复..."
            )
            repaired_any = False
            before_hashes = {}
            after_hashes = {}
            max_article_slot_rebuilds = 1
            slot_rebuild_counts: dict[int, int] = review_state.setdefault("slot_rebuild_counts", {})
            for s_idx, issue_lines in sorted(slot_issues.items()):
                if not (1 <= s_idx <= len(bundle_plan)):
                    continue
                if not issue_lines:
                    # Defensive guard: never dispatch repair for a slot without concrete negative findings
                    continue
                item = bundle_plan[s_idx - 1]
                slot_file = target_dir / f"slot{s_idx}.md"
                slot_manifest_path = target_dir / f"slot{s_idx}.manifest.json"
                req = 1500 if s_idx == 1 else 1000
                existing_md = slot_file.read_text(encoding="utf-8", errors="replace") if slot_file.is_file() else ""
                before_hash = _slot_sha256(s_idx)
                before_hashes[str(s_idx)] = before_hash
                base_slot_sig = _slot_cache_signature(
                    item,
                    paper_bundle_path if s_idx == 1 else None,
                    full_translation_path if s_idx == 1 else None,
                    translated_captions_path if s_idx == 1 else None,
                    figures_cdn_map if s_idx == 1 else None,
                    [candidate["model_id"] for candidate in routes["writer"]],
                )
                findings_text = "\n".join(f"- {ln}" for ln in issue_lines)
                repair_slot_sig = _sha256_bytes(
                    f"{base_slot_sig}:review_fix:{writer_repair_retries}:{_sha256_bytes(findings_text.encode('utf-8'))}".encode("utf-8")
                )
                writer_res = run_free_writer_worker(
                    project_root, item, slot_file,
                    model_candidates=routes["writer"],
                    catalog_source=snapshot.source,
                    allow_over_limit=allow_over_limit,
                    paper_bundle_path=paper_bundle_path if s_idx == 1 else None,
                    figures_cdn_map=figures_cdn_map if s_idx == 1 else None,
                    full_translation_path=full_translation_path if s_idx == 1 else None,
                    translated_captions_path=translated_captions_path if s_idx == 1 else None,
                    timeout_seconds=writer_timeout,
                    resume_signature=repair_slot_sig,
                    reviewer_feedback_context={
                        "findings": findings_text,
                        "existing_markdown": existing_md,
                    },
                )
                repaired_text = slot_file.read_text(encoding="utf-8") if slot_file.is_file() else ""
                repaired_chars = count_chinese_chars(repaired_text) if repaired_text else 0
                after_hash = _slot_sha256(s_idx)
                repair_outcome = "REPAIR_SUCCESS"
                if not writer_res.get("success") or not slot_file.is_file():
                    repair_outcome = "REPAIR_FAILED"
                elif repaired_chars < req or "# " not in repaired_text or re.search(r"\{\{FIG\d+_URL\}\}", repaired_text):
                    repair_outcome = "REPAIR_INVALID"
                elif after_hash == before_hash:
                    repair_outcome = "REPAIR_UNCHANGED"

                if repair_outcome != "REPAIR_SUCCESS":
                    used_rebuilds = int(slot_rebuild_counts.get(s_idx, 0) or 0)
                    if used_rebuilds >= max_article_slot_rebuilds:
                        review_state["slots"][str(s_idx)]["status"] = "REVIEW_RETRY_EXHAUSTED"
                        review_state["slots"][str(s_idx)]["repair_status"] = repair_outcome
                        review_state["overall_status"] = REVIEW_RETRY_EXHAUSTED
                        _atomic_write_json(review_state_path, review_state)
                        raise RuntimeError(
                            f"[Article Review Repair Exhausted] Slot {s_idx} ended in {repair_outcome} "
                            f"after {used_rebuilds} article rebuild(s) (hash={after_hash})."
                        )
                    # Trigger Stage 6 Article-Content Slot Rebuild preserving original topic, source, PDF, and assets
                    slot_rebuild_counts[s_idx] = used_rebuilds + 1
                    review_state["slots"][str(s_idx)]["status"] = "ARTICLE_SLOT_REBUILD"
                    review_state["slots"][str(s_idx)]["repair_status"] = repair_outcome
                    review_state["history"].append({
                        "round": writer_repair_retries,
                        "attempt_type": "article_slot_rebuild",
                        "slot": s_idx,
                        "reason": repair_outcome,
                        "before_hash": before_hash,
                        "timestamp": datetime.now().isoformat(),
                    })
                    _atomic_write_json(review_state_path, review_state)
                    rebuild_sig = _sha256_bytes(
                        f"{base_slot_sig}:article_slot_rebuild:{used_rebuilds + 1}".encode("utf-8")
                    )
                    writer_res = run_free_writer_worker(
                        project_root, item, slot_file,
                        model_candidates=routes["writer"],
                        catalog_source=snapshot.source,
                        allow_over_limit=allow_over_limit,
                        paper_bundle_path=paper_bundle_path if s_idx == 1 else None,
                        figures_cdn_map=figures_cdn_map if s_idx == 1 else None,
                        full_translation_path=full_translation_path if s_idx == 1 else None,
                        translated_captions_path=translated_captions_path if s_idx == 1 else None,
                        timeout_seconds=writer_timeout,
                        resume_signature=rebuild_sig,
                        reviewer_feedback_context=None,
                    )
                    if not writer_res.get("success") or not slot_file.is_file():
                        review_state["slots"][str(s_idx)]["status"] = "REVIEW_RETRY_EXHAUSTED"
                        review_state["overall_status"] = REVIEW_RETRY_EXHAUSTED
                        _atomic_write_json(review_state_path, review_state)
                        raise RuntimeError(
                            f"[Article Slot Rebuild Failed] Slot {s_idx} rebuild failed: {writer_res.get('error')}"
                        )
                    repaired_text = slot_file.read_text(encoding="utf-8")
                    repaired_chars = count_chinese_chars(repaired_text)
                    if repaired_chars < req or "# " not in repaired_text or re.search(r"\{\{FIG\d+_URL\}\}", repaired_text):
                        review_state["slots"][str(s_idx)]["status"] = "REVIEW_RETRY_EXHAUSTED"
                        review_state["overall_status"] = REVIEW_RETRY_EXHAUSTED
                        _atomic_write_json(review_state_path, review_state)
                        raise RuntimeError(
                            f"[Article Slot Rebuild Invalid] Slot {s_idx} failed deterministic validation after rebuild "
                            f"(chars={repaired_chars}, required={req})."
                        )
                    after_hash = _slot_sha256(s_idx)

                after_hashes[str(s_idx)] = after_hash
                _atomic_write_json(
                    slot_manifest_path,
                    {
                        "slot": s_idx, "input_signature": repair_slot_sig,
                        "output_sha256": after_hash,
                        "prompt_version": WRITER_PROMPT_VERSION,
                        "model_id": writer_res.get("model"), "job_id": writer_res.get("job_id"),
                        "remote_job_state": writer_res.get("terminal_state"),
                        "artifact_state": writer_res.get("artifact_state", "ARTIFACT_READY_CONFIRMED"),
                        "validation_status": "WRITER_OUTPUT_VALID",
                        "chinese_char_count": repaired_chars,
                        "review_repair_round": writer_repair_retries,
                    },
                )
                if writer_res.get("terminal_state") == "completed":
                    (target_dir / f"slot{s_idx}.md.job.json").unlink(missing_ok=True)
                if s_idx - 1 < len(results["slots"]):
                    results["slots"][s_idx - 1] = writer_res
                if checkpoint_store:
                    checkpoint_store.checkpoint_article_stage(
                        s_idx, "WRITER", "COMPLETED", repair_slot_sig,
                        [slot_file, slot_manifest_path],
                        {"job_id": writer_res.get("job_id"), "model_id": writer_res.get("model"),
                         "review_repair_round": writer_repair_retries},
                    )
                # Invalidate only the modified slot's verdict; unmodified slots keep their PASS.
                review_state["slots"][str(s_idx)]["status"] = "PENDING"
                review_state["slots"][str(s_idx)]["article_sha256"] = after_hash
                repaired_any = True
            review_state["history"].append({
                "round": writer_repair_retries,
                "attempt_type": "writer_repair",
                "timestamp": datetime.now().isoformat(),
                "affected_slots": sorted(slot_issues.keys()),
                "before_hashes": before_hashes,
                "after_hashes": after_hashes,
            })
            _atomic_write_json(review_state_path, review_state)
            if not repaired_any:
                break

    if isinstance(rev_res, dict):
        rev_res["review_status"] = final_review_status
        rev_res["reviewer_output_retries"] = reviewer_output_retries
        rev_res["writer_repair_retries"] = writer_repair_retries

    results["reviewer"] = rev_res
    results["reviewer"]["reused_cache"] = review_reused
    results["reviewer"]["review_recovery_rounds"] = article_review_recoveries
    translation_rec = int((results.get("translation") or {}).get("recovery_count") or 0)
    writer_rec = sum(int(s.get("recovery_count") or 0) for s in results["slots"] if isinstance(s, dict))
    reviewer_rec = (int(rev_res.get("recovery_count") or 0) if isinstance(rev_res, dict) else 0) + article_review_recoveries
    results["recovery_count"] = translation_rec + writer_rec + reviewer_rec
    results["recovery_details"] = {
        "translation_recoveries": translation_rec,
        "writer_recoveries": writer_rec,
        "reviewer_recoveries": reviewer_rec,
    }
    return results

