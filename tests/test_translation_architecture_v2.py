"""Offline cross-paper regression tests for Translation Architecture v2."""

from __future__ import annotations

from pathlib import Path

from scripts.attempt_ledger import aggregate_deduplicated_usage
from scripts.document_ir import BlockType, classify_and_build_ir, partition_for_chunking
from scripts.local_worker_supervisor import (
    LocalWorkerSupervisor,
    LocalWorkflowState,
    RemoteState,
    SupervisorTaskState,
)
from scripts.scientific_protection import (
    MatchResult,
    compare_scientific_entities,
    protect_high_risk_identifiers,
    restore_and_verify_placeholders,
)


def test_sample_a_document_ir_bypasses_references_keeps_acknowledgements() -> None:
    sample_a = Path(
        r"E:\Agent\WeChat\data\literature_cache\10_1002_adfm_79178\translation\diagnostics\body_0037_c5bfb0063a\source_chunk.txt"
    )
    text = sample_a.read_text(encoding="utf-8")
    blocks = classify_and_build_ir(text, source_file=str(sample_a))
    translatable, bypassed = partition_for_chunking(blocks)

    trans_types = {b.block_type for b in translatable}
    bypass_types = {b.block_type for b in bypassed}

    assert BlockType.AUTHOR_CONTRIBUTIONS in trans_types
    assert BlockType.ACKNOWLEDGEMENTS in trans_types
    assert BlockType.REFERENCES in bypass_types
    assert all("10.1038/s41560-026-01973-3" not in b.content for b in translatable)


def test_document_ir_no_header_references_heuristic() -> None:
    text = (
        "This section discusses electrocatalytic CO2 reduction.\n\n"
        "[1] A. Smith, J. Doe, Nature 2024, 10.1038/s41586-024-00001-1.\n"
        "[2] B. Lee, C. Wu, Science 2025, 10.1126/science.abc1234."
    )
    blocks = classify_and_build_ir(text)
    translatable, bypassed = partition_for_chunking(blocks)
    assert len(translatable) == 1
    assert len(bypassed) == 1
    assert bypassed[0].block_type == BlockType.REFERENCES


def test_l1_placeholder_protection_and_order_independent_restore() -> None:
    src = "See DOI 10.1038/s41560-026-01973-3 and https://example.org/data for details."
    protected, manifest = protect_high_risk_identifiers(src, chunk_id="c1", attempt_id="a1")
    assert "⟦P01⟧" in protected and "⟦P02⟧" in protected

    # Reordered + tolerant brackets in Chinese translation
    translated = "详情请见【P02】以及 ⟦ P01 ⟧。"
    restored, check = restore_and_verify_placeholders(translated, manifest)
    assert check.ok is True
    assert "10.1038/s41560-026-01973-3" in restored
    assert "https://example.org/data" in restored

    # Forged / missing detection
    _, bad_check = restore_and_verify_placeholders("详情请见⟦P99⟧。", manifest)
    assert bad_check.ok is False
    assert "⟦P01⟧" in bad_check.missing
    assert "⟦P99⟧" in bad_check.forged


def test_unified_scientific_entity_normalizer_boundaries() -> None:
    assert compare_scientific_entities("CO₂", "CO<sub>2</sub>")["status"] == MatchResult.FORMAT_EQUIVALENT.value
    assert compare_scientific_entities("CO2", "CO2RR")["status"] == MatchResult.SEMANTIC_MISMATCH.value
    assert compare_scientific_entities("NiCo2O4", "NiCo2")["status"] == MatchResult.SEMANTIC_MISMATCH.value
    assert compare_scientific_entities("-0.4", "0.4")["status"] == MatchResult.SEMANTIC_MISMATCH.value
    assert compare_scientific_entities("10.1038/s41467-022-30677-x", "10.1038/s41467")["status"] == MatchResult.SEMANTIC_MISMATCH.value


def test_attempt_ledger_deduplicates_reconciled_jobs() -> None:
    records = [
        {"job_id": "cli-1", "state": "outcome_unknown", "usage": {}},
        {"job_id": "cli-1", "state": "remote_job_reconciled", "usage": {"reasoning": 65368}},
        {"job_id": "cli-1", "state": "completed_numeric_mismatch", "usage": {"reasoning": 65368, "input": 1000, "output": 500}},
    ]
    totals = aggregate_deduplicated_usage(records)
    assert totals["calls"] == 1
    assert totals["reasoning"] == 65368
    assert totals["input"] == 1000


