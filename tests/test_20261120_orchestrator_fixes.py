"""Targeted regression tests for 2026-11-20 production orchestrator fixes."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import scripts.worker_orchestrator as wo
from scripts.document_ir import BlockType, classify_and_build_ir, partition_for_chunking
from scripts.scientific_protection import protect_high_risk_identifiers


def test_postmerge_repair_accepts_valid_without_remote_state_key(tmp_path: Path) -> None:
    """subchunk_postmerge_repair must accept _execute_translation_attempt valid=True outputs (which omit 'remote_state')."""
    src_p1 = "First part with number 10 and 20% yield. " + ("word " * 260)
    src_p2 = "Second part with number 30 and 40% yield. " + ("text " * 260)
    source_chunk = src_p1 + "\n\n" + src_p2
    input_sha = wo._sha256_bytes(source_chunk.encode("utf-8"))
    out_path = tmp_path / "body_0001.zh.md"
    diag_root = tmp_path / "diagnostics"
    sub_chunks = wo._split_chunk_semantically(source_chunk, max_chars=1800)
    assert len(sub_chunks) >= 2

    # First subchunk passes initial; second subchunk initially drops '30' and '40%' in a weird way
    # Wait: make subchunk 1 pass with a number mismatch only detectable or repaired in postmerge.
    # Specifically, make initial subchunk 1 pass validate_translation_chunk? No, let's mock validate_translation_chunk
    # on full_zh first fail, then postmerge repair returns valid=True without 'remote_state'.
    calls = {"postmerge": 0}

    def fake_exec(**kwargs):
        kind = kwargs["attempt_kind"]
        s_out = kwargs["output_path"]
        s_txt = kwargs["source_chunk"]
        if kind == "subchunk_initial":
            # Return text matching numbers for subchunk 2, but missing '10' for subchunk 1?
            # Actually if it's missing '10', initial fails unless validate is mocked or it's a split-number case.
            zh = "第一部分中文内容，包含数值 10 和 20% 产率。" if "10" in s_txt else "第二部分中文内容，包含数值 30 和 40% 产率。"
            wo._atomic_write_text(s_out, zh + "\n")
            return {
                "valid": True,
                "record": {"remote_job_state": "completed", "model_id": kwargs["candidate"]["model_id"]},
                "candidate_text": zh,
                "usage": {},
            }
        if kind == "subchunk_postmerge_repair":
            calls["postmerge"] += 1
            zh = "第一部分修复后中文内容，包含数值 10 和 20% 产率。"
            wo._atomic_write_text(s_out, zh + "\n")
            return {
                "valid": True,
                "record": {"remote_job_state": "completed", "model_id": kwargs["candidate"]["model_id"]},
                "candidate_text": zh,
                "usage": {},
            }
        raise AssertionError(f"Unexpected attempt_kind: {kind}")

    # Simulate full_val failing first (e.g. from an earlier un-repaired subchunk), triggering postmerge repair
    orig_validate = wo.validate_translation_chunk
    val_calls = {"n": 0}

    class FakeVal:
        def __init__(self, ok: bool, missing=None):
            self.is_valid = ok
            self.reason_code = "PASS" if ok else "NUMERIC_MISMATCH"
            self.summary = "PASS" if ok else "missing 10"
            self.missing_numbers = missing or {}
            self.extra_numbers = {}
            self.doi_mismatches = {}
            self.identifier_mismatches = []

        def format_repair_instructions(self) -> str:
            return "Restore missing numbers."

    def fake_validate(src, zh):
        val_calls["n"] += 1
        # 1st call: full_val -> fail (triggers postmerge)
        # 2nd call: s_val for sub_01 -> has missing={'10': 1}
        # 3rd call: c_val for sub_01 postmerge -> pass (0 diff)
        # 4th call: s_val for sub_02 -> pass
        # 5th call: full_val after postmerge -> pass
        if val_calls["n"] in (1, 2):
            return FakeVal(False, {"10": 1})
        return FakeVal(True)

    with (
        patch.object(wo, "_execute_translation_attempt", side_effect=fake_exec),
        patch.object(wo, "validate_translation_chunk", side_effect=fake_validate),
    ):
        res = wo._recover_chunk_fine_grained(
            project_root=str(tmp_path),
            asset_name="body",
            chunk_id="body_0001_test",
            source_chunk=source_chunk,
            input_sha=input_sha,
            output_path=out_path,
            diagnostics_root=diag_root,
            ordered_candidates=[{"model_id": "iceman-contributor-free"}],
            slot_scope="test",
            catalog_source="live",
            allow_over_limit=False,
            timeout_seconds=60,
            attempt_history=[],
            repair_count=0,
        )
    assert calls["postmerge"] == 1
    assert res is not None
    assert res["state"] == "complete"
    assert "修复后中文内容" in out_path.read_text(encoding="utf-8")


def test_cached_chunk_restores_lingering_l1_placeholders(tmp_path: Path) -> None:
    """Cached chunks containing raw ⟦P01⟧ placeholders must be restored before reuse."""
    source_chunk = "See doi.org/10.1002/anie.7616531 for details on this reaction."
    _, manifest = protect_high_risk_identifiers(source_chunk, chunk_id="body_0001_test")
    assert manifest.items
    placeholder_tok = manifest.items[0].placeholder_id

    input_sha = wo._sha256_bytes(source_chunk.encode("utf-8"))
    chunk_id = f"body_0001_{input_sha[:10]}"
    out_dir = tmp_path / "sections"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{chunk_id}.zh.md"
    broken_cached = f"详见 doi.org/{placeholder_tok} 中的反应细节。\n"
    out_path.write_text(broken_cached, encoding="utf-8")
    prev_records = [{
        "chunk_id": chunk_id,
        "input_sha256": input_sha,
        "output_sha256": wo._sha256_bytes(broken_cached.encode("utf-8")),
        "state": "complete",
        "model_id": "longcat-2.5-free",
    }]

    merged, records = wo._translate_text_asset(
        project_root=str(tmp_path),
        asset_name="body",
        source_text=source_chunk,
        output_dir=out_dir,
        model_candidates=[{"model_id": "iceman-contributor-free"}],
        catalog_source="live",
        allow_over_limit=False,
        timeout_seconds=60,
        previous_records=prev_records,
    )
    assert placeholder_tok not in merged
    assert "10.1002/anie.7616531" in merged
    assert "10.1002/anie.7616531" in out_path.read_text(encoding="utf-8")
    assert records[0]["output_sha256"] == wo._sha256_bytes(out_path.read_bytes())


def test_bypassed_references_are_classified_and_preserved() -> None:
    """document_ir bypasses References during chunking; pipeline re-attaches them in original form."""
    source_text = (
        "Introduction\n\nThis battery shows high capacity.\n\n"
        "References\n\n1. B. Guo, H. Ruan, \"LFP\", Sci. Rep. 3 (2013): 2788. 10.1038/srep02788"
    )
    blocks = classify_and_build_ir(source_text)
    _, bypassed = partition_for_chunking(blocks)
    ref_blocks = [b.content.strip() for b in bypassed if b.block_type == BlockType.REFERENCES and b.content.strip()]
    assert ref_blocks
    assert "B. Guo" in "\n\n".join(ref_blocks)
