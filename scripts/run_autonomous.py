"""Single-entry autonomous runner for both WeChat draft accounts.

This controller owns run identity, per-account isolation, restart recovery,
event logging, and bounded reconciliation of Worker Jobs. Draft publication
and mass-send are deliberately outside this workflow.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import socket
import sys
import tempfile
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.pipeline_resume import PipelineRunStore, _process_is_alive
from scripts.common import read_json
from scripts.opencode_usage import append_usage_record


ACCOUNTS = (
    ("guoke_lowcarbon", "国科低碳视界"),
    ("research_subscription", "成核生长"),
)
ACTIVE_STATES = {
    "CREATED", "PREFLIGHT", "RUNNING", "RECOVERING", "FAILED_PREFLIGHT",
    "NEEDS_RECOVERY", "COLLECTION_PENDING", "WAITING_FOR_WORKERS",
}


def _now() -> str:
    return datetime.now().astimezone().isoformat()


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


def _redact_text(value: str) -> str:
    value = re.sub(
        r"(?i)(access_token|appsecret|app_secret|cookie|authorization|token)(\s*[=:]\s*)[^&\s,;]+",
        r"\1\2[REDACTED]",
        value,
    )
    return value


def _safe_payload(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            str(key): _safe_payload(item)
            for key, item in value.items()
            if not (
                any(word in str(key).lower() for word in ("secret", "cookie", "authorization"))
                or re.search(
                    r"(?:^|_)(?:access|refresh|api|bearer|wx)?_?token$",
                    str(key).lower(),
                )
            )
        }
    if isinstance(value, list):
        return [_safe_payload(item) for item in value]
    if isinstance(value, str):
        return _redact_text(value)
    return value


def _append_jsonl(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(_safe_payload(payload), ensure_ascii=False, sort_keys=True) + "\n")
        stream.flush()
        os.fsync(stream.fileno())


class _Tee:
    def __init__(self, console, file_handle):
        self.console = console
        self.file_handle = file_handle

    def write(self, value):
        safe = _redact_text(str(value))
        self.console.write(safe)
        self.file_handle.write(safe)
        self.file_handle.flush()
        return len(value)

    def flush(self):
        self.console.flush()
        self.file_handle.flush()

    def isatty(self):
        return False


def _controller_root() -> Path:
    return ROOT / "data" / "autonomous_runs"


def _new_run_id() -> str:
    return datetime.now().astimezone().strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:8]


def _find_incomplete_runs(root: Path) -> list[Path]:
    matches = []
    if not root.exists():
        return matches
    for path in root.glob("**/controller_manifest.json"):
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if manifest.get("status") in ACTIVE_STATES:
            matches.append(path.parent.resolve())
    return sorted(matches)


def _acquire_lock(run_dir: Path):
    lock_path = run_dir / ".controller-lease.json"
    lease = {"pid": os.getpid(), "hostname": socket.gethostname(), "created_at": _now()}
    for _ in range(2):
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(lease, stream, ensure_ascii=False)
                stream.flush()
                os.fsync(stream.fileno())
            return lock_path
        except FileExistsError:
            try:
                old = json.loads(lock_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                raise RuntimeError(f"Unreadable controller lease; refusing concurrent execution: {lock_path}")
            if old.get("hostname") != socket.gethostname():
                raise RuntimeError("Controller lease belongs to another host; refusing to steal it.")
            if _process_is_alive(int(old.get("pid", 0))):
                raise RuntimeError(f"Another controller process is still active (PID {old.get('pid')}).")
            lock_path.unlink(missing_ok=True)
    raise RuntimeError("Unable to acquire the controller process lease.")


def _preflight_browser_runtime() -> dict[str, Any]:
    """Verify the existing Edge CDP endpoint is reachable before any Worker work.

    This project reuses the user's already running, logged-in Edge instance.
    Preflight must not launch a separate browser or profile.
    """
    try:
        from scripts.edge_cdp import check_cdp_endpoint, resolve_cdp_endpoint, load_browser_config
    except ImportError:
        from edge_cdp import check_cdp_endpoint, resolve_cdp_endpoint, load_browser_config
    endpoint = resolve_cdp_endpoint(load_browser_config())
    result = check_cdp_endpoint(endpoint)
    if not result.get("available"):
        raise RuntimeError(
            f"Edge CDP endpoint is not available at {endpoint}: "
            f"{result.get('error_type')}: {result.get('error')}. "
            f"{result.get('user_action')}"
        )
    result["connection_mode"] = "edge_cdp_existing_browser"
    return result


def _session_preflight_failure_state(auth_state: str, auth_reason: str) -> str:
    if auth_state == "login_required":
        return "SESSION_EXPIRED"
    if auth_reason == "account_identity_mismatch":
        return "ACCOUNT_IDENTITY_MISMATCH"
    return "SESSION_AUTH_UNVERIFIED"


def _preflight_wechat_sessions(account_report: dict[str, Any]) -> dict[str, str]:
    """Verify both WeChat accounts are positively identified on the running Edge (CDP).

    Connects to the existing Edge instance and finds a unique authenticated tab per
    account. Never launches browsers/profiles and never opens QR/login windows.
    """
    try:
        from scripts.edge_cdp import open_account_session, resolve_cdp_endpoint, load_browser_config
        from scripts.edge_cdp import (
            EdgeCDPEndpointUnavailable, EdgeCDPAccountTabNotFound,
            EdgeCDPAccountIdentityUnverified, EdgeCDPConcurrentOperation,
        )
    except ImportError:
        from edge_cdp import open_account_session, resolve_cdp_endpoint, load_browser_config
        from edge_cdp import (
            EdgeCDPEndpointUnavailable, EdgeCDPAccountTabNotFound,
            EdgeCDPAccountIdentityUnverified, EdgeCDPConcurrentOperation,
        )

    browser_config_path = ROOT / "config" / "browser.json"
    if not browser_config_path.is_file():
        raise RuntimeError(f"Required local browser config is missing: {browser_config_path}")
    browser_cfg = load_browser_config(browser_config_path)
    selectors = browser_cfg.get("selectors", {}) if isinstance(browser_cfg, dict) else {}
    account_selector = selectors.get("account_name", "") if isinstance(selectors, dict) else ""
    if not isinstance(account_selector, str) or not account_selector.strip():
        raise RuntimeError("config/browser.json must define selectors.account_name for account preflight.")
    endpoint = resolve_cdp_endpoint(browser_cfg)

    statuses: dict[str, str] = {}
    failures: list[str] = []
    for account_key, details in account_report.items():
        session = None
        try:
            session = open_account_session(
                account_key,
                browser_config_path=browser_config_path,
                endpoint=endpoint,
                require_unique_lock=True,
            )
            statuses[account_key] = "SESSION_READY_ACCOUNT_VERIFIED"
        except EdgeCDPEndpointUnavailable as exc:
            statuses[account_key] = "EDGE_CDP_UNAVAILABLE"
            failures.append(f"{account_key} [EDGE_CDP_UNAVAILABLE]: {exc}")
        except EdgeCDPAccountTabNotFound as exc:
            statuses[account_key] = "WECHAT_TAB_NOT_FOUND"
            failures.append(f"{account_key} [WECHAT_TAB_NOT_FOUND]: {exc}")
        except (EdgeCDPAccountIdentityUnverified, EdgeCDPConcurrentOperation) as exc:
            statuses[account_key] = "SESSION_AUTH_UNVERIFIED"
            failures.append(f"{account_key} [SESSION_AUTH_UNVERIFIED]: {exc}")
        except Exception as exc:
            statuses[account_key] = "SESSION_PREFLIGHT_FAILED"
            failures.append(f"{account_key} [SESSION_PREFLIGHT_FAILED]: {type(exc).__name__}: {exc}")
        finally:
            if session is not None:
                try:
                    session.disconnect()
                except Exception:
                    pass
    if failures:
        raise RuntimeError("WeChat session preflight failed: " + " | ".join(failures))
    return statuses


COLLECTION_PILLAR_IDS = (
    "scientific_agents",
    "computational_chemistry",
    "multiscale_simulation",
    "scientific_ml",
    "research_data",
    "literature_manuscript",
    "industrial_rd",
)


def _validate_local_collection_assets() -> dict[str, Any]:
    """Validate both accounts' seven album mappings and native profile-card assets."""
    from scripts.collections import load_native_profile_card, resolve_collection
    from scripts.native_collection_assigner import album_id_from_url

    report: dict[str, Any] = {}
    for account_key, label in ACCOUNTS:
        validated = []
        for pillar_id in COLLECTION_PILLAR_IDS:
            _, account, collection = resolve_collection(account_key, pillar_id)
            collection_name = str(collection.get("name") or "").strip()
            if not collection_name:
                raise RuntimeError(
                    f"Collection name is empty for {account_key}/{pillar_id}."
                )
            album_id = album_id_from_url(collection.get("url", ""))
            if not account.get("biz_id"):
                raise RuntimeError(f"collections.json is missing biz_id for {account_key}.")
            validated.append({
                "pillar_id": pillar_id,
                "collection_name": collection_name,
                "album_id": album_id,
            })
        _, profile_card_path = load_native_profile_card(account_key)
        report[account_key] = {
            "display_name": label,
            "validated_collection_count": len(validated),
            "profile_card_path": str(profile_card_path),
            "collections": validated,
        }
    return report