def test_local_worker_supervisor_mock_lifecycle(tmp_path: Path) -> None:
    alive_pids = {1001, 1002}
    sup = LocalWorkerSupervisor(tmp_path, pid_checker=lambda pid: pid in alive_pids)
    out_file = tmp_path / "c1.zh.md"

    st = SupervisorTaskState(
        chunk_id="c1",
        attempt_id="att-1",
        job_id="cli-mock-1",
        supervisor_pid=1001,
        child_pid=1002,
        remote_state=RemoteState.RUNNING.value,
        local_state=LocalWorkflowState.WAITING.value,
        output_path=str(out_file),
        updated_at="2026-11-17T17:00:00Z",
    )
    sup.save_state(st)

    # Case A: BAT exits, Supervisor + child still alive -> cannot duplicate dispatch
    can, reason = sup.can_dispatch("c1")
    assert can is False
    assert reason == "active_supervisor_or_child_running"
    reconciled = sup.reconcile_on_reconnect("c1")
    assert reconciled is not None and reconciled.local_state == LocalWorkflowState.WAITING.value

    # Case C: Both Supervisor and child die with no output -> OUTCOME_UNKNOWN
    alive_pids.clear()
    reconciled_dead = sup.reconcile_on_reconnect("c1")
    assert reconciled_dead is not None and reconciled_dead.local_state == LocalWorkflowState.OUTCOME_UNKNOWN.value
    can2, reason2 = sup.can_dispatch("c1")
    assert can2 is False
    assert reason2 == "outcome_unknown_requires_reconciliation"


def test_real_windows_detached_supervisor_process(tmp_path: Path) -> None:
    import sys
    import time
    from scripts.local_worker_supervisor import spawn_detached_supervisor

    out_file = tmp_path / "real_proc_out.zh.md"
    fake_cli_code = (
        "import time, pathlib; "
        "time.sleep(0.6); "
        f"pathlib.Path(r'{out_file}').write_text('翻译完成', encoding='utf-8')"
    )
    sup_pid = spawn_detached_supervisor(
        state_dir=tmp_path,
        chunk_id="real_c1",
        attempt_id="att-real-1",
        job_id="cli-fake-1",
        output_path=out_file,
        child_cmd=[sys.executable, "-c", fake_cli_code],
    )
    assert sup_pid > 0

    sup = LocalWorkerSupervisor(tmp_path)
    # Wait briefly for supervisor to write initial WAITING state
    for _ in range(20):
        st = sup.load_state("real_c1")
        if st is not None:
            break
        time.sleep(0.05)
    assert st is not None
    assert st.supervisor_pid == sup_pid
    can, reason = sup.can_dispatch("real_c1")
    assert can is False

    # Wait for detached supervisor + fake CLI child to finish naturally
    for _ in range(30):
        st = sup.load_state("real_c1")
        if st is not None and st.local_state == LocalWorkflowState.RESULT_COLLECTED.value:
            break
        time.sleep(0.1)
    assert st is not None
    assert st.local_state == LocalWorkflowState.RESULT_COLLECTED.value
    assert out_file.read_text(encoding="utf-8") == "翻译完成"


def test_production_chunker_sample_a_bypasses_references() -> None:
    from scripts.worker_orchestrator import _split_translation_chunks

    sample_a = Path(
        r"E:\Agent\WeChat\data\literature_cache\10_1002_adfm_79178\translation\diagnostics\body_0037_c5bfb0063a\source_chunk.txt"
    )
    text = sample_a.read_text(encoding="utf-8")
    chunks = _split_translation_chunks(text, max_chars=8000)
    joined = "\n\n".join(chunks)

    assert "Author Contributions" in joined
    assert "Acknowledgements" in joined
    assert "10.1038/s41560-026-01973-3" not in joined


def test_validate_translation_chunk_v2_end_to_end() -> None:
    from scripts.translation_validator import validate_translation_chunk_v2

    src = "See DOI 10.1038/s41560-026-01973-3 for CO2 reduction."
    protected, manifest = protect_high_risk_identifiers(src, chunk_id="c1", attempt_id="a1")
    assert "⟦P01⟧" in protected

    ok_res = validate_translation_chunk_v2(src, "参见 DOI ⟦P01⟧ 中的 CO2 还原研究。", protection_manifest=manifest)
    assert ok_res.is_valid is True

    bad_res = validate_translation_chunk_v2(src, "参见 DOI ⟦P99⟧ 中的 CO2 还原研究。", protection_manifest=manifest)
    assert bad_res.is_valid is False
    assert bad_res.reason_code == "PLACEHOLDER_MISMATCH"


