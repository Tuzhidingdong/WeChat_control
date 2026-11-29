"""Minimal offline tests for 2026-11-18 fixes (missing .supervisor.json recovery & canonical DOI protection)."""
from __future__ import annotations

import json
import os
from pathlib import Path

from scripts import opencode_cli_runner as runner
from scripts import scientific_protection as sp


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def test_missing_supervisor_recovers_from_complete_events(tmp_path: Path) -> None:
    """A3-T1: .supervisor.json missing, dead PID, valid events.jsonl -> completed without forging exit_code=0."""
    job_id = "cli-00000000000000000000000000000018"
    job_dir = tmp_path / "data" / "runtime" / "opencode" / "cli_jobs" / job_id
    _write_json(
        job_dir / "job.json",
        {
            "job_id": job_id,
            "attempt_id": "att-18",
            "state": "running",
            "pid": 999999,
            "supervisor_pid": 999999,
            "process_start_token": "windows:dead",
            "session_id": "ses_test_18",
            "events_path": str(job_dir / "events.jsonl"),
            "stderr_path": str(job_dir / "stderr.log"),
        },
    )
    events = [
        {"type": "step_start", "sessionID": "ses_test_18"},
        {"type": "text", "part": {"text": "Recovered translation output."}},
        {"type": "step_finish", "part": {"reason": "stop", "tokens": {"input": 10, "output": 5}}},
    ]
    (job_dir / "events.jsonl").write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")
    (job_dir / "stderr.log").write_text("", encoding="utf-8")

    client = runner.OpenCodeCLIClient()
    res = client.wait_result(job_id=job_id, raw_root=str(tmp_path), timeout_sec=3, poll_interval=0.1)
    assert res["state"] == "completed"
    assert res.get("exit_code") is None


def test_canonical_doi_avoids_footnote_capture() -> None:
    """B2: canonical_doi prevents trailing .1 footnote from being captured into DOI placeholder."""
    src = "Available at 10.1038/s41586-026-11282-0.1 for details."
    protected, manifest = sp.protect_high_risk_identifiers(
        src,
        canonical_doi="10.1038/s41586-026-11282-0",
    )
    assert "⟦P01⟧.1" in protected
    assert manifest.items[0].original_text == "10.1038/s41586-026-11282-0"


def test_legitimate_dot_one_doi_preserved_without_canonical() -> None:
    """B2: Without matching canonical_doi, a legitimate .1 DOI is preserved in full."""
    src = "See 10.1000/xyz.1 for details."
    protected, manifest = sp.protect_high_risk_identifiers(src)
    assert "⟦P01⟧" in protected
    assert manifest.items[0].original_text == "10.1000/xyz.1"


def test_e2e_metadata_protect_restore_validator() -> None:
    """End-to-end: canonical_doi -> protect -> restore -> translation_validator."""
    from scripts import translation_validator as tv

    src = "Data are available at 10.1038/s41586-026-11282-0.1 for details."
    protected, manifest = sp.protect_high_risk_identifiers(
        src, canonical_doi="10.1038/s41586-026-11282-0"
    )
    assert "⟦P01⟧.1" in protected
    zh_with_placeholder = "详情请参阅 ⟦P01⟧.1。"
    restored, check_res = sp.restore_and_verify_placeholders(zh_with_placeholder, manifest)
    assert check_res.ok is True
    assert "10.1038/s41586-026-11282-0.1" in restored
    res = tv.validate_translation_chunk_v2(src, restored)
    assert res.is_valid is True


def test_deterministic_remap_unique_full_identifier() -> None:
    """P1: Exact unique original identifier written back by model is remapped to placeholder and validated."""
    from scripts import translation_validator as tv

    src = "Available at 10.1038/s41586-026-11282-0.1 for details."
    _, manifest = sp.protect_high_risk_identifiers(
        src, canonical_doi="10.1038/s41586-026-11282-0"
    )
    zh_model_wrote_raw = "详情请参阅 10.1038/s41586-026-11282-0.1。"
    restored, check_res = sp.restore_and_verify_placeholders(zh_model_wrote_raw, manifest)
    assert check_res.ok is True
    assert tv.validate_translation_chunk_v2(src, restored).is_valid is True


