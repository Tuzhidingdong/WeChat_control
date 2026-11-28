import json
import os
from pathlib import Path
from unittest.mock import patch

import pytest

from scripts.pdf_vision_fallback import (
    _parse_provenance_review_response,
    review_semantic_unit_via_pdf_vision,
)
from scripts.provenance_gate import (
    PROVENANCE_GATE_ENV_VAR,
    build_paper_provenance_index,
    extract_non_han_fragments,
    is_provenance_gate_enabled,
    run_provenance_gate,
)
from scripts.translation_validator import (
    NORMALIZER_VERSION,
    validate_translation_chunk,
    validate_translation_chunk_v2,
)
from scripts.scientific_protection import protect_high_risk_identifiers


def test_feature_flag_default_off(monkeypatch):
    monkeypatch.delenv(PROVENANCE_GATE_ENV_VAR, raising=False)
    assert is_provenance_gate_enabled() is False
    monkeypatch.setenv(PROVENANCE_GATE_ENV_VAR, "0")
    assert is_provenance_gate_enabled() is False
    monkeypatch.setenv(PROVENANCE_GATE_ENV_VAR, "1")
    assert is_provenance_gate_enabled() is True


def test_extract_non_han_fragments_mixed_scientific_text():
    text = (
        "## --- 第 3 页 ---\n\n"
        "NCM235 正极材料（ZIF-8 和 Fe1-N4 衍生）在 1.90 V 下效率达到 32%，"
        "质荷比 m/z = 967.6506，速率为 95.2 μmol cm⁻² min⁻¹，ESI-MS 与 NMR 一致，"
        "堆积参数 𝑃 ≤ 1/3，电位为 -9.82。"
    )
    frags = extract_non_han_fragments(text)
    norms = [f.normalized for f in frags]
    for expected in [
        "NCM235",
        "ZIF-8",
        "Fe1-N4",
        "1.90",
        "V",
        "32%",
        "m/z",
        "967.6506",
        "95.2",
        "μmol",
        "cm⁻²",
        "min⁻¹",
        "ESI-MS",
        "NMR",
        "𝑃",
        "1/3",
        "-9.82",
    ]:
        assert expected in norms, f"missing {expected} in {norms}"


def test_no_substring_collision_and_omission_allowed():
    full_text = "## --- Page 1 ---\nThe NCM253 cathode achieved 32.5% and 132% at 1.90 V.\n"
    idx = build_paper_provenance_index(full_text)

    # Omission of 1.90 V and 132% is allowed; exact match passes
    res_ok = run_provenance_gate(
        source_chunk=full_text,
        translated_text="NCM253 正极材料的效率为 32.5%。",
        paper_index=idx,
    )
    assert res_ok.status == "PASS"
    assert res_ok.unmatched_fragments == []

    # Substring collision MUST NOT pass: NCM25 != NCM253, 32% != 32.5%/132%
    called_units = []

    def _mock_vision(unit):
        called_units.append([f.raw for f in unit.unmatched_fragments])
        return {"decision": "UNVERIFIED", "unverified_reason": "MOCK_STOP"}

    res_bad = run_provenance_gate(
        source_chunk=full_text,
        translated_text="NCM25 正极材料的效率为 32%。",
        paper_index=idx,
        vision_reviewer=_mock_vision,
    )
    assert len(called_units) == 1
    assert set(called_units[0]) == {"NCM25", "32%"}
    assert res_bad.status == "PROVENANCE_UNVERIFIED"


def test_full_paper_match_across_pages_avoids_layer2():
    full_text = (
        "## --- Page 1 ---\nIntro text.\n"
        "## --- Page 5 ---\nComplex [Pt4(LQLFe)2(HPO4)]4+ was isolated with Pt4LQ.\n"
    )
    current_chunk = "## --- Page 1 ---\nIntro text with broken Pt4 LQ.\n"
    idx = build_paper_provenance_index(full_text)

    called = False

    def _mock_vision(_unit):
        nonlocal called
        called = True
        return {"decision": "PASS"}

    res = run_provenance_gate(
        source_chunk=current_chunk,
        translated_text="前文得到 Pt4LQ 与 HPO4。",
        paper_index=idx,
        vision_reviewer=_mock_vision,
    )
    assert called is False
    assert res.status == "PASS"