def test_attempt_event_ledger_append_and_dedup(tmp_path: Path) -> None:
    from scripts.attempt_ledger import record_attempt_event

    ledger = tmp_path / "attempt_events.jsonl"
    record_attempt_event(
        ledger,
        event_id="evt-1",
        attempt_id="att-1",
        chunk_id="c1",
        model_id="beam-free",
        event_type="dispatch_submitted",
        remote_state="running",
        job_id="cli-1",
    )
    record_attempt_event(
        ledger,
        event_id="evt-2",
        attempt_id="att-1",
        chunk_id="c1",
        model_id="beam-free",
        event_type="result_collected",
        remote_state="completed",
        job_id="cli-1",
    )
    lines = ledger.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2


def test_attempt_start_and_multi_launcher_reconnect(tmp_path: Path) -> None:
    import sys
    import time
    from scripts.attempt_ledger import record_attempt_start
    from scripts.local_worker_supervisor import spawn_detached_supervisor

    attempt_log = tmp_path / "attempts.jsonl"
    record_attempt_start(
        attempt_log,
        attempt_id="att-multi-1",
        chunk_id="c_multi",
        model_id="beam-free",
        attempt_kind="initial",
        source_hash="sha-src",
        protection_map_hash="sha-map",
        prompt_hash="sha-prompt",
    )
    assert len(attempt_log.read_text(encoding="utf-8").splitlines()) == 1

    out_file = tmp_path / "multi_out.zh.md"
    fake_cli_code = (
        "import time, pathlib; "
        "time.sleep(0.6); "
        f"pathlib.Path(r'{out_file}').write_text('多进程重连完成', encoding='utf-8')"
    )
    # Launcher A spawns detached Supervisor + fake CLI child, then Launcher A exits
    launcher_a_code = (
        "import sys; "
        "from pathlib import Path; "
        "from scripts.local_worker_supervisor import spawn_detached_supervisor; "
        f"spawn_detached_supervisor(Path(r'{tmp_path}'), 'c_multi', 'att-multi-1', 'cli-multi-1', Path(r'{out_file}'), [sys.executable, '-c', {fake_cli_code!r}])"
    )
    import subprocess
    proc_a = subprocess.run([sys.executable, "-c", launcher_a_code], cwd=r"E:\Agent\WeChat", check=True)
    assert proc_a.returncode == 0

    # Launcher B connects to existing Supervisor and is blocked from duplicate dispatch
    sup_b = LocalWorkerSupervisor(tmp_path)
    for _ in range(20):
        st = sup_b.load_state("c_multi")
        if st is not None:
            break
        time.sleep(0.05)
    assert st is not None
    can_b, reason_b = sup_b.can_dispatch("c_multi")
    assert can_b is False

    # Wait for detached Supervisor to finish and Launcher B to observe RESULT_COLLECTED
    for _ in range(30):
        st = sup_b.load_state("c_multi")
        if st is not None and st.local_state == LocalWorkflowState.RESULT_COLLECTED.value:
            break
        time.sleep(0.1)
    assert st is not None
    assert st.local_state == LocalWorkflowState.RESULT_COLLECTED.value
    assert out_file.read_text(encoding="utf-8") == "多进程重连完成"


def test_opencode_cli_runner_supervised_fake_cli_end_to_end(tmp_path: Path) -> None:
    import sys
    import time
    from scripts.opencode_cli_runner import run_supervised_cli_job

    out_file = tmp_path / "runner_out.zh.md"
    fake_cli_code = (
        "import time, pathlib; "
        "time.sleep(0.5); "
        f"pathlib.Path(r'{out_file}').write_text('Runner集成完成', encoding='utf-8')"
    )
    res1 = run_supervised_cli_job(
        state_dir=tmp_path,
        attempt_id="att-runner-1",
        job_id="cli-runner-1",
        output_path=out_file,
        command=[sys.executable, "-c", fake_cli_code],
    )
    assert res1["dispatched"] is True

    sup = LocalWorkerSupervisor(tmp_path)
    for _ in range(20):
        if sup.load_state("att-runner-1") is not None:
            break
        time.sleep(0.05)

    # Duplicate submission with same attempt_id must not dispatch a second Fake CLI
    res2 = run_supervised_cli_job(
        state_dir=tmp_path,
        attempt_id="att-runner-1",
        job_id="cli-runner-1",
        output_path=out_file,
        command=[sys.executable, "-c", fake_cli_code],
    )
    assert res2["dispatched"] is False

    for _ in range(30):
        st = sup.load_state("att-runner-1")
        if st is not None and st.local_state == LocalWorkflowState.RESULT_COLLECTED.value:
            break
        time.sleep(0.1)
    assert st is not None and st.local_state == LocalWorkflowState.RESULT_COLLECTED.value
    assert out_file.read_text(encoding="utf-8") == "Runner集成完成"