def test_deterministic_remap_rejects_truncated_and_duplicate() -> None:
    """P1: Truncated or duplicate identifiers are NOT auto-claimed."""
    src = "Available at 10.1038/s41586-026-11282-0 for details."
    _, manifest = sp.protect_high_risk_identifiers(
        src, canonical_doi="10.1038/s41586-026-11282-0"
    )
    _, res_trunc = sp.restore_and_verify_placeholders("详情请参阅 10.1038/s41586。", manifest)
    assert res_trunc.ok is False
    assert "⟦P01⟧" in res_trunc.missing

    _, res_dup = sp.restore_and_verify_placeholders(
        "10.1038/s41586-026-11282-0 和 10.1038/s41586-026-11282-0。", manifest
    )
    assert res_dup.ok is False
    assert "⟦P01⟧" in res_dup.missing


def test_translator_role_isolated_from_repo_exploration() -> None:
    """Translator uses tool-free wechat-translator; writer/reviewer keep wechat-worker."""
    assert runner._agent_id_for_role("translator") == "wechat-translator"
    assert runner._agent_id_for_role("writer") == "wechat-worker"
    assert runner._agent_id_for_role("reviewer") == "wechat-worker"

    root = Path(__file__).resolve().parents[1]
    translator_md = (root / ".opencode" / "agents" / "wechat-translator.md").read_text(encoding="utf-8")
    worker_md = (root / ".opencode" / "agents" / "wechat-worker.md").read_text(encoding="utf-8")
    assert 'effect: deny' in translator_md
    assert 'effect: allow' not in translator_md
    assert 'action: "read"' in worker_md and 'action: "glob"' in worker_md


def test_reconcile_dead_no_output_attempt_and_isolate_others(tmp_path: Path) -> None:
    """Dead PID + completed read/glob only + 0 text -> FAILED_NO_OUTPUT; other cases stay outcome_unknown."""
    from scripts import worker_lifecycle as wl

    job_dir = tmp_path / "cli-dead-no-output"
    job_dir.mkdir(parents=True, exist_ok=True)
    job_payload = {"job_id": "cli-dead-no-output", "pid": 999999, "state": "running"}
    (job_dir / "job.json").write_text(json.dumps(job_payload), encoding="utf-8")
    evs = [
        {"type": "step_start"},
        {"type": "tool_use", "part": {"tool": "glob", "state": {"status": "completed"}}},
        {"type": "tool_use", "part": {"tool": "read", "state": {"status": "completed"}}},
    ]
    (job_dir / "events.jsonl").write_text("\n".join(json.dumps(e) for e in evs) + "\n", encoding="utf-8")

    res = wl.reconcile_dead_no_output_attempt(job_dir=job_dir, pid_running_fn=lambda _p: False)
    assert res["reconciled"] is True
    assert res["state"] == "FAILED_NO_OUTPUT"
    assert json.loads((job_dir / "job.json").read_text(encoding="utf-8"))["state"] == "running"

    # Non-readonly tool or live PID must remain outcome_unknown
    res_live = wl.reconcile_dead_no_output_attempt(job_dir=job_dir, pid_running_fn=lambda _p: True)
    assert res_live["reconciled"] is False
    assert res_live["state"] == "outcome_unknown"


