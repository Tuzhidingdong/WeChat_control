from __future__ import annotations

import hashlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from scripts import worker_orchestrator as wo
from scripts.scientific_protection import protect_high_risk_identifiers
from scripts.worker_artifacts import prepare_worker_artifact, worker_artifact_paths


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def test_wrapped_prompt_with_protected_chunk_dispatches_p01_and_recovers(tmp_path: Path):
    chunk_id = "body_0001_synth"
    source_chunk = "See 10.1000/xyz-123.1 for details on the catalyst."
    sig = wo._sha256_bytes(b"synth-sig-1")
    protected_chunk, manifest = protect_high_risk_identifiers(
        source_chunk, chunk_id=chunk_id, attempt_id=sig, canonical_doi="10.1000/xyz-123.1"
    )
    assert "⟦P01⟧" in protected_chunk
    assert "⟦P01⟧" in [item.placeholder_id for item in manifest.items]

    wrapped_prompt = f"### HEADER\n{protected_chunk.strip()}\n### FOOTER"
    output_path = tmp_path / "sections" / f"{chunk_id}.zh.md"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    progress_path = tmp_path / "progress.json"
    dispatched_tasks: list[str] = []

    def fake_start_worker(**kwargs):
        dispatched_tasks.append(kwargs["task"])
        prepare_worker_artifact(
            output_path,
            content="详见 ⟦P01⟧ 中关于催化剂的描述。",
            role="translator",
            model_id="free-model",
            input_signature=sig,
        )
        return {"job_id": "cli-prot-1", "session_id": "ses-prot-1", "pid": 101}

    mock_client = SimpleNamespace(
        start_worker=fake_start_worker,
        wait_result=lambda **kw: {"job_id": "cli-prot-1", "state": "completed", "terminal_state": "completed"},
        job_result=lambda **kw: {"job_id": "cli-prot-1", "state": "completed", "terminal_state": "completed", "usage": {}},
        cancel_worker=lambda **kw: None,
    )

    with patch.object(wo.core, "CLIENT", mock_client), \
         patch.object(wo, "_throttle_worker_dispatch", return_value=None), \
         patch.object(wo, "_record_model_attempt", return_value=None), \
         patch.object(wo, "_reconcile_worker_usage", return_value=None), \
         patch.object(wo, "_note_worker_rate_limit", return_value=None), \
         patch(
             "scripts.translation_validator.validate_translation_chunk_v2",
             side_effect=lambda src, txt, protection_manifest=None: SimpleNamespace(
                 is_valid=("⟦P01⟧" in txt and protection_manifest is manifest),
                 reason_code="OK",
                 summary="ok",
             ),
         ):
        res = wo._execute_translation_attempt(
            project_root=str(tmp_path),
            asset_name="paper_body",
            chunk_id=chunk_id,
            source_chunk=source_chunk,
            source_input_sha=_sha256(source_chunk),
            attempt_input_sig=sig,
            output_path=output_path,
            progress_path=progress_path,
            new_records=[],
            candidate={"model_id": "free-model"},
            attempt_index=1,
            attempt_kind="initial",
            repair_round=0,
            worker_slot="translator_body_1",
            prompt=wrapped_prompt,
            catalog_source="cache",
            allow_over_limit=False,
            timeout_seconds=10,
            active_resume=None,
            protection_manifest=manifest,
        )

    assert res["valid"] is True
    assert len(dispatched_tasks) == 1
    assert "⟦P01⟧" in dispatched_tasks[0]
    assert worker_artifact_paths(output_path)["receipt"].is_file()


def test_fail_closed_when_prompt_missing_expected_placeholder_never_calls_start_worker(tmp_path: Path):
    chunk_id = "body_0002_synth"
    source_chunk = "See 10.1000/xyz-999.1 for details."
    sig = wo._sha256_bytes(b"synth-sig-2")
    _, manifest = protect_high_risk_identifiers(
        source_chunk, chunk_id=chunk_id, attempt_id=sig, canonical_doi="10.1000/xyz-999.1"
    )
    assert manifest.items

    output_path = tmp_path / "sections" / f"{chunk_id}.zh.md"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    progress_path = tmp_path / "progress.json"
    start_calls: list[dict] = []

    mock_client = SimpleNamespace(
        start_worker=lambda **kw: start_calls.append(kw),
        wait_result=lambda **kw: {},
        job_result=lambda **kw: {},
        cancel_worker=lambda **kw: None,
    )

    with patch.object(wo.core, "CLIENT", mock_client):
        with pytest.raises(ValueError, match="PROTECTION_PLACEHOLDER_INPUT_MISMATCH"):
            wo._execute_translation_attempt(
                project_root=str(tmp_path),
                asset_name="paper_body",
                chunk_id=chunk_id,
                source_chunk=source_chunk,
                source_input_sha=_sha256(source_chunk),
                attempt_input_sig=sig,
                output_path=output_path,
                progress_path=progress_path,
                new_records=[],
                candidate={"model_id": "free-model"},
                attempt_index=1,
                attempt_kind="initial",
                repair_round=0,
                worker_slot="translator_body_2",
                prompt="unprotected prompt without placeholder",
                catalog_source="cache",
                allow_over_limit=False,
                timeout_seconds=10,
                active_resume=None,
                protection_manifest=manifest,
            )

    assert start_calls == []