def test_opencode_cli_client_start_worker_supervised_no_none_pid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OpenCodeCLIClient.start_worker() must not raise AttributeError on None.pid when supervised."""
    import scripts.opencode_cli_runner as cli_runner

    agent_dir = tmp_path / ".opencode" / "agents"
    agent_dir.mkdir(parents=True, exist_ok=True)
    (agent_dir / f"{cli_runner.AGENT_ID}.md").write_text("# test agent\n", encoding="utf-8")

    monkeypatch.setattr(cli_runner, "_validate_worker_agent", lambda _p: "dummy-policy-sha256")
    monkeypatch.setattr(
        cli_runner,
        "run_supervised_cli_job",
        lambda **kwargs: {
            "dispatched": True,
            "reason": "started",
            "attempt_id": kwargs["attempt_id"],
            "job_id": kwargs["job_id"],
            "supervisor_pid": 424242,
        },
    )

    client = cli_runner.OpenCodeCLIClient()
    res = client.start_worker(
        raw_root=str(tmp_path),
        role="translator",
        task="Translate this chunk.",
        model_id="iceman-contributor-free",
        worker_slot="translator_body_1_test",
        session_strategy="new",
        artifact_path=str(tmp_path / "out.zh.md"),
        input_signature="sig-test-123",
    )
    assert res["state"] == "running"
    assert res["pid"] == 424242
    assert res["supervisor_pid"] == 424242
    assert res["job_id"] not in client._processes



def test_summarize_worker_usage_and_recovery_reconciled_and_two_sources(tmp_path: Path) -> None:
    """Verify _summarize_worker_usage_and_recovery handles reconciled jobs, two-source dedup, and unknown usage."""
    import json
    from scripts.run_autonomous import _summarize_worker_usage_and_recovery

    opencode_dir = tmp_path / "data" / "runtime" / "opencode"
    opencode_dir.mkdir(parents=True, exist_ok=True)
    cli_jobs = opencode_dir / "cli_jobs"

    # 1. cli-6be: completed in job.json, remote_job_reconciled+completed in model_usage.jsonl
    j1 = cli_jobs / "cli-6be"
    j1.mkdir(parents=True, exist_ok=True)
    (j1 / "job.json").write_text(json.dumps({
        "job_id": "cli-6be",
        "role": "translator",
        "model_id": "longcat-2.5-free",
        "state": "completed",
        "remote_job_state": "completed",
        "usage": {
            "input_tokens": 7005,
            "output_tokens": 1697,
            "reasoning_tokens": 29772,
            "cache_read_tokens": 128,
            "cache_write_tokens": 3146,
            "usage_source": "session_export",
        },
    }), encoding="utf-8")

    # 2. cli-b676: outcome_unknown with session_export usage in job.json only
    j2 = cli_jobs / "cli-b676"
    j2.mkdir(parents=True, exist_ok=True)
    (j2 / "job.json").write_text(json.dumps({
        "job_id": "cli-b676",
        "role": "translator",
        "model_id": "iceman-contributor-free",
        "state": "outcome_unknown",
        "usage": {
            "input_tokens": 3,
            "output_tokens": 18,
            "reasoning_tokens": 0,
            "cache_read_tokens": 0,
            "cache_write_tokens": 2385,
            "usage_source": "session_export",
        },
    }), encoding="utf-8")

    # 3. cli-b9d: outcome_unknown with empty usage
    j3 = cli_jobs / "cli-b9d"
    j3.mkdir(parents=True, exist_ok=True)
    (j3 / "job.json").write_text(json.dumps({
        "job_id": "cli-b9d",
        "role": "translator",
        "model_id": "iceman-contributor-free",
        "state": "outcome_unknown",
        "usage": {},
    }), encoding="utf-8")

    # model_usage.jsonl has cli-6be (empty + reconciled) AND an unrelated historical job
    (opencode_dir / "model_usage.jsonl").write_text(
        "\n".join([
            json.dumps({
                "job_id": "cli-6be",
                "role": "translator",
                "model_id": "longcat-2.5-free",
                "state": "outcome_unknown",
                "usage": {},
                "timestamp": "2026-11-17T07:13:50+00:00",
            }),
            json.dumps({
                "job_id": "cli-6be",
                "role": "translator",
                "model_id": "longcat-2.5-free",
                "state": "remote_job_reconciled",
                "remote_job_state": "completed",
                "usage": {
                    "input_tokens": 7005,
                    "output_tokens": 1697,
                    "reasoning_tokens": 29772,
                    "cache_read_tokens": 128,
                    "cache_write_tokens": 3146,
                    "usage_source": "session_export",
                },
                "timestamp": "2026-11-17T10:10:44+00:00",
            }),
            json.dumps({
                "job_id": "cli-unrelated-old",
                "role": "translator",
                "model_id": "longcat-2.5-free",
                "state": "completed",
                "usage": {"input_tokens": 9999, "output_tokens": 9999},
                "timestamp": "2026-11-16T01:00:00+00:00",
            }),
        ]) + "\n",
        encoding="utf-8",
    )

    usage_summary, _ = _summarize_worker_usage_and_recovery(
        pipeline_dirs=[],
        jobs=[{"job_id": "cli-6be"}, {"job_id": "cli-b676"}, {"job_id": "cli-b9d"}],
        created_at="2026-11-17T10:09:50+00:00",
        finished_at="2026-11-17T10:10:50+00:00",
        project_root=tmp_path,
    )

    assert usage_summary["total_calls"] == 3
    assert usage_summary["completed_calls"] == 1
    assert usage_summary["failed_or_recovered_calls"] == 2
    assert usage_summary["known_usage_calls"] == 2
    assert usage_summary["unknown_usage_calls"] == 1
    assert usage_summary["total_input_tokens"] == 7008
    assert usage_summary["total_output_tokens"] == 1715
    assert usage_summary["total_reasoning_tokens"] == 29772
    assert usage_summary["total_cache_read_tokens"] == 128
    assert usage_summary["total_cache_write_tokens"] == 5531
    assert usage_summary["completed_usage"]["input_tokens"] == 7005
    assert usage_summary["unconfirmed_usage"]["input_tokens"] == 3



def test_wait_result_reconciles_completed_supervisor_while_pid_still_closing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """wait_result() must reconcile completed .supervisor.json even if Supervisor PID is still closing."""
    import json
    import scripts.opencode_cli_runner as cli_runner

    monkeypatch.setattr(cli_runner, "_session_export_summary", lambda *a, **kw: {})
    monkeypatch.setattr(cli_runner, "_recorded_pid_matches", lambda _rec: True)

    client = cli_runner.OpenCodeCLIClient()
    job_id = "cli-44444444444444444444444444444444"
    job_dir = tmp_path / "data" / "runtime" / "opencode" / "cli_jobs" / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    events = job_dir / "events.jsonl"
    events.write_text(
        "\n".join([
            json.dumps({"type": "step_start", "sessionID": "ses_4"}),
            json.dumps({"type": "text", "sessionID": "ses_4", "part": {"type": "text", "text": "译文完成"}}),
            json.dumps({"type": "step_finish", "sessionID": "ses_4", "part": {"type": "step-finish", "reason": "stop"}}),
        ]) + "\n",
        encoding="utf-8",
    )
    (job_dir / "job.json").write_text(json.dumps({
        "job_id": job_id,
        "state": "running",
        "pid": 8768,
        "supervisor_pid": 8768,
        "created_at": "2026-11-17T11:34:47+00:00",
        "events_path": str(events),
        "stderr_path": str(job_dir / "stderr.log"),
    }), encoding="utf-8")
    (job_dir / f"{job_id}.supervisor.json").write_text(json.dumps({
        "job_id": job_id,
        "supervisor_pid": 8768,
        "child_pid": 2492,
        "child_exit_code": 0,
        "remote_state": "completed",
        "local_state": "result_collected",
        "updated_at": "2026-11-17T11:35:51+00:00",
    }), encoding="utf-8")

    res = client.wait_result(job_id=job_id, raw_root=str(tmp_path), timeout_seconds=5, poll_interval=0.1)
    assert res["state"] == "completed"


def test_scientific_subscript_equivalence_in_validator() -> None:
    """Unicode subscripts (CO₂, CO₂RR, H₂O, NiCo₂O₄) must match ASCII equivalents without losing stoichiometry."""
    from scripts.translation_validator import validate_translation_chunk

    src = "CO2 reduction (CO2RR) in H2O over NiCo2O4 catalyst."
    tgt_ok = "在H₂O中，NiCo₂O₄催化剂上的CO₂还原反应（CO₂RR）。"
    res_ok = validate_translation_chunk(src, tgt_ok)
    assert res_ok.is_valid, f"Expected valid, got {res_ok.reason_code}"

    tgt_bad = "在H₂O中，NiCo₂催化剂上的CO₂还原反应（CO₂RR）。"
    res_bad = validate_translation_chunk(src, tgt_bad)
    assert not res_bad.is_valid