def test_reconcile_chunk_intent_transitions_dead_no_output_to_retry(tmp_path: Path) -> None:
    """reconcile_chunk_intent hands off FAILED_NO_OUTPUT to ACTION_RETRY_NEW_ATTEMPT idempotently."""
    from scripts import worker_lifecycle as wl

    job_id = "cli-00000000000000000000000000000099"
    job_dir = tmp_path / "data" / "runtime" / "opencode" / "cli_jobs" / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "job.json").write_text(
        json.dumps({"job_id": job_id, "pid": 999999, "state": "running"}), encoding="utf-8"
    )
    evs = [
        {"type": "step_start"},
        {"type": "tool_use", "part": {"tool": "glob", "state": {"status": "completed"}}},
    ]
    (job_dir / "events.jsonl").write_text("\n".join(json.dumps(e) for e in evs) + "\n", encoding="utf-8")

    dec = wl.reconcile_chunk_intent(
        record={"job_id": job_id, "state": "outcome_unknown"},
        project_root=tmp_path,
        worker_slot="translator_body_1",
    )
    assert dec.action == wl.ACTION_RETRY_NEW_ATTEMPT
    assert dec.reconciled_state == "FAILED_NO_OUTPUT"
    assert dec.submission_stage == wl.STAGE_FAILED
    assert json.loads((job_dir / "job.json").read_text(encoding="utf-8"))["state"] == "running"


def test_is_validation_valid_never_treats_none_as_true() -> None:
    """None validation/recheck/best_validation must return False and never raise AttributeError."""
    from types import SimpleNamespace
    from scripts import worker_orchestrator as wo

    assert wo._is_validation_valid(None) is False
    assert wo._is_validation_valid(SimpleNamespace(is_valid=False)) is False
    assert wo._is_validation_valid(SimpleNamespace(is_valid=True)) is True


def test_diagnostic_serialization_handles_none_validation(tmp_path: Path) -> None:
    """validation=None must serialize safely with is_valid=False, never raise AttributeError."""
    from scripts import worker_orchestrator as wo

    report_path = wo._save_failed_translation_diagnostic(
        diagnostics_root=tmp_path,
        chunk_id="body_0002_test",
        attempt_seq=1,
        attempt_kind="initial",
        model_id="iceman-contributor-free",
        job_id="cli-test",
        session_id="ses-test",
        remote_state="failed",
        remote_error="timeout",
        candidate_text="",
        validation=None,
        usage={},
        next_action="retry_next_model",
    )
    data = json.loads(report_path.read_text(encoding="utf-8"))
    assert data["validation"]["is_valid"] is False
    assert data["validation"]["reason_code"] == "VALIDATION_MISSING"


def test_validation_reason_code_and_summary_handle_none() -> None:
    """None validation returns VALIDATION_MISSING reason_code and safe summary."""
    from types import SimpleNamespace
    from scripts import worker_orchestrator as wo

    assert wo._validation_reason_code(None) == "VALIDATION_MISSING"
    assert "missing" in wo._validation_summary(None).lower()
    assert wo._validation_reason_code(SimpleNamespace(reason_code="DOI_MISMATCH")) == "DOI_MISMATCH"
    assert wo._validation_summary(SimpleNamespace(summary="bad doi")) == "bad doi"


def test_validation_none_triggers_free_model_rotation_without_attribute_error(tmp_path: Path) -> None:
    """Test 1: validation=None on first free model does not crash or mark success, allowing next free model."""
    from types import SimpleNamespace
    from scripts import worker_orchestrator as wo

    free_models = ["iceman-contributor-free", "beam-free"]
    outcomes = {
        "iceman-contributor-free": None,
        "beam-free": SimpleNamespace(is_valid=True, reason_code="PASS", summary="ok"),
    }
    attempted: list[str] = []
    success_record = None

    for idx, model_id in enumerate(free_models, start=1):
        attempted.append(model_id)
        val = outcomes[model_id]
        if not wo._is_validation_valid(val):
            diag = wo._save_failed_translation_diagnostic(
                diagnostics_root=tmp_path,
                chunk_id="body_0002_3a4037d645",
                attempt_seq=idx,
                attempt_kind="initial",
                model_id=model_id,
                job_id=f"cli-{idx}",
                session_id=f"ses-{idx}",
                remote_state="failed",
                remote_error="no_output",
                candidate_text="",
                validation=val,
                usage={},
                next_action="retry_next_model",
            )
            assert json.loads(diag.read_text(encoding="utf-8"))["validation"]["reason_code"] == "VALIDATION_MISSING"
            continue
        success_record = {"model_id": model_id, "state": "completed"}
        break

    assert attempted == ["iceman-contributor-free", "beam-free"]
    assert success_record == {"model_id": "beam-free", "state": "completed"}


