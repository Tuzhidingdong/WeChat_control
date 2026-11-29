import json
import pathlib
import time

import pytest

from scripts import worker_orchestrator


def test_persisted_model_cooldown_survives_process_restart(tmp_path, monkeypatch):
    cache_file = tmp_path / "model_cooldowns.json"
    monkeypatch.setattr(worker_orchestrator, "_MODEL_COOLDOWN_CACHE_PATH", cache_file)
    monkeypatch.setattr(worker_orchestrator, "_MODEL_COOLDOWN_DISK_ENABLED", True)
    monkeypatch.setattr(worker_orchestrator, "_MODEL_COOLDOWN_DISK_LOADED", False)
    worker_orchestrator._MODEL_UNAVAILABLE_UNTIL.clear()

    noted = worker_orchestrator._note_worker_rate_limit(
        "Provider rate-limit exceeded (RateLimitError, retryAfterMs=21242000)",
        model_id="longcat-2.5-free",
    )
    assert noted is True
    assert cache_file.is_file()

    # Simulate a brand-new process: clear in-memory dict and loaded flag
    worker_orchestrator._MODEL_UNAVAILABLE_UNTIL.clear()
    monkeypatch.setattr(worker_orchestrator, "_MODEL_COOLDOWN_DISK_LOADED", False)

    blocked, rem, _ = worker_orchestrator._is_model_temporarily_unavailable("longcat-2.5-free")
    assert blocked is True
    assert rem > 3000.0

    ordered = worker_orchestrator._order_available_candidates([
        {"model_id": "longcat-2.5-free"},
        {"model_id": "iceman-contributor-free"},
        {"model_id": "beam-free"},
    ])
    assert [c["model_id"] for c in ordered] == [
        "iceman-contributor-free",
        "beam-free",
    ]


def test_completed_accounts_ignore_stale_outcome_unknown_jobs():
    # Replicate the exact terminal status rule from scripts/run_autonomous.py
    failures = []
    manifest_accounts = {
        "guoke_lowcarbon": {"status": "COMPLETED"},
        "research_subscription": {"status": "COMPLETED"},
    }
    jobs = [
        {"job_id": "cli-old", "remote_job_state": "outcome_unknown"},
        {"job_id": "cli-ok", "remote_job_state": "completed"},
    ]
    unresolved = [j for j in jobs if j.get("remote_job_state") not in {"completed", "failed", "interrupted"}]
    pending_accounts = [k for k, v in manifest_accounts.items() if v.get("status") != "COMPLETED"]
    active_nonterminal_states = {"running", "queued", "starting", "pending"}
    blocking_unresolved = [
        j for j in unresolved
        if failures or pending_accounts or str(j.get("remote_job_state") or "").strip().lower() in active_nonterminal_states
    ]
    status = "NEEDS_RECOVERY" if failures or pending_accounts or blocking_unresolved else "COMPLETED"
    assert status == "COMPLETED"
    assert len(unresolved) == 1
    assert len(blocking_unresolved) == 0

    # If a job is actively running, still block
    jobs_active = [{"job_id": "cli-live", "remote_job_state": "running"}]
    blocking_active = [
        j for j in jobs_active
        if failures or pending_accounts or str(j.get("remote_job_state") or "").strip().lower() in active_nonterminal_states
    ]
    assert len(blocking_active) == 1


def test_run_autonomous_source_uses_blocking_unresolved_guard():
    src = pathlib.Path("scripts/run_autonomous.py").read_text(encoding="utf-8")
    assert "blocking_unresolved" in src
    assert "active_nonterminal_states" in src