def _preflight() -> dict[str, Any]:
    config_dir = ROOT / "config"
    accounts_path = config_dir / "accounts.json"
    browser_path = config_dir / "browser.json"
    collections_path = config_dir / "collections.json"
    for path in (accounts_path, browser_path, collections_path):
        if not path.is_file():
            raise RuntimeError(f"Required local configuration is missing: {path}")

    accounts_cfg = read_json(accounts_path)
    accounts = accounts_cfg.get("accounts", accounts_cfg)
    browser_cfg = read_json(browser_path)
    selectors = browser_cfg.get("selectors", {})
    required_selectors = (
        "account_name", "title", "collection_article_item", "collection_open",
        "collection_search", "collection_option", "collection_confirm",
        "collection_selected", "save_draft",
    )
    missing = [key for key in required_selectors if not selectors.get(key)]
    if missing:
        raise RuntimeError("config/browser.json is missing live UI selectors: " + ", ".join(missing))
    markers = browser_cfg.get("save_success_markers")
    if not isinstance(markers, list) or not markers or not all(
        isinstance(marker, str) and marker.strip() for marker in markers
    ):
        raise RuntimeError("config/browser.json must define observed save_success_markers.")
    unassigned_text = browser_cfg.get("collection_unassigned_text")
    if not isinstance(unassigned_text, str) or not unassigned_text.strip():
        raise RuntimeError(
            "config/browser.json must define the exact collection_unassigned_text shown by the live editor."
        )

    account_report = {}
    for key, label in ACCOUNTS:
        account = accounts.get(key)
        if not isinstance(account, dict):
            raise RuntimeError(f"config/accounts.json has no account entry: {key}")
        if account.get("allow_api_draft") is not True:
            raise RuntimeError(f"Account {key} does not explicitly allow draft creation.")
        if any(account.get(flag) for flag in (
            "allow_api_publish", "allow_api_mass_send",
            "allow_scheduled_publish", "allow_scheduled_mass_send",
        )):
            raise RuntimeError(
                f"Account {key} must keep publish, scheduled-publish and mass-send permissions disabled."
            )
        profile_value = str(account.get("profile_dir", "")).strip()
        # profile_dir is retained for compatibility with legacy local data, but
        # live browser automation now attaches to the user's running Edge over CDP.
        profile = Path(profile_value) if profile_value else Path(f"data/browser-profiles/{key}")
        if not profile.is_absolute():
            profile = ROOT / profile
        account_report[key] = {
            "label": label,
            "profile_dir": str(profile),
            "draft_transport": "authenticated_edge_cdp_session",
        }

    collection_assets = _validate_local_collection_assets()
    edge_runtime = _preflight_browser_runtime()
    session_statuses = _preflight_wechat_sessions(account_report)

    try:
        from scripts import worker_orchestrator
        if not worker_orchestrator.HAS_OPENCODE:
            raise RuntimeError("OpenCode CLI executable was not found.")
        cli_runtime = worker_orchestrator.core.preflight(ROOT)
        snapshot, policy, routes = worker_orchestrator._load_runtime_model_routes(str(ROOT))
    except Exception as exc:
        raise RuntimeError(f"OpenCode CLI/model preflight failed: {exc}") from exc
    if bool(policy.get("allow_over_limit", False)) or bool(policy.get("paid_fallback_enabled", False)):
        raise RuntimeError("Model policy allows over-limit or paid fallback; autonomous draft run is fail-closed.")
    roles_policy = policy.get("roles", {}) if isinstance(policy.get("roles"), dict) else {}
    if any(
        bool(role_policy.get("allow_paid_fallback", False))
        for role_policy in roles_policy.values() if isinstance(role_policy, dict)
    ):
        raise RuntimeError("At least one role allows paid fallback; autonomous draft run is fail-closed.")
    for role in ("translator", "writer", "reviewer"):
        if not routes.get(role):
            raise RuntimeError(f"No authorized {role} model is available under the current policy.")
        for candidate in routes.get(role, []):
            prices = candidate.get("prices_per_million_tokens") or {}
            if any(prices.get(k) is None for k in ("input", "output", "cache_read", "cache_write")):
                raise RuntimeError(
                    f"Unknown pricing for model {candidate.get('model_id')!r} in role {role!r}; "
                    "unknown-price models must be excluded and cannot authorize Worker dispatch."
                )

    import importlib.metadata
    import platform

    try:
        playwright_version = importlib.metadata.version("playwright")
    except importlib.metadata.PackageNotFoundError:
        playwright_version = None

    def _route_detail(role: str) -> dict[str, Any]:
        candidates = routes.get(role, []) or []
        role_policy = roles_policy.get(role, {}) if isinstance(roles_policy, dict) else {}
        estimates = role_policy.get("estimated_tokens", {}) if isinstance(role_policy, dict) else {}
        detail_candidates = []
        for idx, item in enumerate(candidates):
            prices = item.get("prices_per_million_tokens") or {}
            detail_candidates.append({
                "order": idx + 1,
                "is_primary": idx == 0,
                "model_id": item.get("model_id"),
                "model_name": item.get("name") or item.get("model_id"),
                "status": item.get("model_status") or item.get("availability") or "unknown",
                "availability": item.get("availability"),
                "pricing_class": item.get("pricing_class"),
                "prices_per_million_tokens_usd": {
                    "input": prices.get("input"),
                    "output": prices.get("output"),
                    "cache_read": prices.get("cache_read"),
                    "cache_write": prices.get("cache_write"),
                },
                "estimated_tokens": {
                    "input": (estimates or {}).get("input", 0),
                    "output": (estimates or {}).get("output", 0),
                    "cache_read": (estimates or {}).get("cache_read", 0),
                    "cache_write": (estimates or {}).get("cache_write", 0),
                },
                "estimated_cost_usd": item.get("estimated_cost_usd"),
            })
        return {
            "role": role,
            "primary_model": detail_candidates[0] if detail_candidates else None,
            "candidates": detail_candidates,
            "fallback_order": [c.get("model_id") for c in detail_candidates],
            "authorized_model_ids": [c.get("model_id") for c in detail_candidates],
            "paid_fallback_enabled_for_role": bool(role_policy.get("allow_paid_fallback", False)) if isinstance(role_policy, dict) else False,
            "estimated_tokens": estimates or {},
        }

    worker_authorization = {
        "catalog_fetched_at": snapshot.fetched_at,
        "catalog_source": snapshot.source,
        "catalog_sha256": snapshot.snapshot_sha256,
        "paid_fallback_enabled": bool(policy.get("paid_fallback_enabled", False)),
        "allow_over_limit": bool(policy.get("allow_over_limit", False)),
        "roles": {
            role: _route_detail(role)
            for role in ("translator", "writer", "reviewer")
        },
        "authorized_models": {
            role: [c.get("model_id") for c in (routes.get(role) or [])]
            for role in ("translator", "writer", "reviewer")
        },
        "dispatch_allowed_only_for": "authorized OpenCode CLI jobs under current project policy; draft-only",
    }

    return {
        "project_root": str(ROOT),
        "runtime": {
            "python_executable": str(Path(sys.executable).resolve()),
            "python_version": platform.python_version(),
            "platform": platform.platform(),
            "playwright_version": playwright_version,
            "edge": edge_runtime,
            "worker_engine": "opencode_cli",
            "opencode_cli": cli_runtime,
        },
        "accounts": account_report,
        "collection_assets": collection_assets,
        "wechat_sessions": session_statuses,
        "opencode_cli_available": True,
        "model_catalog_source": snapshot.source,
        "model_catalog_sha256": snapshot.snapshot_sha256,
        "model_catalog_fetched_at": snapshot.fetched_at,
        "model_order": {
            role: [item.get("model_id") for item in routes.get(role, [])]
            for role in ("translator", "writer", "reviewer")
        },
        "worker_authorization": worker_authorization,
        "paid_fallback_enabled": False,
        "publication_enabled": False,
    }