def test_validation_none_exhausted_isolates_chunk_without_success_record(tmp_path: Path) -> None:
    """Test 2: When all free models return validation=None, chunk is isolated with no success_record."""
    from scripts import worker_orchestrator as wo

    free_models = ["iceman-contributor-free", "beam-free", "longcat-2.5-free"]
    chunk_states = {"body_0001": "completed", "body_0002": "running"}
    success_record = None

    for idx, model_id in enumerate(free_models, start=1):
        val = None
        if not wo._is_validation_valid(val):
            wo._save_failed_translation_diagnostic(
                diagnostics_root=tmp_path,
                chunk_id="body_0002",
                attempt_seq=idx,
                attempt_kind="initial",
                model_id=model_id,
                job_id=f"cli-{idx}",
                session_id=f"ses-{idx}",
                remote_state="failed",
                remote_error="no_output",
                candidate_text="",
                validation=val,
                usage={},
                next_action="retry_next_model" if idx < len(free_models) else "isolate_chunk",
            )
            assert wo._validation_reason_code(val) == "VALIDATION_MISSING"
            continue
        success_record = {"model_id": model_id}

    if success_record is None:
        chunk_states["body_0002"] = "isolated_failed"

    assert success_record is None
    assert chunk_states["body_0002"] == "isolated_failed"
    assert chunk_states["body_0001"] == "completed"


def test_initial_attempt_validation_none_summary_and_rotation(tmp_path, monkeypatch):
    """Real _translate_text_asset path: initial attempt with validation=None rotates free models without AttributeError."""
    import json
    import pytest
    import scripts.worker_orchestrator as wo

    called_models = []

    def fake_execute_attempt(**kwargs):
        called_models.append(kwargs["candidate"]["model_id"])
        return {
            "valid": False,
            "validation": None,
            "candidate_text": "",
            "remote_state": "failed",
            "remote_error": "no_output",
            "usage": {},
            "job_id": f"cli-test-{len(called_models)}",
            "session_id": f"ses-test-{len(called_models)}",
        }

    monkeypatch.setattr(wo, "_execute_translation_attempt", fake_execute_attempt)
    monkeypatch.setattr(wo, "_throttle_worker_dispatch", lambda *a, **kw: None)
    monkeypatch.setattr(wo, "_record_model_attempt", lambda *a, **kw: None)

    candidates = [
        {"model_id": "iceman-contributor-free", "name": "Iceman", "is_free": True},
        {"model_id": "hy4-flash-free", "name": "Hy4", "is_free": True},
    ]
    output_dir = tmp_path / "out"
    output_dir.mkdir()

    with pytest.raises(RuntimeError):
        wo._translate_text_asset(
            project_root=str(tmp_path),
            asset_name="body",
            source_text="Sample English paragraph 1.",
            output_dir=output_dir,
            model_candidates=candidates,
            catalog_source="test",
            allow_over_limit=False,
            timeout_seconds=30,
        )

    assert called_models[:2] == ["iceman-contributor-free", "hy4-flash-free"]
    manifest = json.loads((output_dir / "chunks_manifest.json").read_text(encoding="utf-8"))
    chunk_rec = manifest["chunks"][0]
    assert chunk_rec["state"] == "failed"
    diag_files = sorted((tmp_path / "diagnostics").rglob("*.validation.json"))
    assert len(diag_files) >= 2
    diag_payload = json.loads(diag_files[0].read_text(encoding="utf-8"))
    assert diag_payload["validation"]["reason_code"] == "VALIDATION_MISSING"
    assert diag_payload["validation"]["summary"]