def test_layer2_pass_modify_discard_and_unverified():
    idx = build_paper_provenance_index("## --- Page 2 ---\nThe NCM235 electrode shows high stability.\n")

    # 1. PASS keeps original
    res_pass = run_provenance_gate(
        source_chunk="src",
        translated_text="该电极效率达到 32%。",
        paper_index=idx,
        vision_reviewer=lambda _u: {
            "decision": "PASS",
            "page_numbers": [2],
            "evidence_quote": "efficiency of 32%",
            "reason": "Extracted text omitted figure label.",
        },
    )
    assert res_pass.status == "PASS"
    assert res_pass.final_translated_text == "该电极效率达到 32%。"
    assert res_pass.vision_reviews[0]["evidence_source"] == "vision_model_reported"
    assert res_pass.vision_reviews[0]["page_numbers"] == [2]

    # 2. MODIFY replaces whole sentence cleanly
    res_mod = run_provenance_gate(
        source_chunk="src",
        translated_text="引言部分正确。该材料的效率达到 35%，工作电压为 1.90 V。结论保持不变。",
        paper_index=build_paper_provenance_index("## --- Page 2 ---\n1.90 V\n"),
        vision_reviewer=lambda _u: {
            "decision": "MODIFY",
            "page_numbers": [2],
            "evidence_quote": "efficiency of 32% at 1.90 V",
            "reason": "PDF shows 32% instead of 35%.",
            "revised_text": "该材料的效率达到 32%，工作电压为 1.90 V。",
        },
    )
    assert res_mod.status == "PASS"
    assert res_mod.modified is True
    assert "该材料的效率达到 32%，工作电压为 1.90 V。" in res_mod.final_translated_text
    assert "35%" not in res_mod.final_translated_text
    assert "结论保持不变。" in res_mod.final_translated_text

    # 3. DISCARD rewrites complete semantic unit (or removes entire sentence if empty)
    res_dis = run_provenance_gate(
        source_chunk="src",
        translated_text="第一句保留。该材料在 35% 条件下反应。第三句保留。",
        paper_index=idx,
        vision_reviewer=lambda _u: {
            "decision": "DISCARD",
            "page_numbers": [2],
            "evidence_quote": "",
            "reason": "No percentage in PDF.",
            "revised_text": "该材料能够顺利发生反应。",
        },
    )
    assert res_dis.status == "PASS"
    assert res_dis.modified is True
    assert res_dis.final_translated_text == "第一句保留。该材料能够顺利发生反应。第三句保留。"

    # 4. Model timeout/error -> preserves full original text & marks UNVERIFIED
    orig_text = "第一句保留。该电极效率达到 35%。"
    res_unv = run_provenance_gate(
        source_chunk="src",
        translated_text=orig_text,
        paper_index=idx,
        vision_reviewer=lambda _u: (_ for _ in ()).throw(TimeoutError("vision timeout")),
    )
    assert res_unv.status == "PROVENANCE_UNVERIFIED"
    assert res_unv.modified is False
    assert res_unv.final_translated_text == orig_text
    assert len(res_unv.warnings) == 1
    assert "PROVENANCE_UNVERIFIED" in res_unv.warnings[0]