def _new_controller(root: Path) -> tuple[Path, dict[str, Any]]:
    run_id = _new_run_id()
    date_dir = datetime.now().astimezone().strftime("%Y-%m-%d")
    run_dir = root / date_dir / run_id
    run_dir.mkdir(parents=True, exist_ok=False)
    manifest = {
        "schema_version": 1,
        "controller_run_id": run_id,
        "created_at": _now(),
        "updated_at": _now(),
        "status": "CREATED",
        "project_root": str(ROOT),
        "accounts": {
            key: {
                "label": label,
                "status": "PENDING",
                "pipeline_run_id": _new_run_id(),
                "started_at": None,
                "finished_at": None,
            }
            for key, label in ACCOUNTS
        },
    }
    _atomic_json(run_dir / "controller_manifest.json", manifest)
    return run_dir, manifest


def _event(run_dir: Path, manifest: dict[str, Any], name: str, details: dict[str, Any] | None = None):
    payload = {"timestamp": _now(), "event": name, "details": _safe_payload(details or {})}
    _append_jsonl(run_dir / "events.jsonl", payload)
    manifest["updated_at"] = _now()
    _atomic_json(run_dir / "controller_manifest.json", manifest)


def _pipeline_run_dir(account_key: str, pipeline_run_id: str) -> Path:
    date_part = pipeline_run_id[:8]
    date = f"{date_part[:4]}-{date_part[4:6]}-{date_part[6:8]}"
    return ROOT / "data" / "daily_runs" / date / account_key / pipeline_run_id