def test_repair_attempt_r_val_none_no_false_repair_hint(tmp_path, monkeypatch):
    """Real _translate_text_asset repair branch: r_val=None with non-empty r_text does not crash."""
    import json
    import pytest
    import scripts.worker_orchestrator as wo
    from scripts.translation_validator import TranslationValidationResult

    call_kinds = []

    def fake_execute_attempt(**kwargs):
        kind = "repair" if "TARGETED TRANSLATION REPAIR" in kwargs.get("prompt", "") else "initial"
        call_kinds.append(kind)
        if kind == "initial":
            return {
                "valid": False,
                "validation": TranslationValidationResult(
                    is_valid=False,
                    reason_code="NUMERIC_MISMATCH",
                    summary="Missing 10 MPa",
                ),
                "candidate_text": "初始译文草稿",
                "remote_state": "completed",
                "remote_error": None,
                "usage": {},
                "job_id": f"cli-init-{len(call_kinds)}",
                "session_id": f"ses-init-{len(call_kinds)}",
            }
        return {
            "valid": False,
            "validation": None,
            "candidate_text": "部分修复译文",
            "remote_state": "failed",
            "remote_error": "validator_error",
            "usage": {},
            "job_id": f"cli-rep-{len(call_kinds)}",
            "session_id": f"ses-rep-{len(call_kinds)}",
        }

    monkeypatch.setattr(wo, "_execute_translation_attempt", fake_execute_attempt)
    monkeypatch.setattr(wo, "_throttle_worker_dispatch", lambda *a, **kw: None)
    monkeypatch.setattr(wo, "_record_model_attempt", lambda *a, **kw: None)

    candidates = [{"model_id": "iceman-contributor-free", "name": "Iceman", "is_free": True}]
    output_dir = tmp_path / "out"
    output_dir.mkdir()

    with pytest.raises(RuntimeError):
        wo._translate_text_asset(
            project_root=str(tmp_path),
            asset_name="body",
            source_text="Sample English paragraph with 10 MPa.",
            output_dir=output_dir,
            model_candidates=candidates,
            catalog_source="test",
            allow_over_limit=False,
            timeout_seconds=30,
        )

    assert "repair" in call_kinds
    manifest = json.loads((output_dir / "chunks_manifest.json").read_text(encoding="utf-8"))
    chunk_rec = manifest["chunks"][0]
    assert chunk_rec["state"] == "failed"
    diag_files = sorted((tmp_path / "diagnostics").rglob("*_repair_*.validation.json"))
    assert len(diag_files) >= 1
    rep_payload = json.loads(diag_files[0].read_text(encoding="utf-8"))
    assert rep_payload["validation"]["reason_code"] == "VALIDATION_MISSING"
    assert rep_payload["validation"]["summary"]


def test_normal_validation_result_unchanged(tmp_path, monkeypatch):
    """Real _translate_text_asset path: normal TranslationValidationResult succeeds unchanged."""
    import scripts.worker_orchestrator as wo
    from scripts.translation_validator import TranslationValidationResult

    def fake_execute_attempt(**kwargs):
        kwargs["output_path"].write_text("正常的中文译文内容。", encoding="utf-8")
        return {
            "valid": True,
            "validation": TranslationValidationResult(
                is_valid=True,
                reason_code="OK",
                summary="All checks passed",
            ),
            "candidate_text": "正常的中文译文内容。",
            "record": {
                "chunk_id": kwargs["chunk_id"],
                "state": "completed",
                "output_file": str(kwargs["output_path"]),
                "model_id": kwargs["candidate"]["model_id"],
            },
            "remote_state": "completed",
            "remote_error": None,
            "usage": {"input_tokens": 10, "output_tokens": 20},
            "job_id": "cli-ok-1",
            "session_id": "ses-ok-1",
        }

    monkeypatch.setattr(wo, "_execute_translation_attempt", fake_execute_attempt)
    monkeypatch.setattr(wo, "_throttle_worker_dispatch", lambda *a, **kw: None)
    monkeypatch.setattr(wo, "_record_model_attempt", lambda *a, **kw: None)

    candidates = [{"model_id": "iceman-contributor-free", "name": "Iceman", "is_free": True}]
    output_dir = tmp_path / "out"
    output_dir.mkdir()

    translated, records = wo._translate_text_asset(
        project_root=str(tmp_path),
        asset_name="body",
        source_text="Sample English paragraph.",
        output_dir=output_dir,
        model_candidates=candidates,
        catalog_source="test",
        allow_over_limit=False,
        timeout_seconds=30,
    )

    assert "正常的中文译文内容。" in translated
    assert len(records) == 1
    assert records[0]["state"] == "completed"