def test_validator_flag_off_preserves_legacy_and_on_keeps_independent_checks(monkeypatch):
    assert NORMALIZER_VERSION == "v2_5step"

    src = "The efficiency reached 32% at 1.90 V."
    tr_omitted = "效率达到 32%。"

    # Flag OFF -> legacy bidirectional mismatch blocks
    monkeypatch.setenv(PROVENANCE_GATE_ENV_VAR, "0")
    legacy_res = validate_translation_chunk(src, tr_omitted)
    assert legacy_res.is_valid is False
    assert legacy_res.reason_code == "NUMERIC_MISMATCH"

    # Flag ON -> numeric mismatch bypassed, independent checks still enforce
    monkeypatch.setenv(PROVENANCE_GATE_ENV_VAR, "1")
    prov_res = validate_translation_chunk(src, tr_omitted)
    assert prov_res.is_valid is True

    # Independent checks MUST remain active when flag is ON
    assert validate_translation_chunk(src, "").reason_code == "EMPTY_OUTPUT"
    assert validate_translation_chunk(src, "Only English text here.").reason_code == "NO_CHINESE_OUTPUT"
    assert validate_translation_chunk("See 10.1038/s41467-026-79524-3.", "见文献。").reason_code == "DOI_MISMATCH"

    # L1 placeholder integrity preserved
    protected, manifest = protect_high_risk_identifiers("See https://example.org/a", chunk_id="c1")
    v2_bad = validate_translation_chunk_v2(protected, "见链接。", protection_manifest=manifest)
    assert v2_bad.is_valid is False
    assert v2_bad.reason_code == "PLACEHOLDER_MISMATCH"


def test_vision_review_parser_and_page_locate_failure_fallback(tmp_path):
    assert _parse_provenance_review_response('{"decision":"MODIFY","revised_text":""}') is None
    parsed = _parse_provenance_review_response(
        '```json\n{"decision":"PASS","evidence_quote":"32%","reason":"ok","revised_text":""}\n```'
    )
    assert parsed is not None and parsed["decision"] == "PASS"

    # Missing PDF or failed page locate -> UNVERIFIED, never random pages
    unit = type("U", (), {"unmatched_fragments": [], "target_sentence": "x", "target_paragraph": "x", "prev_sentence": "", "next_sentence": ""})()
    res_missing = review_semantic_unit_via_pdf_vision(
        pdf_path=tmp_path / "nonexistent.pdf",
        sub_id="s1",
        source_chunk="src",
        unit=unit,
        out_dir=tmp_path,
        models=[],
        policy={},
    )
    assert res_missing["decision"] == "UNVERIFIED"
    assert res_missing["unverified_reason"] == "PDF_MISSING"