def _collect_worker_receipts(
    pipeline_run_dirs: Iterable[Path],
    pending_ledger_path: Path | None = None,
    project_root: Path = ROOT,
) -> dict[str, tuple[Path, dict[str, Any]]]:
    """Find unconfirmed receipts in Pipeline folders and the global Worker ledger.

    Translator artifacts are stored beside the paper translation package, which
    may be outside data/daily_runs. The append-only pending ledger is therefore
    the authoritative cross-directory index.
    """
    root = project_root.resolve()
    receipts: dict[str, tuple[Path, dict[str, Any]]] = {}

    def add_receipt(receipt_path: Path, expected_job_id: str | None = None) -> None:
        try:
            resolved = receipt_path.expanduser().resolve()
            if not resolved.is_relative_to(root):
                return
            receipt = json.loads(resolved.read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError):
            return
        job_id = str(receipt.get("job_id") or "")
        if not job_id or (expected_job_id and job_id != str(expected_job_id)):
            return
        if receipt.get("artifact_state") == "ARTIFACT_READY_UNCONFIRMED":
            receipts[job_id] = (resolved, receipt)

    for pipeline_dir in pipeline_run_dirs:
        if not pipeline_dir.is_dir():
            continue
        for receipt_path in pipeline_dir.rglob("*.worker_result.json"):
            add_receipt(receipt_path)

        # Translator chunks are stored beside the source paper, not necessarily
        # inside the daily run. Resolve that exact folder from its saved context.
        source_context = pipeline_dir / "source_context.json"
        if source_context.is_file():
            try:
                context = json.loads(source_context.read_text(encoding="utf-8"))
                paper_dir_value = context.get("paper_dir")
                paper_dir = Path(paper_dir_value) if paper_dir_value else None
                if paper_dir is not None and not paper_dir.is_absolute():
                    paper_dir = root / paper_dir
                if paper_dir is not None and paper_dir.is_dir():
                    translation_dir = paper_dir / "translation"
                    if translation_dir.is_dir():
                        for receipt_path in translation_dir.rglob("*.worker_result.json"):
                            add_receipt(receipt_path)
            except (OSError, ValueError, json.JSONDecodeError):
                pass

    ledger = pending_ledger_path or (root / "data" / "runtime" / "opencode" / "pending_worker_jobs.jsonl")
    if ledger.is_file():
        try:
            lines = ledger.read_text(encoding="utf-8").splitlines()
        except OSError:
            lines = []
        for line in lines:
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            receipt_value = record.get("receipt_path")
            job_id = record.get("job_id")
            if receipt_value and job_id:
                receipt_path = Path(receipt_value)
                if not receipt_path.is_absolute():
                    receipt_path = root / receipt_path
                add_receipt(receipt_path, str(job_id))

    return receipts


