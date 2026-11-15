import json
import pathlib
import re
import shutil
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))

import translation_validator
import worker_orchestrator

REAL_DIAG = pathlib.Path(
    r"E:\Agent\WeChat\data\literature_cache\10_1038_s41467-026-79156-7\translation\diagnostics\body_0006_062ad4f642"
)


def _load_recover_fn():
    """Load _try_recover_from_diagnostics from worker_orchestrator.py for isolated unit testing."""
    src_lines = pathlib.Path("scripts/worker_orchestrator.py").read_text(encoding="utf-8").splitlines()
    start = next(i for i, l in enumerate(src_lines) if "def _try_recover_from_diagnostics(" in l)
    end = next(i for i in range(start + 1, len(src_lines)) if src_lines[i].strip() == "success_record = None")
    block = "\n".join(l[8:] if len(l) >= 8 else "" for l in src_lines[start:end])
    ns = {
        "Path": pathlib.Path,
        "re": re,
        "json": json,
        "_sha256_bytes": worker_orchestrator._sha256_bytes,
        "validate_translation_chunk": translation_validator.validate_translation_chunk,
        "_atomic_write_text": worker_orchestrator._atomic_write_text,
    }
    exec(block, ns)
    return ns["_try_recover_from_diagnostics"]


_try_recover = _load_recover_fn()


def _setup_isolated_diag(tmp_path: pathlib.Path) -> tuple[pathlib.Path, str, str]:
    diag_root = tmp_path / "diagnostics"
    chunk_dir = diag_root / "body_0006_062ad4f642"
    shutil.copytree(REAL_DIAG, chunk_dir)
    src = (chunk_dir / "source_chunk.txt").read_text(encoding="utf-8")
    sha = worker_orchestrator._sha256_bytes(src.encode("utf-8"))
    return diag_root, src, sha


def test_scenario_a_reuses_longcat_attempt_05_without_model_call(tmp_path):
    diag_root, src, sha = _setup_isolated_diag(tmp_path)
    out_path = tmp_path / "body_0006_062ad4f642.zh.md"
    rec = _try_recover(
        diagnostics_root=diag_root,
        chunk_id="body_0006_062ad4f642",
        source_chunk=src,
        input_sha=sha,
        output_path=out_path,
        old_record=None,
        attempt_history=[],
    )
    assert rec is not None
    assert rec["state"] == "completed"
    assert rec["model_id"] == "longcat-2.5-free"
    assert rec["reused_from_diagnostics"] is True
    assert "attempt_05_initial_longcat-2.5-free.zh.md" in rec["reused_candidate"]
    assert out_path.is_file()
    assert out_path.read_text(encoding="utf-8").strip() != ""


def test_scenario_b_only_failed_iceman_beam_not_reused(tmp_path):
    diag_root, src, sha = _setup_isolated_diag(tmp_path)
    chunk_dir = diag_root / "body_0006_062ad4f642"
    for p in chunk_dir.glob("*longcat*"):
        p.unlink()
    out_path = tmp_path / "body_0006_062ad4f642.zh.md"
    rec = _try_recover(
        diagnostics_root=diag_root,
        chunk_id="body_0006_062ad4f642",
        source_chunk=src,
        input_sha=sha,
        output_path=out_path,
        old_record=None,
        attempt_history=[],
    )
    assert rec is None
    assert not out_path.exists()


def test_scenario_c_source_hash_mismatch_blocks_reuse(tmp_path):
    diag_root, src, _ = _setup_isolated_diag(tmp_path)
    out_path = tmp_path / "body_0006_062ad4f642.zh.md"
    rec = _try_recover(
        diagnostics_root=diag_root,
        chunk_id="body_0006_062ad4f642",
        source_chunk=src,
        input_sha="0" * 64,
        output_path=out_path,
        old_record=None,
        attempt_history=[],
    )
    assert rec is None
    assert not out_path.exists()


def test_scenario_d_empty_or_truncated_candidate_not_reused(tmp_path):
    diag_root, src, sha = _setup_isolated_diag(tmp_path)
    chunk_dir = diag_root / "body_0006_062ad4f642"
    (chunk_dir / "attempt_05_initial_longcat-2.5-free.zh.md").write_text("", encoding="utf-8")
    (chunk_dir / "attempt_06_repair_longcat-2.5-free.zh.md").write_text("截断文本", encoding="utf-8")
    out_path = tmp_path / "body_0006_062ad4f642.zh.md"
    rec = _try_recover(
        diagnostics_root=diag_root,
        chunk_id="body_0006_062ad4f642",
        source_chunk=src,
        input_sha=sha,
        output_path=out_path,
        old_record=None,
        attempt_history=[],
    )
    assert rec is None
    assert not out_path.exists()


def test_scenario_e_unrelated_chunk_unaffected(tmp_path):
    diag_root, src, sha = _setup_isolated_diag(tmp_path)
    out_path = tmp_path / "body_0007_other.zh.md"
    rec = _try_recover(
        diagnostics_root=diag_root,
        chunk_id="body_0007_other",
        source_chunk=src,
        input_sha=sha,
        output_path=out_path,
        old_record=None,
        attempt_history=[],
    )
    assert rec is None
    assert not out_path.exists()