def test_translator_agent_policy_strict_and_mismatch(tmp_path):
    """Test 1: Translator agent allows only deny-all, rejects extra allow or ID/path mismatch."""
    from pathlib import Path
    import pytest
    from scripts import opencode_cli_runner as runner

    real_translator = Path("e:/Agent/WeChat/.opencode/agents/wechat-translator.md")
    sha = runner._validate_worker_agent(real_translator, agent_id="wechat-translator")
    assert isinstance(sha, str) and len(sha) == 64

    bad_translator = tmp_path / "wechat-translator.md"
    bad_translator.write_text(
        "---\n"
        "description: Bad translator\n"
        "mode: primary\n"
        "permissions:\n"
        '  - action: "*"\n'
        '    resource: "*"\n'
        "    effect: deny\n"
        '  - action: "read"\n'
        '    resource: "*"\n'
        "    effect: allow\n"
        "---\nbody\n",
        encoding="utf-8",
    )
    with pytest.raises(runner.OpenCodeCLIError, match="tool-free deny-all policy"):
        runner._validate_worker_agent(bad_translator, agent_id="wechat-translator")

    with pytest.raises(runner.OpenCodeCLIError, match="Agent ID and path mismatch"):
        runner._validate_worker_agent(real_translator, agent_id="wechat-worker")


def test_worker_agent_policy_not_relaxed(tmp_path):
    """Test 2: Worker agent preserves read/glob-only + sensitive-path deny, rejects relaxation."""
    from pathlib import Path
    import pytest
    from scripts import opencode_cli_runner as runner

    real_worker = Path("e:/Agent/WeChat/.opencode/agents/wechat-worker.md")
    sha = runner._validate_worker_agent(real_worker, agent_id="wechat-worker")
    assert isinstance(sha, str) and len(sha) == 64

    bad_worker = tmp_path / "wechat-worker.md"
    bad_worker.write_text(
        "---\n"
        "description: Relaxed worker\n"
        "mode: primary\n"
        "permissions:\n"
        '  - action: "read"\n'
        '    resource: "*"\n'
        "    effect: allow\n"
        "---\nbody\n",
        encoding="utf-8",
    )
    with pytest.raises(runner.OpenCodeCLIError, match="read/glob-only policy"):
        runner._validate_worker_agent(bad_worker, agent_id="wechat-worker")