def test_orchestrator_cache_reuse_and_context_propagation_with_modify(tmp_path, monkeypatch):
    from scripts import worker_orchestrator as wo

    monkeypatch.setenv(PROVENANCE_GATE_ENV_VAR, "1")

    source_chunk = "## --- Page 1 ---\nThe NCM235 electrode shows 32% efficiency."
    full_text = source_chunk + "\n"
    import hashlib
    actual_chunk = wo._split_translation_chunks(source_chunk)[0]
    input_sha = hashlib.sha256(actual_chunk.encode("utf-8")).hexdigest()
    chunk_id = f"body_0001_{input_sha[:10]}"

    trans_dir = tmp_path / "translation"
    sec_dir = trans_dir / "sections"
    sec_dir.mkdir(parents=True)
    out_file = sec_dir / f"{chunk_id}.zh.md"
    cached_zh = "NCM235 电极的效率为 35%。\n"
    out_file.write_text(cached_zh, encoding="utf-8")
    out_sha = hashlib.sha256(cached_zh.encode("utf-8")).hexdigest()

    prev_records = [{
        "chunk_id": chunk_id,
        "state": "complete",
        "input_sha256": input_sha,
        "output_path": str(out_file),
        "output_sha256": out_sha,
        "model_id": "mock-free",
    }]

    def _mock_vision_review(**kwargs):
        return {
            "decision": "MODIFY",
            "page_numbers": [1],
            "evidence_quote": "32% efficiency",
            "reason": "PDF shows 32%",
            "revised_text": "NCM235 电极的效率为 32%。",
            "model_id": "mock-vision-free",
        }

    fake_pdf = tmp_path / "paper.pdf"
    fake_pdf.write_bytes(b"%PDF-1.4\n")

    advanced_texts = []
    updated_ctx_texts = []

    def _fake_advance(ctx, **kwargs):
        advanced_texts.append(kwargs["translated_chunk"])

    def _fake_update(tdir, pctx, **kwargs):
        updated_ctx_texts.append(kwargs["translated_chunk"])

    with (
        patch("scripts.worker_orchestrator._execute_translation_attempt", side_effect=AssertionError("Must not re-translate cached chunk!")),
        patch("scripts.worker_orchestrator.verify_chunk_context_compatibility", return_value=(True, "ok")),
        patch("scripts.worker_orchestrator.build_initial_prefix_context", return_value={"context_version": 1}),
        patch("scripts.worker_orchestrator.advance_prefix_context_in_memory", side_effect=_fake_advance),
        patch("scripts.worker_orchestrator.update_context_after_verified_chunk", side_effect=_fake_update),
        patch("scripts.worker_orchestrator.load_model_policy", return_value={"catalog": {}}),
        patch("scripts.worker_orchestrator.load_model_catalog", return_value=type("S", (), {"models": []})()),
        patch("scripts.pdf_vision_fallback.review_semantic_unit_via_pdf_vision", side_effect=_mock_vision_review),
    ):
        paper_ctx = {
            "paper_meta": {"doi": "10.1000/test"},
            "session_state": {"session_history": [{"chunk_id": chunk_id, "status": "verified"}]},
            "rolling_summary": [f"[{chunk_id}] old summary"],
        }
        full_zh, records = wo._translate_text_asset(
            project_root=str(tmp_path),
            asset_name="body",
            source_text=source_chunk,
            output_dir=sec_dir,
            model_candidates=[{"model_id": "mock-free"}],
            catalog_source="test",
            allow_over_limit=False,
            timeout_seconds=60,
            previous_records=prev_records,
            context_translation_enabled=True,
            translation_dir=trans_dir,
            paper_context=paper_ctx,
            full_paper_source_text=full_text,
            pdf_path=fake_pdf,
        )

    assert "35%" in full_zh
    assert "32%" not in full_zh
    assert records[0]["provenance_gate"]["evidence_only"] is True
    assert records[0]["provenance_gate"]["body_mutated_by_program"] is False
    assert records[0]["needs_spot_check"] is True
    assert records[0]["output_sha256"] == out_sha
    assert out_file.read_text(encoding="utf-8") == cached_zh
    # Unmodified body text propagates to downstream context without bypassing Reviewer
    assert advanced_texts and "35%" in advanced_texts[0]
    assert updated_ctx_texts and "35%" in updated_ctx_texts[0]