def _collect_worker_jobs(
    pipeline_run_dirs: Iterable[Path],
    pending_ledger_path: Path | None = None,
    project_root: Path = ROOT,
) -> dict[str, dict[str, Any]]:
    """Collect resumable jobs from artifact receipts and durable state records."""
    root = project_root.resolve()
    pipelines = list(pipeline_run_dirs)
    jobs: dict[str, dict[str, Any]] = {}

    def add_record(
        record: dict[str, Any],
        *,
        role: str,
        record_path: Path,
        record_kind: str,
        output_path: Path | None = None,
        receipt_path: Path | None = None,
    ) -> None:
        job_id = str(record.get("job_id") or "")
        state = str(record.get("state") or "")
        if not job_id:
            return
        try:
            resolved_record = record_path.resolve()
            if not resolved_record.is_relative_to(root):
                return
        except OSError:
            return
        resolved_output = None
        if output_path is not None:
            try:
                resolved_output = output_path.resolve()
                if not resolved_output.is_relative_to(root):
                    return
            except OSError:
                return
        active = state in {"starting", "running", "outcome_unknown", "artifact_ready_unconfirmed"}
        if not active and job_id not in jobs:
            return
        existing = jobs.get(job_id, {})
        is_receipt = record_kind == "artifact_receipt"
        retained_record_path = existing.get("record_path") if is_receipt else None
        retained_record_kind = existing.get("record_kind") if is_receipt else None
        item = {
            **existing,
            "job_id": job_id,
            "role": record.get("role") or existing.get("role") or role,
            "model_id": record.get("model_id") or existing.get("model_id"),
            "session_id": record.get("session_id") or existing.get("session_id"),
            "chunk_id": record.get("chunk_id") or existing.get("chunk_id"),
            "input_signature": record.get("input_signature") or existing.get("input_signature"),
            "output_sha256": record.get("output_sha256") or existing.get("output_sha256"),
            "final_text_sha256": record.get("final_text_sha256") or existing.get("final_text_sha256"),
            "artifact_path": record.get("artifact_path") or existing.get("artifact_path"),
            "result_path": record.get("result_path") or existing.get("result_path"),
            "artifact_state": record.get("artifact_state") or existing.get("artifact_state"),
            "remote_job_state": record.get("remote_job_state") or existing.get("remote_job_state") or state or "UNKNOWN",
            "record_path": retained_record_path or str(resolved_record),
            "record_kind": retained_record_kind or record_kind,
        }
        if resolved_output is not None:
            item["output_path"] = str(resolved_output)
        if receipt_path is not None:
            try:
                resolved_receipt = receipt_path.resolve()
                if resolved_receipt.is_relative_to(root) and resolved_receipt.is_file():
                    item["receipt_path"] = str(resolved_receipt)
            except OSError:
                pass
        jobs[job_id] = item

    for pipeline_dir in pipelines:
        if not pipeline_dir.is_dir():
            continue
        # Writer and final Reviewer durable sidecars.
        for sidecar in pipeline_dir.rglob("*.job.json"):
            try:
                record = json.loads(sidecar.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(record, dict):
                continue
            output_path = sidecar.with_name(sidecar.name[:-len(".job.json")])
            role = "writer" if record.get("slot") is not None else "reviewer"
            receipt = output_path.with_name(output_path.name + ".worker_result.json")
            add_record(
                record, role=role, record_path=sidecar,
                record_kind="job_sidecar", output_path=output_path,
                receipt_path=receipt,
            )

        source_context = pipeline_dir / "source_context.json"
        if not source_context.is_file():
            continue
        try:
            context = json.loads(source_context.read_text(encoding="utf-8"))
            paper_dir_value = context.get("paper_dir")
            paper_dir = Path(paper_dir_value) if paper_dir_value else None
            if paper_dir is not None and not paper_dir.is_absolute():
                paper_dir = root / paper_dir
            if paper_dir is None or not paper_dir.is_dir():
                continue
            translation_dir = (paper_dir / "translation").resolve()
            if not translation_dir.is_relative_to(root) or not translation_dir.is_dir():
                continue

            for progress_path in translation_dir.rglob("chunks_manifest.json"):
                try:
                    payload = json.loads(progress_path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    continue
                for chunk in payload.get("chunks", []):
                    if not isinstance(chunk, dict):
                        continue
                    chunk_id = str(chunk.get("chunk_id") or "")
                    output_path = progress_path.parent / f"{chunk_id}.zh.md" if chunk_id else None
                    receipt = output_path.with_name(output_path.name + ".worker_result.json") if output_path else None
                    add_record(
                        chunk, role="translator", record_path=progress_path,
                        record_kind="translation_chunk_manifest",
                        output_path=output_path, receipt_path=receipt,
                    )

            for review_sidecar in translation_dir.rglob("translation_review_job.json"):
                try:
                    record = json.loads(review_sidecar.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    continue
                if isinstance(record, dict):
                    add_record(
                        record, role="reviewer", record_path=review_sidecar,
                        record_kind="translation_review_sidecar",
                    )
        except (OSError, ValueError, json.JSONDecodeError):
            continue

    # The append-only global index also covers translations not referenced by a
    # still-present daily pipeline folder.
    receipts = _collect_worker_receipts(
        pipelines, pending_ledger_path=pending_ledger_path, project_root=root
    )
    for job_id, (receipt_file, receipt) in receipts.items():
        add_record(
            receipt, role=str(receipt.get("role") or "worker"),
            record_path=receipt_file, record_kind="artifact_receipt",
            output_path=Path(receipt.get("output_path", "")) if receipt.get("output_path") else None,
            receipt_path=receipt_file,
        )

    # A crash can occur after Popen succeeds but before the role-specific
    # Translator/Writer/Reviewer sidecar records the returned Job ID. Include
    # such unresolved CLI jobs in final reconciliation, even without a receipt.
    cli_jobs_root = root / "data" / "runtime" / "opencode" / "cli_jobs"
    if cli_jobs_root.is_dir():
        for job_record_path in cli_jobs_root.glob("*/job.json"):
            try:
                cli_record = json.loads(job_record_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(cli_record, dict):
                continue
            if cli_record.get("state") not in {
                "starting", "running", "outcome_unknown"
            }:
                continue
            job_id = str(cli_record.get("job_id") or job_record_path.parent.name)
            if job_id in jobs:
                continue
            artifact_value = cli_record.get("artifact_path")
            result_value = cli_record.get("result_path")
            output_value = artifact_value or result_value
            output_path = Path(output_value) if output_value else None
            receipt_path = None
            if artifact_value:
                try:
                    from scripts.worker_artifacts import worker_artifact_paths
                    receipt_path = worker_artifact_paths(artifact_value)["receipt"]
                except (OSError, ValueError):
                    receipt_path = None
            add_record(
                cli_record,
                role=str(cli_record.get("role") or "worker"),
                record_path=job_record_path,
                record_kind="cli_job_record",
                output_path=output_path,
                receipt_path=receipt_path,
            )
    return jobs



def _merge_reconciled_job_record(
    saved: dict[str, Any],
    *,
    job_id: str,
    remote_state: str,
    usage: dict[str, Any] | None = None,
    receipt: dict[str, Any] | None = None,
    output_path: str | Path | None = None,
) -> dict[str, Any]:
    """Merge a confirmed remote terminal state without losing artifact cache identity."""
    if str(saved.get("job_id") or "") != str(job_id):
        return saved
    saved["state"] = remote_state
    saved["remote_job_state"] = remote_state
    saved["reconciled_at"] = _now()
    if usage:
        saved["usage"] = usage
    if remote_state == "completed":
        # A terminal remote state alone is not proof of a usable file artifact.
        # Require a protocol receipt (or a previously persisted sidecar hash) and
        # verify the exact output bytes before marking this job reusable.
        expected_hash = (
            (receipt or {}).get("output_sha256")
            or saved.get("output_sha256")
            or saved.get("final_text_sha256")
        )
        candidate_path = Path(output_path) if output_path else None
        if not expected_hash or not candidate_path or not candidate_path.is_file():
            raise RuntimeError(
                f"Reconciled artifact for job {job_id} is missing its output hash or file."
            )
        actual_hash = hashlib.sha256(candidate_path.read_bytes()).hexdigest()
        if actual_hash != expected_hash:
            raise RuntimeError(
                f"Reconciled artifact hash mismatch for job {job_id}: "
                f"receipt={expected_hash}, file={actual_hash}"
            )
        saved["artifact_state"] = (
            "RESULT_PATH_CONFIRMED"
            if receipt and receipt.get("verification_source") == "cli_final_text_sha256"
            else "ARTIFACT_READY_CONFIRMED"
        )
        saved["output_sha256"] = actual_hash
    elif receipt and remote_state in {"failed", "interrupted"}:
        saved["artifact_state"] = "ARTIFACT_READY_REMOTE_TERMINAL_FAILURE"
    return saved

def _monitor_worker_jobs(pipeline_run_dirs: Iterable[Path], run_dir: Path, timeout_seconds: int) -> list[dict[str, Any]]:
    from scripts import worker_orchestrator

    jobs = _collect_worker_jobs(pipeline_run_dirs)
    results = []
    terminal_states = {"completed", "failed", "interrupted"}

    for job_id, record in jobs.items():
        receipt_path = Path(record["receipt_path"]) if record.get("receipt_path") else None
        receipt = {}
        if receipt_path and receipt_path.is_file():
            try:
                receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                receipt = {}

        remote_state = str(
            receipt.get("remote_job_state")
            or record.get("remote_job_state")
            or "UNKNOWN"
        )
        terminal_payload = {}
        deadline = time.monotonic() + max(0, timeout_seconds)
        retry_delay = 1.0

        if remote_state not in terminal_states:
            while time.monotonic() < deadline:
                try:
                    remaining = max(0.0, deadline - time.monotonic())
                    info = worker_orchestrator.core.CLIENT.wait_result(
                        job_id=job_id, raw_root=str(ROOT),
                        timeout_seconds=min(5, max(1, int(remaining))),
                        poll_interval=2.0,
                    )
                    remote_state = info.get("state") or info.get("terminal_state") or remote_state
                    if remote_state in terminal_states:
                        for result_attempt in range(3):
                            try:
                                terminal_payload = worker_orchestrator.core.CLIENT.job_result(
                                    job_id=job_id, raw_root=str(ROOT)
                                )
                                break
                            except Exception:
                                if result_attempt == 2:
                                    terminal_payload = {}
                                else:
                                    time.sleep(float(result_attempt + 1))
                        remote_state = (
                            terminal_payload.get("state")
                            or terminal_payload.get("terminal_state")
                            or remote_state
                        )
                        break
                    if remote_state == "outcome_unknown":
                        break
                    retry_delay = 1.0
                    time.sleep(min(0.5, max(0.0, deadline - time.monotonic())))
                except Exception as exc:
                    remote_state = f"OUTCOME_UNKNOWN: {_redact_text(str(exc))[:300]}"
                    remaining = max(0.0, deadline - time.monotonic())
                    if remaining:
                        time.sleep(min(retry_delay, remaining))
                    retry_delay = min(10.0, retry_delay * 2.0)

        if remote_state in terminal_states and not terminal_payload:
            for result_attempt in range(3):
                try:
                    terminal_payload = worker_orchestrator.core.CLIENT.job_result(
                        job_id=job_id, raw_root=str(ROOT)
                    )
                    break
                except Exception:
                    if result_attempt == 2:
                        terminal_payload = {}
                    else:
                        time.sleep(float(result_attempt + 1))

        usage = terminal_payload.get("usage_so_far", terminal_payload.get("usage", {}))
        if isinstance(usage, dict) and usage:
            append_usage_record(ROOT, {
                "role": record.get("role") or receipt.get("role"),
                "model_id": record.get("model_id") or receipt.get("model_id"),
                "job_id": job_id,
                "session_id": record.get("session_id") or receipt.get("session_id"),
                "state": "remote_job_reconciled",
                "remote_job_state": remote_state,
                "telemetry_source": "autonomous_controller",
                "usage": usage,
            })

        try:
            if remote_state == "completed" and record.get("record_kind") == "cli_job_record":
                # The Controller may have crashed before the role-specific
                # sidecar consumed a completed CLI Job. Recreate the missing
                # artifact receipt from Python's ready marker, or verify a
                # Reviewer result_path directly against the CLI final-text hash.
                if record.get("artifact_path"):
                    from scripts.worker_artifacts import consume_worker_artifact, worker_artifact_paths

                    recovered_receipt = consume_worker_artifact(
                        record["artifact_path"],
                        role=str(record.get("role") or "worker"),
                        model_id=str(record.get("model_id") or ""),
                        input_signature=str(record.get("input_signature") or ""),
                        job_id=job_id,
                        remote_job_state="completed",
                        session_id=record.get("session_id"),
                    )
                    if not recovered_receipt:
                        raise RuntimeError(
                            f"Completed orphan CLI Job {job_id} has no valid staging/ready artifact pair."
                        )
                    receipt = recovered_receipt
                    receipt_path = worker_artifact_paths(record["artifact_path"])["receipt"]
                    record["output_path"] = receipt.get("output_path")
                    record["output_sha256"] = receipt.get("output_sha256")
                elif record.get("result_path"):
                    result_file = Path(record["result_path"])
                    expected_text_hash = record.get("final_text_sha256")
                    if not expected_text_hash or not result_file.is_file():
                        raise RuntimeError(
                            f"Completed orphan Reviewer Job {job_id} has no result file/final-text hash."
                        )
                    actual_text_hash = hashlib.sha256(result_file.read_bytes()).hexdigest()
                    if actual_text_hash != expected_text_hash:
                        raise RuntimeError(
                            f"Orphan Reviewer result hash mismatch for {job_id}: "
                            f"job={expected_text_hash}, file={actual_text_hash}"
                        )
                    receipt = {
                        "artifact_state": "RESULT_PATH_CONFIRMED",
                        "verification_source": "cli_final_text_sha256",
                        "output_path": str(result_file.resolve()),
                        "output_sha256": actual_text_hash,
                    }
                    record["output_path"] = str(result_file.resolve())
                    record["output_sha256"] = actual_text_hash

            if remote_state == "completed":
                expected_hash = (
                    (receipt or {}).get("output_sha256")
                    or record.get("output_sha256")
                    or record.get("final_text_sha256")
                )
                output_value = record.get("output_path") or (receipt or {}).get("output_path")
                output_file = Path(output_value) if output_value else None
                if not expected_hash or not output_file or not output_file.is_file():
                    raise RuntimeError(
                        f"Completed Worker Job {job_id} has no verifiable artifact file/hash."
                    )
                actual_hash = hashlib.sha256(output_file.read_bytes()).hexdigest()
                if actual_hash != expected_hash:
                    raise RuntimeError(
                        f"Worker artifact hash mismatch for job {job_id}: "
                        f"receipt={expected_hash}, file={actual_hash}"
                    )
            if receipt and receipt_path:
                receipt["remote_job_state"] = remote_state
                receipt["reconciled_at"] = _now()
                if remote_state == "completed":
                    receipt["artifact_state"] = "ARTIFACT_READY_CONFIRMED"
                elif remote_state in {"failed", "interrupted"}:
                    receipt["artifact_state"] = "ARTIFACT_READY_REMOTE_TERMINAL_FAILURE"
                _atomic_json(receipt_path, receipt)

            record_path_value = record.get("record_path")
            if record_path_value and remote_state in terminal_states:
                record_path = Path(record_path_value)
                if record.get("record_kind") == "translation_chunk_manifest":
                    payload = json.loads(record_path.read_text(encoding="utf-8"))
                    for chunk in payload.get("chunks", []):
                        if str(chunk.get("job_id") or "") != job_id:
                            continue
                        chunk["remote_job_state"] = remote_state
                        chunk["remote_job_reconciled_at"] = _now()
                        if remote_state in {"failed", "interrupted"}:
                            chunk["state"] = "failed"
                        elif remote_state == "completed":
                            output_path = Path(record.get("output_path", ""))
                            expected_hash = chunk.get("output_sha256")
                            valid_output = (
                                output_path.is_file() and expected_hash
                                and hashlib.sha256(output_path.read_bytes()).hexdigest() == expected_hash
                            )
                            if valid_output:
                                chunk["state"] = "complete"
                                chunk["artifact_state"] = "ARTIFACT_READY_CONFIRMED"
                        if usage:
                            chunk["usage"] = usage
                    _atomic_json(record_path, payload)
                else:
                    saved = json.loads(record_path.read_text(encoding="utf-8"))
                    saved = _merge_reconciled_job_record(
                        saved, job_id=job_id, remote_state=remote_state,
                        usage=usage if isinstance(usage, dict) else None,
                        receipt=receipt,
                        output_path=record.get("output_path"),
                    )
                    _atomic_json(record_path, saved)
        except Exception as exc:
            remote_state = f"RECONCILE_WRITE_FAILED: {_redact_text(str(exc))[:300]}"

        item = {
            "job_id": job_id,
            "role": record.get("role") or receipt.get("role"),
            "model_id": record.get("model_id") or receipt.get("model_id"),
            "session_id": record.get("session_id") or receipt.get("session_id"),
            "remote_job_state": remote_state,
            "artifact_state": (
                receipt.get("artifact_state") if receipt
                else record.get("artifact_state")
            ),
            "receipt_path": str(receipt_path) if receipt_path else None,
            "record_path": record.get("record_path"),
            "usage": usage,
        }
        results.append(item)
        _append_jsonl(run_dir / "worker_jobs.jsonl", {"timestamp": _now(), **item})
    return results


def _account_result_status(result: dict[str, Any]) -> str:
    """Distinguish a saved draft awaiting collection from an unknown create outcome."""
    if result.get("appmsgid") and result.get("collection_state") == "DRAFT_SELECTION_VERIFIED":
        return "COMPLETED"
    if (
        result.get("appmsgid")
        and result.get("delivery_state") == "DRAFT_CREATED_COLLECTION_PENDING"
    ):
        return "COLLECTION_PENDING"
    return "RECOVERY_REQUIRED"


def run_controller(resume_dir: Path | None = None, reconcile_seconds: int = 45) -> int:
    root = _controller_root()
    root.mkdir(parents=True, exist_ok=True)
    created_new_run = False
    if resume_dir:
        run_dir = resume_dir.resolve()
        manifest_path = run_dir / "controller_manifest.json"
        if not manifest_path.is_file():
            raise RuntimeError(f"Controller manifest not found: {manifest_path}")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    else:
        incomplete = _find_incomplete_runs(root)
        if len(incomplete) > 1:
            raise RuntimeError(
                "Multiple incomplete autonomous runs exist; inspect their manifests and provide --resume-run."
            )
        if incomplete:
            run_dir = incomplete[0]
            manifest = json.loads((run_dir / "controller_manifest.json").read_text(encoding="utf-8"))
            manifest["status"] = "RECOVERING"
            _atomic_json(run_dir / "controller_manifest.json", manifest)
        else:
            run_dir, manifest = _new_controller(root)
            created_new_run = True

    try:
        # A single root-scoped lease prevents two fresh controller processes from
        # creating concurrent dual-account runs.
        lock_path = _acquire_lock(root)
    except Exception:
        if created_new_run:
            manifest["status"] = "ABORTED_CONCURRENT_START"
            manifest["finished_at"] = _now()
            _atomic_json(run_dir / "controller_manifest.json", manifest)
        raise
    try:
        _event(run_dir, manifest, "CONTROLLER_STARTED", {
            "controller_run_id": manifest.get("controller_run_id"),
            "recovery": manifest.get("status") == "RECOVERING",
        })
        try:
            preflight = _preflight()
        except Exception as exc:
            manifest["status"] = "FAILED_PREFLIGHT"
            manifest["preflight_error"] = _redact_text(f"{type(exc).__name__}: {exc}")
            manifest["finished_at"] = _now()
            _atomic_json(run_dir / "controller_manifest.json", manifest)
            _event(run_dir, manifest, "PREFLIGHT_FAILED", {"error": manifest["preflight_error"]})
            raise
        _atomic_json(run_dir / "preflight.json", _safe_payload(preflight))
        manifest["preflight"] = _safe_payload(preflight)
        manifest["status"] = "RUNNING"
        _event(run_dir, manifest, "PREFLIGHT_PASSED", preflight)

        pipeline_dirs = []
        failures = []
        for account_key, label in ACCOUNTS:
            account_state = manifest["accounts"][account_key]
            if account_state.get("status") == "COMPLETED":
                pipeline_dirs.append(_pipeline_run_dir(account_key, account_state["pipeline_run_id"]))
                continue
            pipeline_id = account_state["pipeline_run_id"]
            pipeline_dir = _pipeline_run_dir(account_key, pipeline_id)
            pipeline_dirs.append(pipeline_dir)
            account_dir = run_dir / account_key
            (account_dir / "checkpoints").mkdir(parents=True, exist_ok=True)
            account_state["status"] = "RUNNING"
            account_state["started_at"] = account_state.get("started_at") or _now()
            _atomic_json(account_dir / "account_state.json", account_state)
            _atomic_json(run_dir / "controller_manifest.json", manifest)
            _event(run_dir, manifest, "ACCOUNT_STARTED", {
                "account": account_key, "pipeline_run_id": pipeline_id,
                "pipeline_run_dir": str(pipeline_dir),
            })

            if not (pipeline_dir / "run_manifest.json").is_file():
                pipeline_dir.parent.mkdir(parents=True, exist_ok=True)
                PipelineRunStore(
                    pipeline_dir, account_key, create=True,
                    metadata={
                        "controller_run_id": manifest["controller_run_id"],
                        # Preserve the original pipeline date across midnight/restart recovery.
                        "run_date": (
                            f"{pipeline_id[:4]}-{pipeline_id[4:6]}-{pipeline_id[6:8]}"
                        ),
                        "date_compact": pipeline_id[:8],
                        "use_workers": True,
                        "force_fresh_harvest": False,
                        "update_appmsgid": None,
                    },
                )

            stdout_path = account_dir / "stdout.log"
            stderr_path = account_dir / "stderr.log"
            stdout_path.parent.mkdir(parents=True, exist_ok=True)
            try:
                from scripts.run_daily_draft import run_daily_pipeline
                with stdout_path.open("a", encoding="utf-8", newline="\n") as out_file, \
                     stderr_path.open("a", encoding="utf-8", newline="\n") as err_file:
                    with contextlib.redirect_stdout(_Tee(sys.__stdout__, out_file)), \
                         contextlib.redirect_stderr(_Tee(sys.__stderr__, err_file)):
                        result = run_daily_pipeline(
                            account_name=account_key,
                            use_workers=True,
                            resume_run=pipeline_id,
                        )
                if not isinstance(result, dict):
                    raise RuntimeError("Daily pipeline returned no structured result.")
                _atomic_json(account_dir / "delivery_result.json", _safe_payload(result))
                _atomic_json(account_dir / "collection_result.json", _safe_payload({
                    "collection_state": result.get("collection_state"),
                    "collection_targets": result.get("collection_targets"),
                    "collection_error": result.get("collection_error"),
                }))
                account_state["result"] = _safe_payload({
                    "success": result.get("success"),
                    "appmsgid": result.get("appmsgid"),
                    "delivery_state": result.get("delivery_state"),
                    "collection_state": result.get("collection_state"),
                    "recovery_required": result.get("recovery_required", False),
                })
                result_status = _account_result_status(result)
                if result_status == "COMPLETED":
                    account_state["status"] = "COMPLETED"
                    _event(run_dir, manifest, "ACCOUNT_COMPLETED", {
                        "account": account_key, "result": account_state["result"],
                    })
                elif result_status == "COLLECTION_PENDING":
                    # Resume only this known saved draft; never create a replacement draft.
                    account_state["status"] = "COLLECTION_PENDING"
                    account_state["collection_error"] = _redact_text(
                        str(result.get("collection_error") or "Collection selection not verified.")
                    )
                    failures.append(account_key)
                    _event(run_dir, manifest, "ACCOUNT_COLLECTION_PENDING", {
                        "account": account_key,
                        "collection_state": result.get("collection_state"),
                        "appmsgid": result.get("appmsgid"),
                    })
                else:
                    # Unknown/rejected outcomes require reconciliation, not a collection retry.
                    account_state["status"] = "RECOVERY_REQUIRED"
                    account_state["error"] = _redact_text(
                        str(result.get("error") or (
                            "Draft creation outcome is not confirmed; inspect the delivery ledger "
                            "and draft box before any retry."
                        ))
                    )
                    failures.append(account_key)
                    _event(run_dir, manifest, "ACCOUNT_RECOVERY_REQUIRED", {
                        "account": account_key,
                        "delivery_state": result.get("delivery_state"),
                        "collection_state": result.get("collection_state"),
                        "appmsgid": result.get("appmsgid"),
                    })
                account_state["finished_at"] = _now()
            except Exception as exc:
                error = _redact_text(f"{type(exc).__name__}: {exc}")
                account_state["status"] = "RECOVERY_REQUIRED"
                account_state["error"] = error
                account_state["finished_at"] = _now()
                failures.append(account_key)
                _event(run_dir, manifest, "ACCOUNT_FAILED", {"account": account_key, "error": error})
            _atomic_json(account_dir / "account_state.json", account_state)
            _atomic_json(run_dir / "controller_manifest.json", manifest)

        jobs = _monitor_worker_jobs(pipeline_dirs, run_dir, reconcile_seconds)
        manifest["worker_jobs"] = jobs
        unresolved = [job for job in jobs if job.get("remote_job_state") not in {"completed", "failed", "interrupted"}]
        pending_accounts = [
            key for key, value in manifest["accounts"].items()
            if value.get("status") != "COMPLETED"
        ]
        manifest["status"] = (
            "NEEDS_RECOVERY" if failures or pending_accounts or unresolved
            else "COMPLETED"
        )
        manifest["finished_at"] = _now()
        manifest["final_report_path"] = str(run_dir / "final_report.json")
        report = {
            "controller_run_id": manifest["controller_run_id"],
            "status": manifest["status"],
            "accounts": {
                key: {
                    "status": value.get("status"),
                    "pipeline_run_id": value.get("pipeline_run_id"),
                    "result": value.get("result"),
                    "error": value.get("error"),
                }
                for key, value in manifest["accounts"].items()
            },
            "worker_jobs": jobs,
            "unresolved_worker_job_count": len(unresolved),
            "publication_performed": False,
            "finished_at": manifest["finished_at"],
        }
        _atomic_json(run_dir / "final_report.json", _safe_payload(report))
        _atomic_json(run_dir / "controller_manifest.json", manifest)
        _event(run_dir, manifest, "CONTROLLER_FINISHED", {
            "status": manifest["status"],
            "unresolved_worker_job_count": len(unresolved),
        })
        print(json.dumps(_safe_payload(report), ensure_ascii=False, indent=2))
        return 0 if manifest["status"] == "COMPLETED" else 2
    finally:
        lock_path.unlink(missing_ok=True)


def _run_preflight_only() -> int:
    """Verify local runtime, both accounts, collections and OpenCode CLI without dispatching Workers."""
    root = _controller_root()
    root.mkdir(parents=True, exist_ok=True)
    lock_path = _acquire_lock(root)
    try:
        report_path = root / "preflight_last.json"
        try:
            report = _preflight()
            payload = _safe_payload({
                "status": "PREFLIGHT_PASSED",
                "worker_dispatch_performed": False,
                "draft_creation_performed": False,
                **report,
            })
            exit_code = 0
        except Exception as exc:
            payload = {
                "status": "PREFLIGHT_FAILED",
                "checked_at": _now(),
                "worker_dispatch_performed": False,
                "draft_creation_performed": False,
                "error": _redact_text(f"{type(exc).__name__}: {exc}"),
            }
            exit_code = 2
        payload["report_path"] = str(report_path)
        _atomic_json(report_path, payload)
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return exit_code
    finally:
        lock_path.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run and recover the complete two-account WeChat draft workflow."
    )
    parser.add_argument("--resume-run", default=None, help="Exact autonomous controller run directory.")
    parser.add_argument("--reconcile-seconds", type=int, default=45,
                        help="Maximum bounded reconciliation window per pending Worker Job.")
    parser.add_argument(
        "--preflight-only", action="store_true",
        help="Verify Python, Edge, both account sessions, collections and OpenCode CLI without dispatching Workers.",
    )
    args = parser.parse_args()
    if args.reconcile_seconds < 0 or args.reconcile_seconds > 900:
        parser.error("--reconcile-seconds must be between 0 and 900.")
    if args.preflight_only and args.resume_run:
        parser.error("--preflight-only cannot be combined with --resume-run.")
    resume = Path(args.resume_run).expanduser() if args.resume_run else None
    os.chdir(ROOT)
    try:
        if args.preflight_only:
            return _run_preflight_only()
        return run_controller(resume, args.reconcile_seconds)
    except Exception as exc:
        print(f"[Autonomous Controller] {type(exc).__name__}: {_redact_text(str(exc))}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
