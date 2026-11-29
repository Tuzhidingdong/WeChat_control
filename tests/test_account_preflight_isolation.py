from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from scripts import run_autonomous


def _make_resume_dir(
    tmp_path: Path,
    guoke_appmsgid: str | None = "100000587",
    research_appmsgid: str | None = "100000582",
    guoke_collection: str = "NATIVE_ASSIGNMENT_PENDING",
    research_collection: str = "NATIVE_ASSIGNMENT_PENDING",
) -> Path:
    run_dir = tmp_path / "2026-11-16" / "20261116T114213-3bffe7d0"
    run_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "schema_version": 1,
        "controller_run_id": "20261116T114213-3bffe7d0",
        "created_at": "2026-11-16T11:42:13+08:00",
        "status": "NEEDS_RECOVERY",
        "accounts": {
            "guoke_lowcarbon": {
                "pipeline_run_id": "20261116T114213-47ae03ee",
                "status": "COMPLETED" if guoke_collection == "DRAFT_SELECTION_VERIFIED" else "COLLECTION_PENDING",
                "result": {
                    "appmsgid": guoke_appmsgid,
                    "collection_state": guoke_collection,
                },
            },
            "research_subscription": {
                "pipeline_run_id": "20261116T114213-17efc204",
                "status": "COMPLETED" if research_collection == "DRAFT_SELECTION_VERIFIED" else "COLLECTION_PENDING",
                "result": {
                    "appmsgid": research_appmsgid,
                    "collection_state": research_collection,
                },
            },
        },
    }
    (run_dir / "controller_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return run_dir


def _preflight_payload(guoke_ok: bool, research_ok: bool) -> dict:
    return {
        "accounts": {
            "guoke_lowcarbon": {
                "preflight_ok": guoke_ok,
                "preflight_status": "SESSION_READY_ACCOUNT_VERIFIED" if guoke_ok else "SESSION_EXPIRED",
                "preflight_error": None if guoke_ok else "RuntimeError: SESSION_EXPIRED",
            },
            "research_subscription": {
                "preflight_ok": research_ok,
                "preflight_status": "SESSION_READY_ACCOUNT_VERIFIED" if research_ok else "SESSION_EXPIRED",
                "preflight_error": None if research_ok else "RuntimeError: SESSION_EXPIRED",
            },
        },
        "wechat_sessions": {
            "guoke_lowcarbon": "SESSION_READY_ACCOUNT_VERIFIED" if guoke_ok else "SESSION_EXPIRED",
            "research_subscription": "SESSION_READY_ACCOUNT_VERIFIED" if research_ok else "SESSION_EXPIRED",
        },
        "model_order": {"translator": ["m1"], "writer": ["m1"], "reviewer": ["m1"]},
    }


def _run_with_mocks(
    tmp_path: Path,
    run_dir: Path,
    preflight_data: dict,
    collection_recovery_only: bool = True,
    target_accounts: list[str] | None = None,
    ledger_deliveries: dict | None = None,
):
    recovered_accounts: list[tuple[str, str]] = []

    def fake_recover(*, account_key: str, label: str, appmsgid: str, ledger_record):
        recovered_accounts.append((account_key, appmsgid))
        return {
            "success": True,
            "appmsgid": appmsgid,
            "articles_count": 4,
            "titles": ["t1", "t2", "t3", "t4"],
            "delivery_state": "DRAFT_CREATED",
            "collection_state": "DRAFT_SELECTION_VERIFIED",
            "draft_readback_verification": {"verified": True, "matched_title_count": 4},
        }

    def fake_resolve(account_key: str, account_state: dict):
        manifest_id = str((account_state.get("result") or {}).get("appmsgid") or "").strip() or None
        rec = (ledger_deliveries or {}).get(account_key)
        ledger_id = str(rec.get("appmsgid")).strip() if isinstance(rec, dict) and rec.get("appmsgid") else None
        if manifest_id and ledger_id and manifest_id != ledger_id:
            return None, rec, f"APPMSGID_CONFLICT: manifest has {manifest_id} but delivery_ledger has {ledger_id}"
        return (manifest_id or ledger_id), rec, None

    with patch.object(run_autonomous, "_controller_root", return_value=tmp_path), \
         patch.object(run_autonomous, "_pipeline_run_dir", side_effect=lambda k, pid: tmp_path / "pipelines" / k / pid), \
         patch.object(run_autonomous, "_preflight", return_value=preflight_data), \
         patch.object(run_autonomous, "_monitor_worker_jobs", return_value=[]), \
         patch.object(run_autonomous, "_summarize_worker_usage_and_recovery", return_value=({}, {})), \
         patch.object(run_autonomous, "_resolve_authoritative_appmsgid", side_effect=fake_resolve), \
         patch.object(run_autonomous, "_recover_existing_draft_collections", side_effect=fake_recover), \
         patch("scripts.run_daily_draft.run_daily_pipeline", side_effect=AssertionError("Upstream run_daily_pipeline must not be called in recovery-only mode")):
        exit_code = run_autonomous.run_controller(
            resume_dir=run_dir,
            reconcile_seconds=0,
            collection_recovery_only=collection_recovery_only,
            target_accounts=target_accounts,
        )
    manifest = json.loads((run_dir / "controller_manifest.json").read_text(encoding="utf-8"))
    return exit_code, manifest, recovered_accounts


def test_guoke_fails_research_succeeds_independently(tmp_path: Path):
    run_dir = _make_resume_dir(tmp_path)
    exit_code, manifest, recovered = _run_with_mocks(tmp_path, run_dir, _preflight_payload(False, True))
    assert recovered == [("research_subscription", "100000582")]
    assert manifest["accounts"]["guoke_lowcarbon"]["status"] == "PREFLIGHT_FAILED"
    assert manifest["accounts"]["guoke_lowcarbon"]["preflight_ok"] is False
    assert manifest["accounts"]["research_subscription"]["status"] == "COMPLETED"
    assert manifest["status"] == "NEEDS_RECOVERY"
    assert exit_code != 0


def test_research_fails_guoke_succeeds_independently(tmp_path: Path):
    run_dir = _make_resume_dir(tmp_path)
    exit_code, manifest, recovered = _run_with_mocks(tmp_path, run_dir, _preflight_payload(True, False))
    assert recovered == [("guoke_lowcarbon", "100000587")]
    assert manifest["accounts"]["research_subscription"]["status"] == "PREFLIGHT_FAILED"
    assert manifest["accounts"]["guoke_lowcarbon"]["status"] == "COMPLETED"
    assert manifest["status"] == "NEEDS_RECOVERY"
    assert exit_code != 0


def test_both_accounts_fail_never_reports_success(tmp_path: Path):
    run_dir = _make_resume_dir(tmp_path)
    exit_code, manifest, recovered = _run_with_mocks(tmp_path, run_dir, _preflight_payload(False, False))
    assert recovered == []
    assert manifest["accounts"]["guoke_lowcarbon"]["status"] == "PREFLIGHT_FAILED"
    assert manifest["accounts"]["research_subscription"]["status"] == "PREFLIGHT_FAILED"
    assert manifest["status"] == "NEEDS_RECOVERY"
    assert exit_code != 0


def test_ledger_appmsgid_reused_when_manifest_result_empty(tmp_path: Path):
    run_dir = _make_resume_dir(tmp_path, guoke_appmsgid=None, research_appmsgid=None)
    ledger = {
        "guoke_lowcarbon": {"appmsgid": "100000587"},
        "research_subscription": {"appmsgid": "100000582"},
    }
    exit_code, manifest, recovered = _run_with_mocks(tmp_path, run_dir, _preflight_payload(True, True), ledger_deliveries=ledger)
    assert recovered == [("guoke_lowcarbon", "100000587"), ("research_subscription", "100000582")]
    assert exit_code == 0


def test_manifest_and_ledger_conflict_blocks(tmp_path: Path):
    run_dir = _make_resume_dir(tmp_path, guoke_appmsgid="100000587", research_appmsgid="100000582")
    ledger = {
        "guoke_lowcarbon": {"appmsgid": "999999999"},
        "research_subscription": {"appmsgid": "100000582"},
    }
    exit_code, manifest, recovered = _run_with_mocks(tmp_path, run_dir, _preflight_payload(True, True), ledger_deliveries=ledger)
    assert recovered == [("research_subscription", "100000582")]
    assert manifest["accounts"]["guoke_lowcarbon"]["status"] == "RECOVERY_REQUIRED"
    assert manifest["accounts"]["guoke_lowcarbon"]["skip_reason"] == "APPMSGID_CONFLICT"


def test_target_accounts_filters_to_research_only(tmp_path: Path):
    run_dir = _make_resume_dir(tmp_path)
    exit_code, manifest, recovered = _run_with_mocks(
        tmp_path, run_dir, _preflight_payload(False, True), target_accounts=["research_subscription"]
    )
    assert recovered == [("research_subscription", "100000582")]
    assert manifest["accounts"]["research_subscription"]["status"] == "COMPLETED"
    assert manifest["accounts"]["guoke_lowcarbon"]["status"] == "COLLECTION_PENDING"


def test_already_verified_collection_is_skipped(tmp_path: Path):
    run_dir = _make_resume_dir(tmp_path, guoke_collection="DRAFT_SELECTION_VERIFIED", research_collection="NATIVE_ASSIGNMENT_PENDING")
    exit_code, manifest, recovered = _run_with_mocks(tmp_path, run_dir, _preflight_payload(True, True))
    assert recovered == [("research_subscription", "100000582")]
    assert manifest["accounts"]["research_subscription"]["status"] == "COMPLETED"
    assert manifest["status"] == "COMPLETED"
    assert exit_code == 0


def test_global_config_error_still_blocks_globally(tmp_path: Path):
    run_dir = _make_resume_dir(tmp_path)
    with patch.object(run_autonomous, "_controller_root", return_value=tmp_path), \
         patch.object(run_autonomous, "_preflight", side_effect=RuntimeError("Required local configuration is missing")):
        with pytest.raises(RuntimeError, match="Required local configuration is missing"):
            run_autonomous.run_controller(resume_dir=run_dir, reconcile_seconds=0)
    manifest = json.loads((run_dir / "controller_manifest.json").read_text(encoding="utf-8"))
    assert manifest["status"] == "FAILED_PREFLIGHT"