def test_real_historical_cases_offline():
    cache_root = Path("data/literature_cache")

    # Case 1: 10.1038/s41467-026-79524-3 (Pt4LQ, HPO4, 967.6506)
    c1_full = cache_root / "10_1038_s41467-026-79524-3" / "pdf_extracted_v2.2.0" / "full_text_extracted.md"
    c1_src = cache_root / "10_1038_s41467-026-79524-3" / "translation" / "diagnostics" / "body_0002_f0a503654c" / "source_chunk.txt"
    c1_zh = cache_root / "10_1038_s41467-026-79524-3" / "translation" / "diagnostics" / "body_0002_f0a503654c" / "attempt_01_initial_iceman-contributor-free.zh.md"
    if c1_full.is_file() and c1_src.is_file() and c1_zh.is_file():
        idx1 = build_paper_provenance_index(c1_full.read_text(encoding="utf-8", errors="replace"))
        res1 = run_provenance_gate(
            source_chunk=c1_src.read_text(encoding="utf-8", errors="replace"),
            translated_text=c1_zh.read_text(encoding="utf-8", errors="replace"),
            paper_index=idx1,
            vision_reviewer=lambda u: {"decision": "PASS", "page_numbers": [3], "evidence_quote": "mock"},
        )
        # H2LQ, 967.6506, 987.8932 must all match in Layer 1 without false NUMERIC_MISMATCH
        unmatched_tokens_1 = {f["normalized"] for f in res1.unmatched_fragments}
        assert "H2LQ" not in unmatched_tokens_1
        assert "967.6506" not in unmatched_tokens_1

    # Case 2: 10.1002/adfm.79178 body_0023_d8863cd22f (95.2 vs 100%)
    c2_full = cache_root / "10_1002_adfm_79178" / "pdf_extracted" / "full_text_extracted.md"
    c2_src = cache_root / "10_1002_adfm_79178" / "translation" / "diagnostics" / "body_0023_d8863cd22f" / "source_chunk.txt"
    c2_zh = cache_root / "10_1002_adfm_79178" / "translation" / "diagnostics" / "body_0023_d8863cd22f" / "attempt_01_initial_iceman-contributor-free.zh.md"
    if c2_full.is_file() and c2_src.is_file() and c2_zh.is_file():
        idx2 = build_paper_provenance_index(c2_full.read_text(encoding="utf-8", errors="replace"))
        res2 = run_provenance_gate(
            source_chunk=c2_src.read_text(encoding="utf-8", errors="replace"),
            translated_text=c2_zh.read_text(encoding="utf-8", errors="replace"),
            paper_index=idx2,
            vision_reviewer=lambda u: {"decision": "UNVERIFIED", "unverified_reason": "MOCK"},
        )
        unmatched_tokens_2 = {f["normalized"] for f in res2.unmatched_fragments}
        assert "95.2" not in unmatched_tokens_2

    # Case 3: 10.1002/adfm.79178 body_0031_ac5cd20f27 / sub_05 (Table 9)
    c3_src = cache_root / "10_1002_adfm_79178" / "translation" / "diagnostics" / "body_0031_ac5cd20f27" / "source_chunk.txt"
    c3_zh = cache_root / "10_1002_adfm_79178" / "translation" / "diagnostics" / "body_0031_ac5cd20f27" / "subchunks" / "body_0031_ac5cd20f27__sub_05_637bcfdc.zh.md.repair_base.9d0b4ab09a62.zh.md"
    if c2_full.is_file() and c3_src.is_file() and c3_zh.is_file():
        idx3 = build_paper_provenance_index(c2_full.read_text(encoding="utf-8", errors="replace"))
        res3 = run_provenance_gate(
            source_chunk=c3_src.read_text(encoding="utf-8", errors="replace"),
            translated_text=c3_zh.read_text(encoding="utf-8", errors="replace"),
            paper_index=idx3,
            vision_reviewer=lambda u: {"decision": "PASS", "page_numbers": [44], "evidence_quote": "mock"},
        )
        unmatched_tokens_3 = {f["normalized"] for f in res3.unmatched_fragments}
        for tok in ("100", "1.90", "32%", "48%", "23%", "78%"):
            assert tok not in unmatched_tokens_3

    # Case 4: 10.1002/adma.75655 body_0003_686543e1d9 (H2O / 1/3 / 1/2)
    c4_full = cache_root / "10_1002_adma_75655" / "pdf_extracted_v2.2.0" / "full_text_extracted.md"
    c4_src = cache_root / "10_1002_adma_75655" / "translation" / "diagnostics" / "body_0003_686543e1d9" / "source_chunk.txt"
    c4_zh = cache_root / "10_1002_adma_75655" / "translation" / "diagnostics" / "body_0003_686543e1d9" / "attempt_02_repair_iceman-contributor-free.zh.md"
    if c4_full.is_file() and c4_src.is_file() and c4_zh.is_file():
        idx4 = build_paper_provenance_index(c4_full.read_text(encoding="utf-8", errors="replace"))
        vision_tokens_4 = []
        res4 = run_provenance_gate(
            source_chunk=c4_src.read_text(encoding="utf-8", errors="replace"),
            translated_text=c4_zh.read_text(encoding="utf-8", errors="replace"),
            paper_index=idx4,
            vision_reviewer=lambda u: (
                vision_tokens_4.extend(f.raw for f in u.unmatched_fragments)
                or {"decision": "PASS", "page_numbers": [4, 5], "evidence_quote": "H2O"}
            ),
        )
        assert res4.status in {"PASS", "PROVENANCE_UNVERIFIED"}
        assert "H2O" in vision_tokens_4
        # No false numeric mismatch from broken fragments like 2026 / 2.3 / repeated formulas
        unmatched_tokens_4 = {f["normalized"] for f in res4.unmatched_fragments}
        assert "20.1" not in unmatched_tokens_4
        assert "32.9" not in unmatched_tokens_4
        assert "2026" not in unmatched_tokens_4