def test_agent_policy_mismatch_breaks_rotation_immediately(tmp_path, monkeypatch):
    """Test 3: AGENT_POLICY_MISMATCH from Dispatcher stops model rotation after 1st attempt."""
    import json
    import pytest
    import scripts.worker_orchestrator as wo
    from scripts.opencode_cli_runner import OpenCodeCLIError

    called_models = []

    def fake_start_worker(**kwargs):
        called_models.append(kwargs["model_id"])
        raise OpenCodeCLIError(
            "Restricted Worker Agent permissions differ from the approved read/glob-only policy; Worker dispatch is blocked."
        )

    monkeypatch.setattr(wo.core.CLIENT, "start_worker", fake_start_worker)
    monkeypatch.setattr(wo, "_throttle_worker_dispatch", lambda *a, **kw: None)
    monkeypatch.setattr(wo, "_record_model_attempt", lambda *a, **kw: None)

    candidates = [
        {"model_id": "iceman-contributor-free", "name": "Iceman", "is_free": True},
        {"model_id": "beam-free", "name": "Beam", "is_free": True},
        {"model_id": "longcat-free", "name": "Longcat", "is_free": True},
        {"model_id": "hy4-flash-free", "name": "Hy4", "is_free": True},
    ]
    output_dir = tmp_path / "out"
    output_dir.mkdir()

    with pytest.raises(RuntimeError):
        wo._translate_text_asset(
            project_root=str(tmp_path),
            asset_name="body",
            source_text="Sample English paragraph.",
            output_dir=output_dir,
            model_candidates=candidates,
            catalog_source="test",
            allow_over_limit=False,
            timeout_seconds=30,
        )

    assert called_models == ["iceman-contributor-free"]
    manifest = json.loads((output_dir / "chunks_manifest.json").read_text(encoding="utf-8"))
    assert manifest["chunks"][0]["state"] == "failed"
    diag_files = sorted((tmp_path / "diagnostics").rglob("*.validation.json"))
    assert len(diag_files) == 1
    diag_payload = json.loads(diag_files[0].read_text(encoding="utf-8"))
    assert diag_payload["error_category"] == "AGENT_POLICY_MISMATCH"


def test_model_specific_pre_submission_error_still_rotates(tmp_path, monkeypatch):
    """Test 4: Model-specific pre-submission error still rotates to the next authorized free model."""
    import scripts.worker_orchestrator as wo
    from scripts.translation_validator import TranslationValidationResult

    called_models = []

    def fake_execute_attempt(**kwargs):
        model_id = kwargs["candidate"]["model_id"]
        called_models.append(model_id)
        if model_id == "iceman-contributor-free":
            return {
                "valid": False,
                "model_id": model_id,
                "job_id": None,
                "session_id": None,
                "remote_state": "failed",
                "remote_error": "model_quota_exceeded_for_iceman",
                "error_info": {
                    "category": "PRE_SUBMISSION_REJECTED",
                    "retryable": False,
                    "escalate": True,
                    "reason": "model_quota_exceeded_for_iceman",
                },
                "candidate_text": "",
                "validation": None,
                "usage": {},
            }
        kwargs["output_path"].write_text("正常的中文译文内容。", encoding="utf-8")
        return {
            "valid": True,
            "validation": TranslationValidationResult(
                is_valid=True,
                reason_code="OK",
                summary="All checks passed",
            ),
            "candidate_text": "正常的中文译文内容。",
            "record": {
                "chunk_id": kwargs["chunk_id"],
                "state": "completed",
                "output_file": str(kwargs["output_path"]),
                "model_id": model_id,
            },
            "remote_state": "completed",
            "remote_error": None,
            "usage": {"input_tokens": 10, "output_tokens": 20},
            "job_id": "cli-ok-2",
            "session_id": "ses-ok-2",
        }

    monkeypatch.setattr(wo, "_execute_translation_attempt", fake_execute_attempt)
    monkeypatch.setattr(wo, "_throttle_worker_dispatch", lambda *a, **kw: None)
    monkeypatch.setattr(wo, "_record_model_attempt", lambda *a, **kw: None)

    candidates = [
        {"model_id": "iceman-contributor-free", "name": "Iceman", "is_free": True},
        {"model_id": "hy4-flash-free", "name": "Hy4", "is_free": True},
    ]
    output_dir = tmp_path / "out"
    output_dir.mkdir()

    translated, records = wo._translate_text_asset(
        project_root=str(tmp_path),
        asset_name="body",
        source_text="Sample English paragraph.",
        output_dir=output_dir,
        model_candidates=candidates,
        catalog_source="test",
        allow_over_limit=False,
        timeout_seconds=30,
    )

    assert called_models == ["iceman-contributor-free", "hy4-flash-free"]
    assert "正常的中文译文内容。" in translated
    assert records[0]["state"] == "completed"


