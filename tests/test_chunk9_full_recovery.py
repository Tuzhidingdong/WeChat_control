from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from unittest.mock import patch

import pytest

from scripts.worker_orchestrator import TRANSLATION_PROMPT_VERSION, _translate_text_asset


REAL_CHUNK9_DIAG_DIR = Path(
    r"E:\Agent\WeChat\data\literature_cache\10_1038_s41467-026-79156-7\translation\diagnostics\body_0009_97f8b0b58e"
)


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@pytest.mark.skipif(not REAL_CHUNK9_DIAG_DIR.is_dir(), reason="Real Chunk 9 diagnostics directory not present")
def test_chunk9_resume_gives_longcat_initial_without_repeating_iceman_repair(tmp_path: Path):
    source_chunk = (REAL_CHUNK9_DIAG_DIR / "source_chunk.txt").read_text(encoding="utf-8", errors="replace")
    input_sha = _sha256_text(source_chunk)
    chunk_id = f"body_0001_{input_sha[:10]}"

    output_dir = tmp_path / "translation" / "chunks"
    output_dir.mkdir(parents=True, exist_ok=True)
    diagnostics_root = tmp_path / "translation" / "diagnostics"
    chunk_diag_dir = diagnostics_root / chunk_id
    shutil.copytree(REAL_CHUNK9_DIAG_DIR, chunk_diag_dir)

    progress_path = output_dir / "chunks_manifest.json"
    attempt_history = [
        {
            "attempt_seq": 1,
            "attempt_kind": "initial",
            "model_id": "iceman-contributor-free",
            "remote_state": "completed",
            "candidate_draft_path": str(chunk_diag_dir / "attempt_01_initial_iceman-contributor-free.zh.md"),
        },
        {
            "attempt_seq": 2,
            "attempt_kind": "repair",
            "repair_round": 1,
            "model_id": "iceman-contributor-free",
            "remote_state": "completed",
            "candidate_draft_path": str(chunk_diag_dir / "attempt_02_repair_iceman-contributor-free.zh.md"),
        },
        {
            "attempt_seq": 3,
            "attempt_kind": "initial",
            "model_id": "beam-free",
            "remote_state": "completed",
            "candidate_draft_path": str(chunk_diag_dir / "attempt_03_initial_beam-free.zh.md"),
        },
        {
            "attempt_seq": 4,
            "attempt_kind": "repair",
            "repair_round": 2,
            "model_id": "iceman-contributor-free",
            "remote_state": "completed",
            "candidate_draft_path": str(chunk_diag_dir / "attempt_04_repair_iceman-contributor-free.zh.md"),
        },
    ]
    progress_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "asset_name": "body",
                "prompt_version": TRANSLATION_PROMPT_VERSION,
                "chunks": [
                    {
                        "chunk_id": chunk_id,
                        "input_sha256": input_sha,
                        "state": "failed",
                        "attempts_history": attempt_history,
                    }
                ],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    dispatched_calls: list[dict] = []

    def fake_execute_attempt(**kwargs):
        candidate = kwargs["candidate"]
        model_id = candidate["model_id"]
        attempt_kind = kwargs["attempt_kind"]
        dispatched_calls.append({"model_id": model_id, "attempt_kind": attempt_kind})

        # Return a valid translation when longcat-2.5-free is called for initial
        from scripts.translation_validator import TranslationValidationResult

        if model_id == "longcat-2.5-free" and attempt_kind == "initial":
            valid_zh = (chunk_diag_dir / "attempt_03_initial_beam-free.zh.md").read_text(encoding="utf-8")
            output_path = kwargs["output_path"]
            output_path.write_text(valid_zh, encoding="utf-8")
            return {
                "valid": True,
                "remote_state": "completed",
                "remote_error": "",
                "candidate_text": valid_zh,
                "validation": TranslationValidationResult(is_valid=True, reason_code="PASS", summary="ok"),
                "job_id": "mock-job-longcat",
                "session_id": "mock-ses-longcat",
                "usage": {},
                "record": {
                    "chunk_id": chunk_id,
                    "input_sha256": input_sha,
                    "output_path": str(output_path),
                    "output_sha256": _sha256_text(valid_zh),
                    "model_id": model_id,
                    "state": "completed",
                },
            }
        raise AssertionError(f"Unexpected dispatch: {model_id} ({attempt_kind})")

    model_candidates = [
        {"model_id": "iceman-contributor-free"},
        {"model_id": "beam-free"},
        {"model_id": "longcat-2.5-free"},
    ]

    with patch("scripts.worker_orchestrator._execute_translation_attempt", side_effect=fake_execute_attempt), \
         patch("scripts.worker_orchestrator._order_available_candidates", side_effect=lambda c: c), \
         patch("scripts.worker_orchestrator._is_model_temporarily_unavailable", return_value=(False, 0.0, "")), \
         patch("scripts.worker_orchestrator._split_translation_chunks", return_value=[source_chunk]):
        translated_text, records = _translate_text_asset(
            project_root=str(tmp_path),
            asset_name="body",
            source_text=source_chunk,
            output_dir=output_dir,
            model_candidates=model_candidates,
            catalog_source="mock",
            allow_over_limit=False,
            timeout_seconds=600,
        )

    assert len(dispatched_calls) == 1
    assert dispatched_calls[0] == {"model_id": "longcat-2.5-free", "attempt_kind": "initial"}
    assert translated_text.strip()
    assert len(records) == 1
    assert records[0]["model_id"] == "longcat-2.5-free"