def test_task_b_charge_and_superscript_not_conflated():
    # 1. Cl- must NOT match Cl, and Cl must NOT match Cl-
    idx_cl_only = build_paper_provenance_index("Chlorine radical Cl was detected.")
    res_ion_missing = run_provenance_gate(
        source_chunk="src",
        translated_text="检测到氯离子 (Cl-)。",
        paper_index=idx_cl_only,
        vision_reviewer=lambda u: {"decision": "UNVERIFIED", "unverified_reason": "MOCK"},
    )
    assert res_ion_missing.status == "PROVENANCE_UNVERIFIED"
    assert [f["raw"] for f in res_ion_missing.unmatched_fragments] == ["Cl-"]

    idx_ion_only = build_paper_provenance_index("Chloride ion Cl- was added.")
    res_atom_missing = run_provenance_gate(
        source_chunk="src",
        translated_text="检测到 Cl 原子。",
        paper_index=idx_ion_only,
        vision_reviewer=lambda u: {"decision": "UNVERIFIED", "unverified_reason": "MOCK"},
    )
    assert res_atom_missing.status == "PROVENANCE_UNVERIFIED"
    assert [f["raw"] for f in res_atom_missing.unmatched_fragments] == ["Cl"]

    # 2. Zn²⁺ preserves superscripts/charge and must NOT conflate with Zn2+, Zn+, Zn2, or Zn
    frags_zn = extract_non_han_fragments('电解液含有 "Zn²⁺." 与 Cl-, 以及 Zn2+。')
    assert [f.raw for f in frags_zn] == ["Zn²⁺", "Cl-", "Zn2+"]
    assert [f.normalized for f in frags_zn] == ["Zn²⁺", "Cl-", "Zn2+"]

    idx_zn_plain = build_paper_provenance_index("Electrolyte contains Zn2+ and Zn+ and Zn.")
    res_zn_super = run_provenance_gate(
        source_chunk="src",
        translated_text="电解液含有 Zn²⁺。",
        paper_index=idx_zn_plain,
        vision_reviewer=lambda u: {"decision": "UNVERIFIED", "unverified_reason": "MOCK"},
    )
    assert res_zn_super.status == "PROVENANCE_UNVERIFIED"
    assert [f["normalized"] for f in res_zn_super.unmatched_fragments] == ["Zn²⁺"]


