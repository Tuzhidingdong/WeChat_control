"""Targeted verification suite for P0-1, P0-2, and P1 cross-run translation reliability fixes.

Strictly isolated in pytest tmp_path with mocked Workers and synthetic fitz PDFs.
Does not touch production caches, BATs, or live models.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import patch

import fitz

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import scripts.translation_context as tc
import scripts.worker_orchestrator as wo
from scripts.pdf_vision_fallback import (
    locate_and_render_pdf_region,
    recover_subchunk_via_pdf_vision,
    verify_vision_transcription_completeness,
)
from scripts.translation_validator import validate_translation_chunk


def _make_pdf(pdf_path: Path, pages_text: list[str]) -> None:
    doc = fitz.open()
    for text in pages_text:
        page = doc.new_page(width=595, height=842)
        page.insert_text((50, 80), text, fontsize=11)
    doc.save(str(pdf_path))
    doc.close()


def _make_three_chunk_source() -> str:
    p1 = (
        "Introduction to electrocatalysis using Single-Atom Catalyst (SAC) Fe-N4 sites "
        "achieving 91.2% selectivity at 298 K. "
    ) * 45
    p2 = (
        "Experimental section describing CO2 reduction in 0.5 M KHCO3 electrolyte "
        "at -0.75 V vs RHE for 12 h. "
    ) * 45
    p3 = (
        "Results showing turnover frequency of 1450 h-1 and Faradaic efficiency of 94.8% "
        "for Single-Atom Catalyst (SAC) stability over 100 h. "
    ) * 45
    return f"{p1.strip()}\n\n{p2.strip()}\n\n{p3.strip()}"


def _make_bundle(base_dir: Path, source_text: str) -> tuple[Path, Path, Path, dict]:
    paper_dir = base_dir / "paper"
    extracted_dir = paper_dir / "pdf_extracted_v5"
    translation_dir = paper_dir / "translation"
    sections_dir = translation_dir / "sections"
    extracted_dir.mkdir(parents=True, exist_ok=True)
    sections_dir.mkdir(parents=True, exist_ok=True)
    (extracted_dir / "full_text_extracted.md").write_text(source_text, encoding="utf-8")
    bundle = {
        "doi": "10.1000/test.2026",
        "title": "Test SAC Paper",
        "journal": "Test Journal",
        "abstract": "We study Single-Atom Catalyst (SAC) performance.",
    }
    bundle_path = extracted_dir / "full_paper_bundle.json"
    bundle_path.write_text(json.dumps(bundle, ensure_ascii=False), encoding="utf-8")
    return paper_dir, translation_dir, sections_dir, bundle


def _mirror_translate(source_chunk: str, prefix: str = "中文译文") -> str:
    # Produce authentic Chinese prose preserving all numbers/units/acronyms so strict validator passes.
    if "91.2%" in source_chunk:
        sent = f"{prefix}：单原子催化剂（Single-Atom Catalyst, SAC）Fe-N4 位点在 298 K 下实现 91.2% 选择性。"
        return "\n\n".join([sent] * 45)
    if "0.5 M KHCO3" in source_chunk:
        sent = f"{prefix}：实验部分在 0.5 M KHCO3 电解液中于 -0.75 V（vs RHE）下进行 CO2 还原反应 12 h。"
        return "\n\n".join([sent] * 45)
    if "1450 h-1" in source_chunk:
        sent = f"{prefix}：结果表明单原子催化剂（Single-Atom Catalyst, SAC）的转换频率为 1450 h-1，法拉第效率达 94.8%，可稳定运行 100 h。"
        return "\n\n".join([sent] * 45)
    return f"{prefix}（Single-Atom Catalyst, SAC）：{source_chunk}"


def _install_fake_execute(calls: list[dict], *, session_mode: str = "continued", chunk2_alt_prefix: str = "重译中文"):
    counter = {"n": 0}
    active_sid = {"val": None}

    def fake_execute(**kwargs):
        counter["n"] += 1
        cid = kwargs["chunk_id"]
        model_id = kwargs["candidate"]["model_id"]
        req_sid = kwargs.get("session_id")
        out_path: Path = kwargs["output_path"]
        out_path.parent.mkdir(parents=True, exist_ok=True)
        if session_mode == "isolated":
            actual_sid = f"ses_iso_{counter['n']}"
            continued = False
        else:
            actual_sid = req_sid or f"ses_chain_{counter['n']}"
            continued = bool(req_sid and actual_sid == req_sid)
        active_sid["val"] = actual_sid
        msg_id = f"msg_{counter['n']}"
        calls.append({
            "n": counter["n"],
            "chunk_id": cid,
            "model_id": model_id,
            "requested_session_id": req_sid,
            "actual_session_id": actual_sid,
            "session_continued": continued,
            "prompt": kwargs.get("prompt", ""),
        })
        pref = chunk2_alt_prefix if ("_0002_" in cid and counter["n"] > 3) else "中文译文"
        zh_text = _mirror_translate(kwargs["source_chunk"], prefix=pref)
        out_path.write_text(zh_text + "\n", encoding="utf-8")
        out_sha = wo._sha256_bytes((zh_text + "\n").encode("utf-8"))
        return {
            "valid": True,
            "remote_state": "completed",
            "candidate_text": zh_text,
            "validation": validate_translation_chunk(kwargs["source_chunk"], zh_text),
            "record": {
                "chunk_id": cid,
                "input_sha256": kwargs["source_input_sha"],
                "output_sha256": out_sha,
                "output_path": str(out_path),
                "model_id": model_id,
                "job_id": f"cli-stub-{counter['n']}",
                "session_id": actual_sid,
                "requested_session_id": req_sid,
                "session_continued": continued,
                "session_mismatch": False,
                "last_message_id": msg_id,
                "attempt": kwargs["attempt_index"],
                "attempt_kind": kwargs["attempt_kind"],
                "repair_round": kwargs["repair_round"],
                "state": "complete",
                "remote_job_state": "completed",
                "artifact_state": "ARTIFACT_READY_CONFIRMED",
                "usage": {"input_tokens": 10, "output_tokens": 10},
            },
        }

    return fake_execute


# ---------------------------------------------------------------------------
# P0-1: Context identity & Session conversation chain tests
# ---------------------------------------------------------------------------
def test_p0_1_downstream_evolution_and_no_duplicate_context_updates(tmp_path: Path):
    source_text = _make_three_chunk_source()
    _, translation_dir, sections_dir, bundle = _make_bundle(tmp_path, source_text)
    chunks = wo._split_translation_chunks(source_text)
    assert len(chunks) == 3

    ctx1 = tc.init_or_load_translation_context(translation_dir, bundle, source_text)
    calls1: list[dict] = []
    cands = [{"model_id": "free-model-a", "context_tokens": 131072}]
    with patch("scripts.worker_orchestrator._execute_translation_attempt", side_effect=_install_fake_execute(calls1, session_mode="continued")):
        _, recs1 = wo._translate_text_asset(
            project_root=str(tmp_path),
            asset_name="body",
            source_text=source_text,
            output_dir=sections_dir,
            model_candidates=cands,
            catalog_source="test",
            allow_over_limit=False,
            timeout_seconds=60,
            context_translation_enabled=True,
            translation_dir=translation_dir,
            paper_context=ctx1,
        )
    assert len(calls1) == 3
    assert calls1[1]["requested_session_id"] == calls1[0]["actual_session_id"]
    assert calls1[2]["requested_session_id"] == calls1[1]["actual_session_id"]
    ctx_ver_after_run1 = tc.init_or_load_translation_context(translation_dir, bundle, source_text)["context_version"]
    hist_len_after_run1 = len(tc.init_or_load_translation_context(translation_dir, bundle, source_text)["session_state"]["session_history"])

    # Simulate downstream chunk 3 adding extra glossary & materials AFTER chunks 1-2 finished
    live_ctx = tc.init_or_load_translation_context(translation_dir, bundle, source_text)
    tc.merge_glossary_entry(
        live_ctx,
        source_term="turnover frequency",
        abbreviation="TOF",
        target_term="转换频率",
        trust_level=tc.TRUST_VALIDATED,
        evidence="TOF in chunk 3",
        introduced_chunk=recs1[2]["chunk_id"],
    )
    tc.save_translation_context(translation_dir, live_ctx)

    # Fresh reload from disk (new execution context)
    reloaded_ctx = tc.init_or_load_translation_context(translation_dir, bundle, source_text)
    calls2: list[dict] = []
    snap_count_before = len(list((translation_dir / "context_snapshots").glob("*.pre_context.json")))
    with patch("scripts.worker_orchestrator._execute_translation_attempt", side_effect=_install_fake_execute(calls2, session_mode="continued")):
        _, recs2 = wo._translate_text_asset(
            project_root=str(tmp_path),
            asset_name="body",
            source_text=source_text,
            output_dir=sections_dir,
            model_candidates=cands,
            catalog_source="test",
            allow_over_limit=False,
            timeout_seconds=60,
            previous_records=recs1,
            context_translation_enabled=True,
            translation_dir=translation_dir,
            paper_context=reloaded_ctx,
        )
    assert len(calls2) == 0
    assert [r["chunk_id"] for r in recs2] == [r["chunk_id"] for r in recs1]
    assert len(list((translation_dir / "context_snapshots").glob("*.pre_context.json"))) == snap_count_before
    final_ctx = tc.init_or_load_translation_context(translation_dir, bundle, source_text)
    assert final_ctx["context_version"] == ctx_ver_after_run1
    assert len(final_ctx["session_state"]["session_history"]) == hist_len_after_run1


def test_p0_1_same_session_upstream_change_invalidates_downstream_even_without_glossary_change(tmp_path: Path):
    source_text = _make_three_chunk_source()
    _, translation_dir, sections_dir, bundle = _make_bundle(tmp_path, source_text)
    ctx1 = tc.init_or_load_translation_context(translation_dir, bundle, source_text)
    cands = [{"model_id": "free-model-a", "context_tokens": 131072}]
    calls1: list[dict] = []
    with patch("scripts.worker_orchestrator._execute_translation_attempt", side_effect=_install_fake_execute(calls1, session_mode="continued")):
        _, recs1 = wo._translate_text_asset(
            project_root=str(tmp_path),
            asset_name="body",
            source_text=source_text,
            output_dir=sections_dir,
            model_candidates=cands,
            catalog_source="test",
            allow_over_limit=False,
            timeout_seconds=60,
            context_translation_enabled=True,
            translation_dir=translation_dir,
            paper_context=ctx1,
        )
    assert recs1[2]["session_continued"] is True

    # Force re-translation of chunk_2 ONLY, changing chunk_2 output while glossary stays untouched.
    # Chunk_3 inherited chunk_2's session conversation history -> chunk_3 MUST be invalidated and re-translated!
    reloaded_ctx = tc.init_or_load_translation_context(translation_dir, bundle, source_text)
    calls2: list[dict] = []
    with patch("scripts.worker_orchestrator._execute_translation_attempt", side_effect=_install_fake_execute(calls2, session_mode="continued")):
        _, recs2 = wo._translate_text_asset(
            project_root=str(tmp_path),
            asset_name="body",
            source_text=source_text,
            output_dir=sections_dir,
            model_candidates=cands,
            catalog_source="test",
            allow_over_limit=False,
            timeout_seconds=60,
            previous_records=recs1,
            forced_chunk_ids={recs1[1]["chunk_id"]},
            context_translation_enabled=True,
            translation_dir=translation_dir,
            paper_context=reloaded_ctx,
        )
    called_cids = [c["chunk_id"] for c in calls2]
    assert recs1[0]["chunk_id"] not in called_cids  # chunk_1 reused
    assert recs1[1]["chunk_id"] in called_cids      # chunk_2 forced
    assert recs1[2]["chunk_id"] in called_cids      # chunk_3 invalidated due to session chain!
    assert recs2[2]["session_id"] != recs1[2]["session_id"]


def test_p0_1_isolated_session_unaffected_downstream_reused_and_request_fp_check(tmp_path: Path):
    source_text = _make_three_chunk_source()
    _, translation_dir, sections_dir, bundle = _make_bundle(tmp_path, source_text)
    ctx1 = tc.init_or_load_translation_context(translation_dir, bundle, source_text)
    cands = [{"model_id": "free-model-a", "context_tokens": 131072}]
    calls1: list[dict] = []
    with patch("scripts.worker_orchestrator._execute_translation_attempt", side_effect=_install_fake_execute(calls1, session_mode="isolated")):
        _, recs1 = wo._translate_text_asset(
            project_root=str(tmp_path),
            asset_name="body",
            source_text=source_text,
            output_dir=sections_dir,
            model_candidates=cands,
            catalog_source="test",
            allow_over_limit=False,
            timeout_seconds=60,
            context_translation_enabled=True,
            translation_dir=translation_dir,
            paper_context=ctx1,
        )
    assert all(r["session_chain_mode"] == "isolated_new_session" for r in recs1)
    assert all(r.get("request_fingerprint") for r in recs1)

    # Re-translate chunk_2 in isolated mode with identical prefix_ctx contribution -> chunk_1 & chunk_3 reuse!
    reloaded_ctx = tc.init_or_load_translation_context(translation_dir, bundle, source_text)
    calls2: list[dict] = []
    with patch("scripts.worker_orchestrator._execute_translation_attempt", side_effect=_install_fake_execute(calls2, session_mode="isolated", chunk2_alt_prefix="中文译文")):
        wo._translate_text_asset(
            project_root=str(tmp_path),
            asset_name="body",
            source_text=source_text,
            output_dir=sections_dir,
            model_candidates=cands,
            catalog_source="test",
            allow_over_limit=False,
            timeout_seconds=60,
            previous_records=recs1,
            forced_chunk_ids={recs1[1]["chunk_id"]},
            context_translation_enabled=True,
            translation_dir=translation_dir,
            paper_context=reloaded_ctx,
        )
    assert [c["chunk_id"] for c in calls2] == [recs1[1]["chunk_id"]]

    # Model identity removed from authorized list invalidates new-version cache (which has request_fingerprint),
    # whereas legacy record without request_fingerprint stays compatible when prompt_version matches.
    calls3: list[dict] = []
    new_cands = [{"model_id": "free-model-b", "context_tokens": 131072}]
    with patch("scripts.worker_orchestrator._execute_translation_attempt", side_effect=_install_fake_execute(calls3, session_mode="isolated")):
        wo._translate_text_asset(
            project_root=str(tmp_path),
            asset_name="body",
            source_text=source_text,
            output_dir=sections_dir,
            model_candidates=new_cands,
            catalog_source="test",
            allow_over_limit=False,
            timeout_seconds=60,
            previous_records=recs1,
            context_translation_enabled=True,
            translation_dir=translation_dir,
            paper_context=tc.init_or_load_translation_context(translation_dir, bundle, source_text),
        )
    assert len(calls3) == 3

    # Legacy compatibility: strip request_fingerprint & session_chain_sha256 from recs1 -> old model still accepted!
    legacy_recs = []
    for r in recs1:
        lr = dict(r)
        lr.pop("request_fingerprint", None)
        lr.pop("session_chain_sha256", None)
        lr.pop("session_chain_mode", None)
        legacy_recs.append(lr)
    # Re-sync manifest on disk to legacy_recs and restore recs1 outputs
    calls4: list[dict] = []
    (sections_dir / "chunks_manifest.json").write_text(
        json.dumps({"schema_version": 1, "asset_name": "body", "prompt_version": wo.TRANSLATION_PROMPT_VERSION, "chunks": legacy_recs}),
        encoding="utf-8",
    )
    with patch("scripts.worker_orchestrator._execute_translation_attempt", side_effect=_install_fake_execute(calls4, session_mode="isolated")):
        # Note: after calls3 ran, sections files have calls3 output_sha256 unless restored; test compatibility directly via verify_chunk_context_compatibility
        ok_legacy, rsn_legacy = tc.verify_chunk_context_compatibility(
            translation_dir=translation_dir,
            chunk_id=legacy_recs[0]["chunk_id"],
            source_chunk=wo._split_translation_chunks(source_text)[0],
            old_record=legacy_recs[0],
            live_context=tc.init_or_load_translation_context(translation_dir, bundle, source_text),
            prefix_ctx=tc.build_initial_prefix_context(tc.init_or_load_translation_context(translation_dir, bundle, source_text), Path(legacy_recs[0]["pre_context_snapshot"])),
            active_session_chains={},
            upstream_retranslated_chunk_ids=set(),
            current_prompt_version=wo.TRANSLATION_PROMPT_VERSION,
            authorized_model_ids={"free-model-b"},
        )
    assert ok_legacy is True and rsn_legacy == "EXACT_PREFIX_MATCH"


# ---------------------------------------------------------------------------
# P0-2: Validation source persistence, Mode A/B, and output-hash fallacy block
# ---------------------------------------------------------------------------
def _make_corrupted_subchunk_fixture(tmp_path: Path):
    clean_p1 = ("Catalyst A2B3 achieved 95.0% yield at 80 °C in 0.5 M Na2SO4 electrolyte. " * 18).strip()
    # Corrupted p2 has garbled duplicate numbers causing raw source_chunk validation to fail against clean translation
    garbled_p2 = (
        "Electrochemical impedance showed Rct = 12.5 ohm and Zn(H2O)4.34(SO4)0.23 stability for 1000 h.\n"
        "E l e c t r o 12.5 99.9 88.8 R c t\n"
        + ("Additional clean measurements confirmed 4.34 coordination number and 0.23 sulfate ratio. " * 13).strip()
    )
    source_chunk = f"{clean_p1}\n\n{garbled_p2}"
    input_sha = wo._sha256_bytes(source_chunk.encode("utf-8"))
    sub_chunks = wo._split_chunk_semantically(source_chunk, max_chars=1800)
    assert len(sub_chunks) == 2

    paper_dir, translation_dir, sections_dir, bundle = _make_bundle(tmp_path, source_chunk)
    pdf_path = paper_dir / "paper.pdf"
    clean_p2_vis = (
        "Electrochemical impedance showed Rct = 12.5 ohm and Zn(H2O)4.34(SO4)0.23 stability for 1000 h. "
        + ("Additional clean measurements confirmed 4.34 coordination number and 0.23 sulfate ratio. " * 13).strip()
    )
    _make_pdf(pdf_path, [clean_p1, clean_p2_vis])
    return paper_dir, translation_dir, sections_dir, bundle, pdf_path, source_chunk, input_sha, sub_chunks, clean_p1, clean_p2_vis


def test_p0_2_first_gen_persistence_mode_a_mode_b_and_incomplete_reject(tmp_path: Path):
    _, translation_dir, sections_dir, bundle, pdf_path, source_chunk, input_sha, sub_chunks, clean_p1, clean_p2_vis = _make_corrupted_subchunk_fixture(tmp_path)
    diag_root = translation_dir / "diagnostics"
    chunk_id = f"body_0001_{input_sha[:10]}"
    out_path = sections_dir / f"{chunk_id}.zh.md"

    zh_p1 = ("催化剂 A2B3 在 0.5 M Na2SO4 电解液中于 80 °C 下实现了 95.0% 的产率。" * 18).strip()
    zh_p2 = (
        "电化学阻抗显示 Rct = 12.5 欧姆，Zn(H2O)4.34(SO4)0.23 稳定循环 1000 h。"
        + ("进一步的干净测试证实了 4.34 的配位数与 0.23 的硫酸根比例。" * 13).strip()
    )

    def fake_sub_exec(**kwargs):
        out = kwargs["output_path"]
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(zh_p1 + "\n", encoding="utf-8")
        return {"valid": True, "remote_state": "completed", "candidate_text": zh_p1, "validation": None}

    def fake_vision(**kwargs):
        return {
            "sub_id": kwargs["sub_id"],
            "schema_version": 2,
            "recovery_mode": "PDF_VISION_FALLBACK",
            "original_pymupdf_sha256": wo._sha256_bytes(sub_chunks[1].encode("utf-8")),
            "visual_source_transcription": clean_p2_vis,
            "visual_source_sha256": wo._sha256_bytes(clean_p2_vis.encode("utf-8")),
            "visual_translation_zh": zh_p2,
            "page_numbers": [2],
            "region": {"page_number": 2, "filtered_headers": []},
            "model_id": "hy4-flash-free",
        }

    # Write vision_recovery.json as if recover_subchunk_via_pdf_vision succeeded
    sub_dir = diag_root / chunk_id / "subchunks"
    sub_dir.mkdir(parents=True, exist_ok=True)
    sub2_sha = wo._sha256_bytes(sub_chunks[1].encode("utf-8"))
    sub2_id = f"{chunk_id}__sub_02_{sub2_sha[:8]}"
    ev_data = fake_vision(sub_id=sub2_id)
    (sub_dir / f"{sub2_id}.vision_recovery.json").write_text(json.dumps(ev_data, ensure_ascii=False), encoding="utf-8")

    with patch("scripts.worker_orchestrator._execute_translation_attempt", side_effect=fake_sub_exec):
        rec = wo._recover_chunk_fine_grained(
            project_root=str(tmp_path),
            asset_name="body",
            chunk_id=chunk_id,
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
    assert rec["validation_source_mode"] == "subchunk_vision_composite"
    assert rec["validation_source_provenance"] == "first_generation"
    assert Path(rec["validation_source_path"]).is_file()
    assert len(rec["subchunk_sources"]) == 2
    assert rec["subchunk_sources"][1]["page_numbers"] == [2]

    # Confirm raw corrupted source_chunk STILL fails strict validator against merged translation!
    merged_zh = out_path.read_text(encoding="utf-8")
    assert not validate_translation_chunk(source_chunk, merged_zh).is_valid

    # Mode A: Re-entry resolves persisted validation_source & proves historical equivalence
    info_a = wo._resolve_chunk_validation_source(
        source_chunk=source_chunk,
        input_sha=input_sha,
        old_record=rec,
        chunk_diag_dir=diag_root / chunk_id,
        chunk_id=chunk_id,
    )
    assert info_a["usable"] is True
    assert info_a["provenance"] == "historical_equivalence_verified"
    assert validate_translation_chunk(info_a["source_text"], merged_zh).is_valid

    # Mode B: Strip validation_source_sha256 & validation_source.md to simulate legacy cache
    legacy_rec = dict(rec)
    legacy_rec.pop("validation_source_sha256", None)
    legacy_rec.pop("validation_source_path", None)
    Path(rec["validation_source_path"]).unlink()
    sp = json.loads((diag_root / chunk_id / "subchunks_progress.json").read_text(encoding="utf-8"))
    sp.pop("validation_source_sha256", None)
    sp.pop("validation_source_path", None)
    (diag_root / chunk_id / "subchunks_progress.json").write_text(json.dumps(sp), encoding="utf-8")

    info_b = wo._resolve_chunk_validation_source(
        source_chunk=source_chunk,
        input_sha=input_sha,
        old_record=legacy_rec,
        chunk_diag_dir=diag_root / chunk_id,
        chunk_id=chunk_id,
    )
    assert info_b["usable"] is True
    assert info_b["provenance"] == "legacy_rebuilt_and_reverified"
    assert info_b["provenance"] != "historical_equivalence_verified"
    assert validate_translation_chunk(info_b["source_text"], merged_zh).is_valid

    # Counter-example B3: output_sha256 matches joined subchunk translations EXACTLY,
    # YET source reconstruction is incomplete (missing vision evidence) -> MUST REJECT reuse!
    sub_joined = "\n\n".join([zh_p1, zh_p2]).strip() + "\n"
    assert wo._sha256_bytes(sub_joined.encode("utf-8")) == legacy_rec["output_sha256"]
    (sub_dir / f"{sub2_id}.vision_recovery.json").unlink()
    info_bad = wo._resolve_chunk_validation_source(
        source_chunk=source_chunk,
        input_sha=input_sha,
        old_record=legacy_rec,
        chunk_diag_dir=diag_root / chunk_id,
        chunk_id=chunk_id,
    )
    assert info_bad["usable"] is False
    assert info_bad["reason"] == "MISSING_VISION_EVIDENCE_FILE"


# ---------------------------------------------------------------------------
# P1: Vision completeness, header exclusion, crop fallback & numeric strictness
# ---------------------------------------------------------------------------
def test_p1_completeness_headers_short_crop_and_numeric_strictness(tmp_path: Path):
    full_sub = (
        "([Zn\n(H2 O)4.34 (SO4 )0.23 (o CQDs)0.53 ], Figure 2b ). This shift is due to strong electrostatic interaction "
        "between Zn2 + and oxygen-containing functional groups (−COO−) on o-CQDs [22].\n"
        "4 of 14\nAdvanced Functional Materials, 2026\n## --- Page 5 ---\n"
        "According to the Eigen-Tamm ion-association model, CIPs decrease (Figure 2c) and Zn4(OH)6SO4·xH2O is suppressed [23]. "
        "This agrees with the MD calculation (Figure 2b) showing 17.8 kJ mol-1 barrier."
    )
    # 1. Missing opening sentence (ratio ~0.643, like 994/1546 in production) -> MUST REJECT!
    missing_start = (
        "due to strong electrostatic interaction between Zn2+ and oxygen-containing functional groups (-COO-) on o-CQDs [22]. "
        "According to the Eigen-Tamm ion-association model, CIPs decrease (Figure 2c) and Zn4(OH)6SO4·xH2O is suppressed [23]. "
        "This agrees with the MD calculation (Figure 2b) showing 17.8 kJ mol-1 barrier."
    )
    ok1, rep1 = verify_vision_transcription_completeness(full_sub, missing_start, min_len_ratio=0.45)
    assert not ok1 and rep1["start_covered"] is False

    # 2. Missing ending clause -> MUST REJECT!
    missing_end = (
        "([Zn(H2O)4.34(SO4)0.23(o-CQDs)0.53], Figure 2b). This shift is due to strong electrostatic interaction "
        "between Zn2+ and oxygen-containing functional groups (-COO-) on o-CQDs [22]. "
        "According to the Eigen-Tamm ion-association model, CIPs decrease (Figure 2c)."
    )
    ok2, rep2 = verify_vision_transcription_completeness(full_sub, missing_end, min_len_ratio=0.45)
    assert not ok2 and rep2["end_covered"] is False

    # 3. Missing middle page in multipage check -> MUST REJECT!
    page_regs = [
        {"page_number": 4, "anchors": ["due to strong electrostatic interaction"]},
        {"page_number": 5, "anchors": ["According to the Eigen-Tamm ion-association model"]},
        {"page_number": 6, "anchors": ["This agrees with the MD calculation"]},
    ]
    ok3, rep3 = verify_vision_transcription_completeness(
        full_sub,
        "([Zn(H2O)4.34(SO4)0.23(o-CQDs)0.53], Figure 2b). This shift is due to strong electrostatic interaction. This agrees with the MD calculation (Figure 2b) showing 17.8 kJ mol-1 barrier.",
        page_regions=page_regs,
        page_src_parts=[
            "([Zn(H2O)4.34(SO4)0.23(o-CQDs)0.53], Figure 2b). This shift is due to strong electrostatic interaction.",
            "This agrees with the MD calculation (Figure 2b) showing 17.8 kJ mol-1 barrier.",
        ],
    )
    assert not ok3 and rep3["per_page_covered"] is False

    # 4. Header-only text does not count as body coverage
    ok4, rep4 = verify_vision_transcription_completeness(
        full_sub,
        "4 of 14\nAdvanced Functional Materials, 2026\n4 of 14\nAdvanced Functional Materials, 2026",
        filtered_headers=["Advanced Functional Materials, 2026"],
    )
    assert not ok4

    # 5. Formatting differences (H2 O vs H2O / subscript / soft hyphen) pass, while real numeric diff (4.35) fails!
    clean_complete = (
        "([Zn(H₂O)4.34(SO₄)0.23(o-CQDs)0.53], Figure 2b). This shift is due to strong electrostatic interaction "
        "between Zn²⁺ and oxygen-containing functional groups (−COO⁻) on o-CQDs [22]. "
        "According to the Eigen-Tamm ion-association model, CIPs decrease (Figure 2c) and Zn4(OH)6SO4·xH2O is suppressed [23]. "
        "This agrees with the MD calculation (Figure 2b) showing 17.8 kJ mol-1 barrier."
    )
    ok5, rep5 = verify_vision_transcription_completeness(full_sub, clean_complete, min_len_ratio=0.45)
    assert ok5 and rep5["start_covered"] and rep5["end_covered"]

    bad_num = clean_complete.replace("4.34", "4.35")
    ok6, rep6 = verify_vision_transcription_completeness(full_sub, bad_num, min_len_ratio=0.45)
    assert not ok6 and rep6["start_covered"] is False


# ---------------------------------------------------------------------------
# E2E: Cross-run disk persistence & brand-new recovery instance reload
# ---------------------------------------------------------------------------
def test_e2e_cross_run_disk_persistence_and_fresh_recovery_instance(tmp_path: Path):
    source_text = _make_three_chunk_source()
    _, translation_dir, sections_dir, bundle = _make_bundle(tmp_path, source_text)
    cands = [{"model_id": "free-model-a", "context_tokens": 131072}]

    # Run 1: Persist manifest, context snapshots, session state, validation_source & subchunk records
    ctx_run1 = tc.init_or_load_translation_context(translation_dir, bundle, source_text)
    calls_run1: list[dict] = []
    with patch("scripts.worker_orchestrator._execute_translation_attempt", side_effect=_install_fake_execute(calls_run1, session_mode="continued")):
        translated_run1, recs_run1 = wo._translate_text_asset(
            project_root=str(tmp_path),
            asset_name="body",
            source_text=source_text,
            output_dir=sections_dir,
            model_candidates=cands,
            catalog_source="test",
            allow_over_limit=False,
            timeout_seconds=60,
            context_translation_enabled=True,
            translation_dir=translation_dir,
            paper_context=ctx_run1,
        )
    assert len(calls_run1) == 3
    assert (sections_dir / "chunks_manifest.json").is_file()
    assert (translation_dir / "translation_context.json").is_file()

    # Discard ALL Run 1 in-memory objects
    del ctx_run1, recs_run1

    # Run 2: Brand-new recovery instance loading SOLELY from disk
    ctx_run2 = tc.init_or_load_translation_context(translation_dir, bundle, source_text)
    calls_run2: list[dict] = []
    with patch("scripts.worker_orchestrator._execute_translation_attempt", side_effect=_install_fake_execute(calls_run2, session_mode="continued")):
        translated_run2, recs_run2 = wo._translate_text_asset(
            project_root=str(tmp_path),
            asset_name="body",
            source_text=source_text,
            output_dir=sections_dir,
            model_candidates=cands,
            catalog_source="test",
            allow_over_limit=False,
            timeout_seconds=60,
            previous_records=None,  # Must reload solely from chunks_manifest.json on disk!
            context_translation_enabled=True,
            translation_dir=translation_dir,
            paper_context=ctx_run2,
        )
    assert len(calls_run2) == 0
    assert translated_run2 == translated_run1
    assert len(recs_run2) == 3

    # Verify E2E disk-reload rejection of incomplete 0.643 v1 vision recovery cache
    inc_dir = tmp_path / "incomplete_v1"
    _, inc_trans_dir, inc_sec_dir, inc_bundle = _make_bundle(inc_dir, source_text)
    inc_sub_src = (
        "([Zn\n(H2 O)4.34 (SO4 )0.23 (o CQDs)0.53 ], Figure 2b ). This shift is due to strong electrostatic interaction "
        "between Zn2 + and oxygen-containing functional groups (−COO−) on o-CQDs [22].\n"
        "According to the Eigen-Tamm ion-association model, CIPs decrease (Figure 2c)."
    )
    inc_sub_sha = wo._sha256_bytes(inc_sub_src.encode("utf-8"))
    inc_diag_sub = inc_trans_dir / "diagnostics" / "body_0001_test" / "subchunks"
    inc_diag_sub.mkdir(parents=True, exist_ok=True)
    inc_vis_src = (
        "due to strong electrostatic interaction between Zn2+ and oxygen-containing functional groups (-COO-) on o-CQDs [22]. "
        "According to the Eigen-Tamm ion-association model, CIPs decrease (Figure 2c)."
    )
    (inc_diag_sub / f"body_0001_test__sub_01_{inc_sub_sha[:8]}.vision_recovery.json").write_text(
        json.dumps({
            "schema_version": 1,
            "sub_id": f"body_0001_test__sub_01_{inc_sub_sha[:8]}",
            "original_pymupdf_sha256": inc_sub_sha,
            "visual_source_transcription": inc_vis_src,
            "visual_source_sha256": wo._sha256_bytes(inc_vis_src.encode("utf-8")),
            "visual_translation_zh": "由于静电相互作用，CIPs 减少（图 2c）。",
            "model_id": "hy4-flash-free",
        }),
        encoding="utf-8",
    )
    ok_inc, rep_inc = verify_vision_transcription_completeness(inc_sub_src, inc_vis_src, min_len_ratio=0.45)
    assert ok_inc is False and rep_inc["start_covered"] is False
