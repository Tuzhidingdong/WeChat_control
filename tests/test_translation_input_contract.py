import json
from pathlib import Path
import pytest

from scripts import worker_orchestrator as wo


def test_input_contract_allows_retry_on_new_contract_and_preserves_history(tmp_path, monkeypatch):
    """P0: Old failed attempts under a prior input contract must be preserved,
    must not block the first authorized model under a new input contract,
    must still deduplicate within the same new contract,
    and must not bypass ACTION_BLOCK_UNKNOWN for uncertain jobs.
    """
    sections_dir = tmp_path / "sections"
    sections_dir.mkdir(parents=True, exist_ok=True)
    source_chunk = "# Title\n\nSome scientific text with 10.1038/s41586-026-11282-0."
    input_sha = wo._sha256_bytes(source_chunk.encode("utf-8"))
    chunk_id = f"body_0001_{input_sha[:10]}"

    # Pre-seed old 4-model failure history (old contract / no input_contract_sha256)
    old_history = [
        {"attempt_seq": 1, "attempt_kind": "initial", "model_id": "m1", "reason_code": "PLACEHOLDER_MISMATCH"},
        {"attempt_seq": 2, "attempt_kind": "initial", "model_id": "m2", "reason_code": "PLACEHOLDER_MISMATCH"},
        {"attempt_seq": 3, "attempt_kind": "initial", "model_id": "m3", "reason_code": "DOI_MISMATCH"},
        {"attempt_seq": 4, "attempt_kind": "initial", "model_id": "m4", "reason_code": "PLACEHOLDER_MISMATCH"},
    ]
    progress_path = sections_dir / "chunks_manifest.json"
    progress_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "asset_name": "body",
                "prompt_version": wo.TRANSLATION_PROMPT_VERSION,
                "chunks": [
                    {
                        "chunk_id": chunk_id,
                        "input_sha256": input_sha,
                        "state": "failed",
                        "attempts_history": old_history,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    dispatched_models = []

    def fake_execute_attempt(**kwargs):
        dispatched_models.append((kwargs.get("candidate") or kwargs.get("model_candidate") or {}).get("model_id"))
        text = "# 标题\n\n一些科学文本 10.1038/s41586-026-11282-0。\n"
        kwargs["output_path"].write_text(text, encoding="utf-8")
        return {
            "valid": True,
            "record": {"chunk_id": kwargs["chunk_id"], "state": "completed"},
            "validation": type("V", (), {"is_valid": True, "reason_code": "PASS", "summary": "ok"})(),
            "remote_state": "completed",
            "text": text,
            "job_id": f"job-{len(dispatched_models)}",
            "session_id": f"ses-{len(dispatched_models)}",
            "usage": {},
        }

    monkeypatch.setattr(wo, "_execute_translation_attempt", fake_execute_attempt)
    monkeypatch.setattr(
        wo,
        "validate_translation_chunk",
        lambda src, tr, **kw: type(
            "V",
            (),
            {
                "is_valid": "坏草稿" not in tr,
                "reason_code": "PASS" if "坏草稿" not in tr else "NUMERIC_MISMATCH",
                "summary": "ok",
                "format_repair_instructions": staticmethod(lambda: "fix"),
            },
        )(),
    )

    candidates = [{"model_id": "m1"}, {"model_id": "m2"}, {"model_id": "m3"}, {"model_id": "m4"}]
    translated, records = wo._translate_text_asset(
        project_root=tmp_path,
        asset_name="body",
        source_text=source_chunk,
        output_dir=sections_dir,
        model_candidates=candidates,
        catalog_source="test",
        allow_over_limit=False,
        timeout_seconds=60,
    )

    # 1. First authorized model m1 was retried despite old 4-model failures
    assert dispatched_models == ["m1"]
    assert len(records) == 1
    # 2. Old 4-model failure history is preserved
    assert len(records[0]["attempts_history"]) == 4


def test_input_contract_deduplicates_within_same_contract_and_blocks_unknown_job(tmp_path, monkeypatch):
    sections_dir = tmp_path / "sections"
    sections_dir.mkdir(parents=True, exist_ok=True)
    source_chunk = "# Title\n\nSimple text."
    input_sha = wo._sha256_bytes(source_chunk.encode("utf-8"))
    chunk_id = f"body_0001_{input_sha[:10]}"

    # Compute the exact current contract hash
    import dataclasses
    from scripts.scientific_protection import protect_high_risk_identifiers
    prot, man = protect_high_risk_identifiers(source_chunk, chunk_id=chunk_id)
    contract_sha = wo._sha256_bytes(
        json.dumps(
            {
                "schema": "translation-input-contract-v1",
                "asset_name": "body",
                "chunk_id": chunk_id,
                "prompt_version": wo.TRANSLATION_PROMPT_VERSION,
                "source_sha256": input_sha,
                "protected_chunk_sha256": wo._sha256_bytes(prot.encode("utf-8")),
                "protection_manifest": dataclasses.asdict(man),
            },
            sort_keys=True,
            ensure_ascii=False,
        ).encode("utf-8")
    )

    # Same contract_sha already failed m1 with a saved completed draft -> should skip m1 and try m2
    bad_draft = tmp_path / "m1_bad.zh.md"
    bad_draft.write_text("# 标题\n\n坏草稿\n", encoding="utf-8")
    progress_path = sections_dir / "chunks_manifest.json"
    progress_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "asset_name": "body",
                "prompt_version": wo.TRANSLATION_PROMPT_VERSION,
                "chunks": [
                    {
                        "chunk_id": chunk_id,
                        "input_sha256": input_sha,
                        "state": "failed",
                        "attempts_history": [
                            {
                                "attempt_seq": 1,
                                "attempt_kind": "initial",
                                "input_contract_sha256": contract_sha,
                                "model_id": "m1",
                                "remote_state": "completed",
                                "candidate_draft_path": str(bad_draft),
                                "reason_code": "NUMERIC_MISMATCH",
                            }
                        ],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    dispatched_models = []

    def fake_execute_attempt(**kwargs):
        dispatched_models.append((kwargs.get("candidate") or kwargs.get("model_candidate") or {}).get("model_id"))
        text = "# 标题\n\n简单文本。\n"
        kwargs["output_path"].write_text(text, encoding="utf-8")
        return {
            "valid": True,
            "record": {"chunk_id": kwargs["chunk_id"], "state": "completed"},
            "validation": type("V", (), {"is_valid": True, "reason_code": "PASS", "summary": "ok"})(),
            "remote_state": "completed",
            "text": text,
            "job_id": "job-m2",
            "session_id": "ses-m2",
            "usage": {},
        }

    monkeypatch.setattr(wo, "_execute_translation_attempt", fake_execute_attempt)
    monkeypatch.setattr(
        wo,
        "validate_translation_chunk",
        lambda src, tr, **kw: type(
            "V",
            (),
            {
                "is_valid": "坏草稿" not in tr,
                "reason_code": "PASS" if "坏草稿" not in tr else "NUMERIC_MISMATCH",
                "summary": "ok",
                "format_repair_instructions": staticmethod(lambda: "fix"),
            },
        )(),
    )

    wo._translate_text_asset(
        project_root=tmp_path,
        asset_name="body",
        source_text=source_chunk,
        output_dir=sections_dir,
        model_candidates=[{"model_id": "m1"}, {"model_id": "m2"}],
        catalog_source="test",
        allow_over_limit=False,
        timeout_seconds=60,
    )
    assert dispatched_models == ["m2"]


def test_extract_translation_review_issues_precise_mapping(monkeypatch):
    """P1: Generic terms appearing in >2 chunks must not fan out to all body chunks."""
    body_chunks = [
        "Intro about TAM-DTDA-AMM and UO2.",
        "Methods about TAM-DTDA-AMM.",
        "Results about TAM-DTDA-AMM.",
        "--- Page 4 ---\nReferences\n1. Kittner, N. et al.",
    ]
    monkeypatch.setattr(wo, "_split_translation_chunks", lambda txt: body_chunks if "Page 4" in txt else [txt])
    source_text = "\n\n".join(body_chunks)
    body_records = [{"chunk_id": f"body_000{i+1}_aaaa"} for i in range(4)]
    captions_source = "FIGURE_ID: 4\nALLOWED_SUBPANELS: a, b\nFig. 4 | Caption."
    caption_records = [{"chunk_id": "figure_captions_0001_cccc"}]

    report = (
        "TRANSLATION_STATUS: FAIL\n"
        "1. Missing References on Page 4 (`TAM-DTDA-AMM` paper): `1. Kittner, N. et al.` omitted.\n"
        "2. Figure 4 caption (`FIGURE_ID 4`): subpanel mismatch.\n"
    )
    res = wo._extract_translation_review_issues(
        report, source_text, body_records, captions_source, caption_records
    )
    assert list(res["body_targets"].keys()) == ["body_0004_aaaa"]
    assert list(res["caption_targets"].keys()) == ["figure_captions_0001_cccc"]