def test_task_a_multipage_vision_single_composite_and_fail_closed(tmp_path):
    from PIL import Image

    pdf_path = tmp_path / "paper.pdf"
    pdf_path.write_bytes(b"%PDF-1.4\n")
    p1_png = tmp_path / "p1.png"
    p2_png = tmp_path / "p2.png"
    # Distinct pixel colors & heights so we can prove both pages enter the model input at 1:1 resolution
    Image.new("RGB", (400, 300), (255, 0, 0)).save(p1_png)
    Image.new("RGB", (500, 350), (0, 255, 0)).save(p2_png)

    unit = type(
        "U",
        (),
        {
            "unit_id": "p0_s0",
            "unmatched_fragments": [type("F", (), {"raw": "32%"})()],
            "target_sentence": "跨页数据表明效率为 32%。",
            "target_paragraph": "跨页数据表明效率为 32%。",
            "prev_sentence": "",
            "next_sentence": "",
        },
    )()

    # 1. Single page -> passes p1.png directly with 1 call
    single_calls = []

    def _fake_invoke_single(**kwargs):
        single_calls.append(Path(kwargs["png_path"]))
        return {
            "assistant_text": '{"decision":"PASS","evidence_quote":"32%","reason":"on p1","revised_text":""}',
            "elapsed_s": 0.1,
            "session_id": "s1",
        }

    with (
        patch(
            "scripts.pdf_vision_fallback.locate_and_render_pdf_region",
            return_value={"page_regions": [{"page_number": 1, "primary_png": str(p1_png)}]},
        ),
        patch(
            "scripts.pdf_vision_fallback.select_vision_candidates",
            return_value=[{"model_id": "mock-vision-free"}],
        ),
        patch("scripts.pdf_vision_fallback.invoke_vision_model", side_effect=_fake_invoke_single),
        patch("scripts.pdf_vision_fallback.record_vision_outcome"),
    ):
        res_single = review_semantic_unit_via_pdf_vision(
            pdf_path=pdf_path,
            sub_id="u1",
            source_chunk="src",
            unit=unit,
            out_dir=tmp_path / "out1",
            models=[{"model_id": "mock-vision-free"}],
            policy={},
        )
    assert res_single["decision"] == "PASS"
    assert len(single_calls) == 1
    assert single_calls[0] == p1_png

    # 2. Two pages -> lossless composite contains BOTH p1 (red top) and p2 (green bottom) at 1:1 resolution
    multi_calls = []

    def _fake_invoke_multi(**kwargs):
        sent_path = Path(kwargs["png_path"])
        multi_calls.append((sent_path, kwargs["prompt"]))
        with Image.open(sent_path) as im:
            assert im.width == 500
            assert im.height == 300 + 24 + 350
            # Top region is page 1 (red), bottom region is page 2 (green, unique evidence!)
            assert im.getpixel((10, 10)) == (255, 0, 0)
            assert im.getpixel((10, 300 + 24 + 10)) == (0, 255, 0)
        return {
            "assistant_text": '{"decision":"PASS","evidence_quote":"32% on page 2","reason":"found on p2","revised_text":""}',
            "elapsed_s": 0.1,
            "session_id": "s2",
        }

    with (
        patch(
            "scripts.pdf_vision_fallback.locate_and_render_pdf_region",
            return_value={
                "page_regions": [
                    {"page_number": 1, "primary_png": str(p1_png)},
                    {"page_number": 2, "primary_png": str(p2_png)},
                ]
            },
        ),
        patch(
            "scripts.pdf_vision_fallback.select_vision_candidates",
            return_value=[{"model_id": "mock-vision-free"}],
        ),
        patch("scripts.pdf_vision_fallback.invoke_vision_model", side_effect=_fake_invoke_multi),
        patch("scripts.pdf_vision_fallback.record_vision_outcome"),
    ):
        res_multi = review_semantic_unit_via_pdf_vision(
            pdf_path=pdf_path,
            sub_id="u2",
            source_chunk="src",
            unit=unit,
            out_dir=tmp_path / "out2",
            models=[{"model_id": "mock-vision-free"}],
            policy={},
        )
    assert res_multi["decision"] == "PASS"
    assert len(multi_calls) == 1
    assert res_multi["used_pngs"] == [str(p1_png), str(p2_png)]
    assert "第 1, 2 页" in multi_calls[0][1]

    # 3. Missing page 2 PNG OR >max_pages -> fail closed UNVERIFIED without invoking model
    with (
        patch(
            "scripts.pdf_vision_fallback.locate_and_render_pdf_region",
            return_value={
                "page_regions": [
                    {"page_number": 1, "primary_png": str(p1_png)},
                    {"page_number": 2, "primary_png": str(tmp_path / "missing_p2.png")},
                ]
            },
        ),
        patch(
            "scripts.pdf_vision_fallback.invoke_vision_model",
            side_effect=AssertionError("Must not invoke model when page 2 is missing!"),
        ),
    ):
        res_missing_p2 = review_semantic_unit_via_pdf_vision(
            pdf_path=pdf_path,
            sub_id="u3",
            source_chunk="src",
            unit=unit,
            out_dir=tmp_path / "out3",
            models=[{"model_id": "mock-vision-free"}],
            policy={},
        )
    assert res_missing_p2["decision"] == "UNVERIFIED"
    assert res_missing_p2["unverified_reason"] == "RENDERED_PNG_MISSING"
    assert res_missing_p2["uncovered_pages"] == [2]

    # Too many pages (> max_pages=2) -> fail closed UNVERIFIED and preserve full original translation in gate
    with (
        patch(
            "scripts.pdf_vision_fallback.locate_and_render_pdf_region",
            return_value={
                "page_regions": [
                    {"page_number": 1, "primary_png": str(p1_png)},
                    {"page_number": 2, "primary_png": str(p2_png)},
                    {"page_number": 3, "primary_png": str(p2_png)},
                ]
            },
        ),
        patch(
            "scripts.pdf_vision_fallback.invoke_vision_model",
            side_effect=AssertionError("Must not invoke model when pages exceed max_pages!"),
        ),
    ):
        gate_res = run_provenance_gate(
            source_chunk="src",
            translated_text="跨页数据表明效率为 32%。",
            paper_index=build_paper_provenance_index("No match here."),
            vision_reviewer=lambda u: review_semantic_unit_via_pdf_vision(
                pdf_path=pdf_path,
                sub_id="u4",
                source_chunk="src",
                unit=u,
                out_dir=tmp_path / "out4",
                models=[{"model_id": "mock-vision-free"}],
                policy={},
            ),
        )
    assert gate_res.status == "PROVENANCE_UNVERIFIED"
    assert gate_res.final_translated_text == "跨页数据表明效率为 32%。"
    assert gate_res.modified is False


