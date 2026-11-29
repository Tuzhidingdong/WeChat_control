from pathlib import Path
from unittest.mock import patch

from scripts.worker_orchestrator import (
    _recover_chunk_fine_grained,
    _sha256_bytes,
    _split_chunk_semantically,
)


def test_split_chunk_semantically_preserves_sentences_and_formulas():
    p1 = "Catalyst A2B3 (at 25 °C and 1.5 MPa) showed 92.3% selectivity. It remained stable for 12 h."
    p2 = "Further XPS analysis of Fe2O3 (binding energy 711.2 eV) confirmed the oxidation state."
    text = f"{p1}\n\n{p2}"
    parts = _split_chunk_semantically(text, max_chars=110)
    assert len(parts) == 2
    assert parts[0] == p1
    assert parts[1] == p2


def test_fine_grained_recovery_reuses_completed_subchunk_and_validates(tmp_path: Path):
    p1 = "Catalyst A2B3 achieved 95.0% yield at 80 °C."
    p2 = "Control sample B4C3 reached 42.5% yield in 10 h."
    source_chunk = f"{p1}\n\n{p2}"
    input_sha = _sha256_bytes(source_chunk.encode("utf-8"))

    # Use max_chars=60? _recover_chunk_fine_grained uses 1800, so make >1800 chars
    long_p1 = ("Catalyst A2B3 achieved 95.0% yield at 80 °C. " * 30).strip()
    long_p2 = ("Control sample B4C3 reached 42.5% yield in 10 h. " * 30).strip()
    source_chunk = f"{long_p1}\n\n{long_p2}"
    input_sha = _sha256_bytes(source_chunk.encode("utf-8"))

    diag_root = tmp_path / "diagnostics"
    out_path = tmp_path / "sections" / "body_0001.zh.md"
    out_path.parent.mkdir(parents=True, exist_ok=True)

    zh_p1 = ("催化剂 A2B3 在 80 °C 下实现了 95.0% 的产率。" * 30).strip()
    zh_p2 = ("对照样品 B4C3 在 10 h 内达到 42.5% 的产率。" * 30).strip()

    calls: list[str] = []

    def fake_execute(**kwargs):
        cid = kwargs["chunk_id"]
        calls.append(cid)
        out = kwargs["output_path"]
        out.parent.mkdir(parents=True, exist_ok=True)
        zh = zh_p1 if "__sub_01_" in cid else zh_p2
        out.write_text(zh + "\n", encoding="utf-8")
        return {
            "valid": True,
            "remote_state": "completed",
            "candidate_text": zh,
            "validation": None,
        }

    with patch("scripts.worker_orchestrator._execute_translation_attempt", side_effect=fake_execute):
        rec = _recover_chunk_fine_grained(
            project_root=str(tmp_path),
            asset_name="body",
            chunk_id="body_test",
            source_chunk=source_chunk,
            input_sha=input_sha,
            output_path=out_path,
            diagnostics_root=diag_root,
            ordered_candidates=[{"model_id": "free-model-a"}],
            slot_scope="test",
            catalog_source="test",
            allow_over_limit=False,
            timeout_seconds=60,
            attempt_history=[],
            repair_count=0,
        )

    assert rec is not None
    assert rec["state"] == "complete"
    assert rec["recovery_mode"] == "fine_grained_subchunk"
    assert rec["subchunk_count"] == 2
    assert len(calls) == 2
    assert out_path.is_file()

    # Re-run: should reuse both completed sub-chunks with 0 new model calls
    calls.clear()
    with patch("scripts.worker_orchestrator._execute_translation_attempt", side_effect=fake_execute):
        rec2 = _recover_chunk_fine_grained(
            project_root=str(tmp_path),
            asset_name="body",
            chunk_id="body_test",
            source_chunk=source_chunk,
            input_sha=input_sha,
            output_path=out_path,
            diagnostics_root=diag_root,
            ordered_candidates=[{"model_id": "free-model-a"}],
            slot_scope="test",
            catalog_source="test",
            allow_over_limit=False,
            timeout_seconds=60,
            attempt_history=[],
            repair_count=0,
        )
    assert rec2 is not None
    assert len(calls) == 0