def test_translator_role_uses_wechat_translator_agent_id():
    """Test 5: Translator role maps to --agent wechat-translator; writer/reviewer keep wechat-worker."""
    from scripts import opencode_cli_runner as runner

    assert runner._agent_id_for_role("translator") == "wechat-translator"
    assert runner._agent_id_for_role("writer") == "wechat-worker"
    assert runner._agent_id_for_role("reviewer") == "wechat-worker"


def test_cli_launch_args_and_validate_agent_per_role(tmp_path, monkeypatch):
    """1. Real OpenCodeCLIClient.start_worker passes --agent wechat-translator for translator and wechat-worker for writer/reviewer."""
    import shutil
    from pathlib import Path
    from scripts import opencode_cli_runner as runner

    agents_dir = tmp_path / ".opencode" / "agents"
    agents_dir.mkdir(parents=True)
    shutil.copy2("e:/Agent/WeChat/.opencode/agents/wechat-translator.md", agents_dir / "wechat-translator.md")
    shutil.copy2("e:/Agent/WeChat/.opencode/agents/wechat-worker.md", agents_dir / "wechat-worker.md")

    recorded_cmds = []

    class FakeProc:
        pid = 99999
        def poll(self):
            return None

    def fake_popen(cmd, **kwargs):
        recorded_cmds.append(list(cmd))
        return FakeProc()

    monkeypatch.setattr(runner.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(runner, "_verify_effective_worker_permissions", lambda *a, **kw: None)

    client = runner.OpenCodeCLIClient()
    for role, expected_agent in [("translator", "wechat-translator"), ("writer", "wechat-worker"), ("reviewer", "wechat-worker")]:
        client.start_worker(
            raw_root=str(tmp_path),
            role=role,
            task="test task",
            model_id="iceman-contributor-free",
            worker_slot=f"slot_{role}",
            session_strategy="new",
            allow_over_limit=False,
        )
        joined_cmd = " ".join(recorded_cmds[-1])
        assert f"--agent {expected_agent}" in joined_cmd


def test_dispatcher_to_orchestrator_policy_chain(tmp_path, monkeypatch):
    """2. Real _translate_text_asset -> real CLIENT.start_worker -> real _validate_worker_agent blocks invalid translator before Popen."""
    import pytest
    import scripts.worker_orchestrator as wo
    from scripts import opencode_cli_runner as runner

    agents_dir = tmp_path / ".opencode" / "agents"
    agents_dir.mkdir(parents=True)
    (agents_dir / "wechat-translator.md").write_text(
        "---\n"
        "description: Invalid translator with read\n"
        "mode: primary\n"
        "permissions:\n"
        '  - action: "*"\n'
        '    resource: "*"\n'
        "    effect: deny\n"
        '  - action: "read"\n'
        '    resource: "*"\n'
        "    effect: allow\n"
        "---\nbody\n",
        encoding="utf-8",
    )

    popen_calls = []
    monkeypatch.setattr(runner.subprocess, "Popen", lambda *a, **kw: popen_calls.append(a))
    monkeypatch.setattr(runner, "_verify_effective_worker_permissions", lambda *a, **kw: None)
    monkeypatch.setattr(wo, "_throttle_worker_dispatch", lambda *a, **kw: None)
    monkeypatch.setattr(wo, "_record_model_attempt", lambda *a, **kw: None)

    candidates = [
        {"model_id": "iceman-contributor-free", "name": "Iceman", "is_free": True},
        {"model_id": "hy4-flash-free", "name": "Hy4", "is_free": True},
    ]
    output_dir = tmp_path / "out"
    output_dir.mkdir()

    with pytest.raises(RuntimeError):
        wo._translate_text_asset(
            project_root=str(tmp_path),
            asset_name="body",
            source_text="Sample English paragraph.",
            output_dir=output_dir,
            model_candidates=candidates,
            catalog_source="test",
            allow_over_limit=False,
            timeout_seconds=30,
        )

    assert len(popen_calls) == 0