def test_task_c_figure_captions_index_isolation_and_no_concatenation():
    current_body = "## --- Page 1 ---\nMain text mentions 1.90 V.\n"
    cap_fig1 = "Fig. 1 | Synthesis at 450 K."
    cap_fig2 = "Fig. 2 | Tested with Pt4LQ."
    other_paper_cap = "Fig. 9 | Other paper 999.9 MPa."

    # 1. Current paper captions in extra_verified_texts match without triggering Layer 2
    idx_with_caps = build_paper_provenance_index(
        current_body,
        extra_verified_texts=[cap_fig1, cap_fig2],
    )
    res_ok = run_provenance_gate(
        source_chunk=cap_fig1,
        translated_text="图 1 在 450 K 下合成，图 2 使用 Pt4LQ。",
        paper_index=idx_with_caps,
        vision_reviewer=lambda _u: (_ for _ in ()).throw(AssertionError("Should not hit Layer 2")),
    )
    assert res_ok.status == "PASS"

    # 2. Other paper's caption NOT included -> unmatched
    res_other = run_provenance_gate(
        source_chunk=cap_fig1,
        translated_text="测试压力为 999.9 MPa。",
        paper_index=idx_with_caps,
        vision_reviewer=lambda _u: {"decision": "UNVERIFIED", "unverified_reason": "MOCK"},
    )
    assert res_other.status == "PROVENANCE_UNVERIFIED"
    assert "999.9" in {f["raw"] for f in res_other.unmatched_fragments}

    # 3. Adjacent captions must NOT concatenate into false continuous tokens (e.g. "450" + "K" or end+start)
    idx_concat = build_paper_provenance_index(
        current_body,
        extra_verified_texts=["Prefix ABC", "DEF suffix"],
    )
    res_concat = run_provenance_gate(
        source_chunk=current_body,
        translated_text="不存在拼接词 ABCDEF。",
        paper_index=idx_concat,
        vision_reviewer=lambda _u: {"decision": "UNVERIFIED", "unverified_reason": "MOCK"},
    )
    assert res_concat.status == "PROVENANCE_UNVERIFIED"
    assert [f["raw"] for f in res_concat.unmatched_fragments] == ["ABCDEF"]

    # 4. Missing/None extra_verified_texts behaves cleanly without fabricating evidence
    idx_no_caps = build_paper_provenance_index(current_body, extra_verified_texts=None)
    res_missing = run_provenance_gate(
        source_chunk=current_body,
        translated_text="图 1 在 450 K 下合成。",
        paper_index=idx_no_caps,
        vision_reviewer=lambda _u: {"decision": "UNVERIFIED", "unverified_reason": "MOCK"},
    )
    assert res_missing.status == "PROVENANCE_UNVERIFIED"
    assert [f["raw"] for f in res_missing.unmatched_fragments] == ["1", "450", "K"]
