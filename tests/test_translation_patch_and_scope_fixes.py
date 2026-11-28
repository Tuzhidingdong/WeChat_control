import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from scripts import translation_validator as tv
from scripts import worker_orchestrator as wo


def test_surgical_patches_all_or_nothing_and_no_partial_commit() -> None:
    base = "第一句保持不变。\n\n第二句需要修复。\n\n第三句也保持不变。\n\n第四句待修复。"

    # 1. All patches match -> committed cleanly
    ok_patch = (
        "<<<PATCH_START>>>\n<<<FIND>>>\n第二句需要修复。\n<<<REPLACE>>>\n第二句已修复。\n<<<PATCH_END>>>\n"
        "<<<PATCH_START>>>\n<<<FIND>>>\n第四句待修复。\n<<<REPLACE>>>\n第四句已修复。\n<<<PATCH_END>>>"
    )
    patched, cnt = wo._apply_surgical_patches(base, ok_patch)
    assert cnt == 2
    assert "第二句已修复。" in patched
    assert "第四句已修复。" in patched
    assert "第一句保持不变。" in patched
    assert "第三句也保持不变。" in patched

    # 2. Zero patches match -> original preserved
    zero_patch = "<<<PATCH_START>>>\n<<<FIND>>>\n不存在的句子\n<<<REPLACE>>>\n新句子\n<<<PATCH_END>>>"
    p_zero, cnt_zero = wo._apply_surgical_patches(base, zero_patch)
    assert cnt_zero == 0
    assert p_zero == base

    # 3. Multiple patches with partial match (1 matches, 1 fails) -> entire repair rejected
    partial_patch = (
        "<<<PATCH_START>>>\n<<<FIND>>>\n第二句需要修复。\n<<<REPLACE>>>\n第二句已修复。\n<<<PATCH_END>>>\n"
        "<<<PATCH_START>>>\n<<<FIND>>>\n不存在的第四句\n<<<REPLACE>>>\n第四句已修复。\n<<<PATCH_END>>>"
    )
    p_partial, cnt_partial = wo._apply_surgical_patches(base, partial_patch)
    assert cnt_partial == 0
    assert p_partial == base


def test_validator_rejects_patch_markup_regardless_of_provenance_mode() -> None:
    src = "Temperature-dependent transport measurements reveal a significant decrease in resistivity across LFON."
    bad_zh = (
        "<<<PATCH_START>>>\n<<<FIND>>>\n"
        "随温度变化的输运测量揭示了电阻率的显著降低。[需核验] 11\n"
        "<<<REPLACE>>>\n随温度变化的输运测量揭示了电阻率的显著降低。\n<<<PATCH_END>>>"
    )
    for prov in (False, True):
        res = tv.validate_translation_chunk(src, bad_zh, provenance_mode=prov)
        assert not res.is_valid
        assert res.reason_code == "PATCH_MARKUP_RESIDUE"


def test_execute_translation_attempt_rolls_back_disk_on_failed_patch(tmp_path: Path) -> None:
    out_path = tmp_path / "body_0004.zh.md"
    progress_path = tmp_path / "progress.json"
    base_draft = "第一段有效译文。\n\n第二段有瑕疵[需核验]。\n\n第三段有效译文。"
    bad_patch = (
        "<<<PATCH_START>>>\n<<<FIND>>>\n第二段有瑕疵[需核验]。 11\n"
        "<<<REPLACE>>>\n第二段已修复。\n<<<PATCH_END>>>"
    )

    fake_client = SimpleNamespace(
        start_worker=lambda **kwargs: {"job_id": "job-test-1", "session_id": "ses-1"},
        wait_result=lambda **kwargs: {"state": "completed", "session_id": "ses-1"},
        job_result=lambda **kwargs: {"state": "completed", "session_id": "ses-1", "usage": {}},
    )

    def fake_consume(path: Path, **kwargs):
        # Simulate Worker overwriting output_path with raw patch text
        path.write_text(bad_patch, encoding="utf-8")
        return {"ready": True, "output_sha256": wo._sha256_bytes(bad_patch.encode("utf-8"))}

    with (
        patch.object(wo.core, "CLIENT", fake_client),
        patch.object(wo, "consume_worker_artifact", side_effect=fake_consume),
        patch.object(wo, "worker_artifact_is_usable", return_value=False),
        patch.object(wo, "_reconcile_worker_usage"),
        patch.object(wo, "_record_model_attempt"),
        patch.object(wo, "_throttle_worker_dispatch"),
    ):
        res = wo._execute_translation_attempt(
            project_root=str(tmp_path),
            asset_name="body",
            chunk_id="body_0004",
            source_chunk="Paragraph one. Paragraph two. Paragraph three.",
            source_input_sha="srcsha",
            attempt_input_sig="sig1234567890",
            output_path=out_path,
            progress_path=progress_path,
            new_records=[],
            candidate={"model_id": "test-model"},
            attempt_index=1,
            attempt_kind="repair",
            repair_round=1,
            worker_slot="slot1",
            prompt="repair prompt",
            catalog_source="test",
            allow_over_limit=False,
            timeout_seconds=60,
            base_draft_for_patch=base_draft,
        )

    assert res["valid"] is False
    assert res["validation"].reason_code == "PATCH_APPLY_FAILED"
    # Disk output_path MUST be rolled back to original base_draft
    assert out_path.read_text(encoding="utf-8") == base_draft
    # Raw Worker output MUST be preserved in separate repair_raw file
    raw_files = list(tmp_path.glob("body_0004.zh.md.repair_raw.*.txt"))
    assert len(raw_files) == 1
    assert raw_files[0].read_text(encoding="utf-8") == bad_patch


def test_filter_draft_target_excludes_references_and_si_keeps_main_prose_and_figures() -> None:
    sample = (
        "Main text discusses defect structures (see Figure S4 for atomic models).\n\n"
        "Conclusions\n\nOverall, N incorporation modifies the electronic structure.\n\n"
        "(1) Tahir, M.; Pan, L. Electrocatalytic OER. Nano Energy 2017, 37, 136-157.\n"
        "(2) Yang, H.; Han, X. Advanced OER. Adv. Funct. Mater. 2021, 31, 2007602.\n\n"
        "References\n\n(13) Choi, M. J. et al. Adv. Energy Mater. 2023, 13, 2300239.\n\n"
        "Supporting Information\n\nS.1. Thin film growth details.\n\n"
        "Figure S4. Atomic structures used in DFT analysis.\n\n"
        "Figure S9. O 1s XPS spectra.\n\n"
        "[S1] Dai, Y. et al. ACS Appl. Mater. Interfaces 2021."
    )
    filtered = wo._filter_draft_target_body(sample)
    assert "Main text discusses defect structures (see Figure S4 for atomic models)." in filtered
    assert "Overall, N incorporation modifies the electronic structure." in filtered
    assert "Tahir, M." not in filtered
    assert "Choi, M. J." not in filtered
    assert "Supporting Information" not in filtered
    assert "Figure S4. Atomic structures" not in filtered
    assert "Figure S9. O 1s XPS" not in filtered
    assert "[S1] Dai" not in filtered

    assert wo._is_si_figure_record({"label": "Fig. S4", "full_caption": "Figure S4. Atomic..."}) is True
    assert wo._is_si_figure_record({"label": "Fig. 1", "full_caption": "Figure 1. Synthesis..."}) is False


def test_uncertain_sentence_extraction_and_whole_sentence_deletion() -> None:
    report = (
        "TRANSLATION_STATUS: FAIL\n\n"
        "### Issue 1\n"
        "- **ACTION:** DELETE\n"
        "- **Location:** src_body_02.md:52-54\n"
        "- **Original English sentence:** \"In contrast, substituting...\"\n"
        "- **Current Chinese sentence:** \"相比之下，用过量的AO面替换FeO2面（构型5：VFe × 4 + VO × 8）（构型6-7）会导致显著的c轴膨胀。\"\n"
        "- **Concrete error and reason:** Ambiguous defect stoichiometry.\n"
        "- **Guidance:** DELETE_WHOLE_SENTENCE\n"
    )
    sents = wo._extract_uncertain_delete_sentences(report)
    assert sents == ["相比之下，用过量的AO面替换FeO2面（构型5：VFe × 4 + VO × 8）（构型6-7）会导致显著的c轴膨胀。"]

    chunk_text = (
        "空位（VFe）（构型4：VFe × 4）要么产生可忽略的膨胀，要么甚至导致沿c轴的压缩。\n\n"
        "相比之下，用过量的AO面替换FeO2面（构型5：VFe × 4 + VO × 8）（构型6-7）\n\n"
        "会导致显著的c轴膨胀。由这种扩展缺陷引起的晶格改变\n\n"
        "与我们的实验发现一致。"
    )
    updated, deleted = wo._delete_uncertain_sentences_from_text(chunk_text, sents)
    assert len(deleted) == 1
    assert "构型5" not in updated
    assert "构型6-7" not in updated
    assert "导致沿c轴的压缩。" in updated
    assert "由这种扩展缺陷引起的晶格改变" in updated
    assert "与我们的实验发现一致。" in updated


def test_sentence_level_repair_duplicate_disambiguation_and_mixed_actions(tmp_path: Path) -> None:
    chunk_p = tmp_path / "body_0001.zh.md"
    # Same sentence appears twice; line 2 and line 8
    original = (
        "第一段保留不变。\n"
        "重复的测试句子。\n"
        "中间段落内容。\n"
        "不确定句[原文无法辨认/需核验]。\n"
        "第二段保留不变。\n"
        "第六行内容。\n"
        "第七行内容。\n"
        "重复的测试句子。\n"
        "末尾保留不变。\n"
    )
    chunk_p.write_text(original, encoding="utf-8")
    rec = {"chunk_id": "body_0001", "output_path": str(chunk_p), "output_sha256": wo._sha256_bytes(original.encode("utf-8")), "state": "complete"}

    # Ambiguous duplicate without line hint -> returns None
    assert wo._locate_sentence_span(original, "重复的测试句子。") is None
    # With line 8 hint (~8/350 ratio, or high ratio) -> picks second occurrence
    sp_second = wo._locate_sentence_span(original, "重复的测试句子。", occurrence_hint_ratio=0.95)
    assert sp_second is not None and sp_second[0] > original.find("第六行")

    report = (
        "TRANSLATION_STATUS: FAIL\n\n"
        "### Issue 1\n"
        "- **ACTION:** REPLACE\n"
        "- **Location:** `zh_body_01.md`, line 300\n"
        "- **Original English sentence:** \"Repeated test sentence.\"\n"
        "- **Current Chinese sentence:** \"重复的测试句子。\"\n"
        "- **Concrete error and reason:** Second occurrence needs fix.\n"
        "- **Guidance:** Fix second occurrence.\n\n"
        "### Issue 2\n"
        "- **ACTION:** DELETE\n"
        "- **Location:** `zh_body_01.md`, line 4\n"
        "- **Original English sentence:** \"Uncertain fragment.\"\n"
        "- **Current Chinese sentence:** \"不确定句[原文无法辨认/需核验]。\"\n"
        "- **Concrete error and reason:** Incomplete source.\n"
        "- **Guidance:** DELETE_WHOLE_SENTENCE\n\n"
        "### Issue 3\n"
        "- **ACTION:** REPLACE\n"
        "- **Location:** `zh_body_01.md`, line 99\n"
        "- **Original English sentence:** \"Missing sentence.\"\n"
        "- **Current Chinese sentence:** \"完全不存在的句子。\"\n"
        "- **Concrete error and reason:** Not in draft.\n"
        "- **Guidance:** Should not fuzzy-replace.\n"
    )
    issues = wo._parse_reviewer_sentence_issues(report)
    assert len(issues) == 3

    fake_client = SimpleNamespace(
        start_worker=lambda **kwargs: {"job_id": "job-sent-1"},
        wait_result=lambda **kwargs: {"state": "completed"},
        job_result=lambda **kwargs: {"state": "completed", "final_text": "已精确替换的第二句。", "usage": {}},
    )
    (tmp_path / "translation_review_job.json").write_text(
        json.dumps({
            "state": "completed",
            "translation_dir": str(tmp_path.resolve()),
            "report_sha256": wo._sha256_bytes(report.encode("utf-8")),
            "input_signature": "sig-patch-1",
            "review_round": 0,
            "job_id": "job-rev-patch-1",
        }),
        encoding="utf-8",
    )
    with (
        patch.object(wo.core, "CLIENT", fake_client),
        patch.object(wo, "_reconcile_worker_usage"),
        patch.object(wo, "_throttle_worker_dispatch"),
    ):
        res = wo._apply_sentence_level_review_repairs(
            project_root=str(tmp_path),
            translation_dir=tmp_path,
            issues=issues,
            body_records=[rec],
            translator_candidates=[{"model_id": "test-free"}],
            catalog_source="test",
            allow_over_limit=False,
            timeout_seconds=60,
            review_report=report,
            expected_review_signature="sig-patch-1",
            expected_review_round=0,
        )

    assert res["repaired_count"] == 1
    assert res["deleted_count"] == 1
    assert len(res["unlocated_issues"]) == 1
    new_text = chunk_p.read_text(encoding="utf-8")
    # First occurrence preserved, second replaced, uncertain deleted, surrounding untouched
    assert new_text.startswith("第一段保留不变。\n重复的测试句子。\n中间段落内容。")
    assert "不确定句" not in new_text
    assert "[原文无法辨认/需核验]" not in new_text
    assert "已精确替换的第二句。\n末尾保留不变。" in new_text


def test_downstream_chunk_reused_during_localized_repair(tmp_path: Path) -> None:
    from scripts.translation_context import compute_context_sha256, compute_semantic_context_sha256, verify_unchanged_chunk_for_localized_repair

    snap_dir = tmp_path / "context_snapshots"
    snap_dir.mkdir(parents=True, exist_ok=True)
    snap_ctx = {"source_sha256": "src_abc", "paper_meta": {"title": "Test"}, "prev_chunk_tail": {"chunk_id": "body_0003", "zh_tail": "old_tail"}}
    pre_sha = compute_context_sha256(snap_ctx)
    sem_sha = compute_semantic_context_sha256(snap_ctx)
    snap_p = snap_dir / "body_0004.pre_context.json"
    snap_p.write_text(json.dumps({"chunk_id": "body_0004", "context": snap_ctx, "pre_context_sha256": pre_sha, "semantic_context_sha256": sem_sha}), encoding="utf-8")

    old_rec = {
        "context_mode": "context_continuous",
        "pre_context_sha256": pre_sha,
        "semantic_context_sha256": sem_sha,
        "pre_context_snapshot": str(snap_p),
    }
    ok, reason = verify_unchanged_chunk_for_localized_repair(
        translation_dir=tmp_path,
        chunk_id="body_0004",
        old_record=old_rec,
        live_context={"source_sha256": "src_abc"},
    )
    assert ok is True
    assert reason == "LOCALIZED_REPAIR_DOWNSTREAM_PRESERVED"

    bad_ok, bad_reason = verify_unchanged_chunk_for_localized_repair(
        translation_dir=tmp_path,
        chunk_id="body_0004",
        old_record=old_rec,
        live_context={"source_sha256": "src_changed"},
    )
    assert bad_ok is False
    assert bad_reason == "SOURCE_SHA_MISMATCH"


def test_research_provenance_gate_config_and_subchunk_sentence_boundary() -> None:
    repo = Path(r"E:\Agent\WeChat")
    res_bat = (repo / "Run_WeChat_Drafts_Research.bat").read_text(encoding="utf-8")
    guoke_bat = (repo / "Run_WeChat_Drafts_Guoke.bat").read_text(encoding="utf-8")
    ps1 = (repo / "scripts" / "Run_WeChat_Drafts.ps1").read_text(encoding="utf-8")
    assert 'set "WECHAT_PROVENANCE_GATE_V1=1"' in res_bat
    assert "WECHAT_PROVENANCE_GATE_V1" not in guoke_bat
    assert '$Account -eq "research_subscription"' in ps1 and '$env:WECHAT_PROVENANCE_GATE_V1 = "1"' in ps1

    # Subchunk split must not cut mid-sentence across paragraph/page breaks (real Research case)
    sample_b3 = (
        "Intro sentence.\n\n"
        + ("Filler sentence for length. " * 55)
        + "\nAs shown in Fig. 2h, increasing compositional complexity and Sconfig\n\n"
        "coincides with expansion of the average unit-cell volume and a systematic reduction in APF.\n\n"
        + ("Another filler sentence. " * 55)
        + "\nP–E loops and ES metrics remain nearly invariant across 5–500 Hz under an applied field of\n\n"
        "## --- Page 6 ---\n\n"
        "675 kV cm−1. Similarly, under 700 kV cm−1, polarization remains stable."
    )
    subs = wo._split_chunk_semantically(sample_b3, max_chars=1800)
    assert any("increasing compositional complexity and Sconfig" in s and "coincides with expansion" in s for s in subs)
    assert any("under an applied field of" in s and "675 kV cm−1" in s for s in subs)


def test_prompts_and_uncertain_channel_separation(tmp_path: Path) -> None:
    p_init = wo._build_initial_translation_prompt(
        asset_name="body",
        chunk_id="body_0001",
        output_path=tmp_path / "b1.zh.md",
        artifact_instruction="inst",
        source_chunk="Normal sentence.",
    )
    assert "NEVER insert internal placeholders" in p_init
    assert "mark it clearly as [原文无法辨认/需核验]" not in p_init

    p_rep = wo._build_repair_translation_prompt(
        asset_name="body",
        chunk_id="body_0001",
        output_path=tmp_path / "b1.zh.md",
        artifact_instruction="inst",
        source_chunk="Normal sentence.",
        candidate_draft="旧译文。",
        validation=wo.TranslationValidationResult(is_valid=False, reason_code="ERR", summary="err"),
        repair_round=1,
    )
    assert "NEVER insert or retain internal placeholders" in p_rep

    p_rev = wo._build_translation_review_prompt(
        source_path=tmp_path / "src.md",
        full_translation_path=tmp_path / "full.md",
        captions_source_path=tmp_path / "cap_src.md",
        captions_translation_path=tmp_path / "cap_zh.md",
        review_path=tmp_path / "rev.md",
        shards={"src_body": [tmp_path / "s1.md"], "zh_body": [tmp_path / "z1.md"]},
    )
    assert "- **ACTION:** `REPLACE`" in p_rev and "- **ACTION:** `DELETE`" in p_rev
    assert "Flag ALL existing `[原文无法辨认/需核验]`" in p_rev

    raw = (
        "这是正常中文译文。\n\n"
        "<<<UNCERTAIN_SEGMENTS_JSON>>>\n"
        '[{"source_span": "y g g", "reason": "garbled", "status": "uncertain"}]\n'
        "<<<END_UNCERTAIN_SEGMENTS_JSON>>>"
    )
    clean_zh, unc = wo._split_translation_and_uncertain_segments(raw)
    assert clean_zh == "这是正常中文译文。"
    assert len(unc) == 1 and unc[0]["source_span"] == "y g g"
    assert wo._contains_internal_placeholder_markers("含[原文无法辨认/需核验]文本") is True
    assert wo._contains_internal_placeholder_markers("含[待确认]文本") is True
    assert wo._contains_internal_placeholder_markers(clean_zh) is False


def test_replace_delete_and_editorial_note_rejection(tmp_path: Path, monkeypatch) -> None:
    chunk_p = tmp_path / "body_0002.zh.md"
    chunk_p.write_text(
        "第一句正常译文。\n\n重复句内容。\n\n错误句旧译文。\n\n重复句内容。\n",
        encoding="utf-8",
    )
    review_md = (
        "TRANSLATION_STATUS: FAIL\n\n"
        "### Issue 1\n"
        "- **ACTION:** `DELETE`\n"
        "- **Location:** `zh_body_01.md`, line 3\n"
        "- **Original English sentence:** `Duplicate.`\n"
        "- **Current Chinese sentence:** `重复句内容。`\n"
        "- **Concrete error and reason:** duplicate\n"
        "- **Guidance:** DELETE_WHOLE_SENTENCE\n\n"
        "### Issue 2\n"
        "- **ACTION:** `REPLACE`\n"
        "- **Location:** `zh_body_01.md`, line 5\n"
        "- **Original English sentence:** `Correct sentence.`\n"
        "- **Current Chinese sentence:** `错误句旧译文。`\n"
        "- **Concrete error and reason:** mistranslation\n"
        "- **Guidance:** 改为正确中文句\n"
    )
    issues = wo._parse_reviewer_sentence_issues(review_md)
    assert [i["action"] for i in issues] == ["DELETE", "REPLACE"]

    worker_calls: list[str] = []

    class _FakeClient:
        def start_worker(self, **kwargs):
            worker_calls.append(kwargs["worker_slot"])
            return {"job_id": "job-1"}

        def wait_result(self, **kwargs):
            return {"state": "completed"}

        def job_result(self, **kwargs):
            # First call returns editorial instruction (must be rejected), second returns valid Chinese
            if len(worker_calls) == 1:
                return {"final_text": "（删除该重复句）"}
            return {"final_text": "正确中文新译文。"}

    monkeypatch.setattr(wo.core, "CLIENT", _FakeClient())
    monkeypatch.setattr(wo, "_throttle_worker_dispatch", lambda **kw: None)
    monkeypatch.setattr(wo, "_reconcile_worker_usage", lambda *a, **kw: None)

    (tmp_path / "translation_review_job.json").write_text(
        json.dumps({
            "state": "completed",
            "translation_dir": str(tmp_path.resolve()),
            "report_sha256": wo._sha256_bytes(review_md.encode("utf-8")),
            "input_signature": "sig-patch-2",
            "review_round": 0,
            "job_id": "job-rev-patch-2",
        }),
        encoding="utf-8",
    )
    res = wo._apply_sentence_level_review_repairs(
        project_root=str(tmp_path),
        translation_dir=tmp_path,
        issues=issues,
        body_records=[{"chunk_id": "body_0002", "output_path": str(chunk_p)}],
        translator_candidates=[{"model_id": "m1"}, {"model_id": "m2"}],
        catalog_source="test",
        allow_over_limit=False,
        timeout_seconds=30,
        review_report=review_md,
        expected_review_signature="sig-patch-2",
        expected_review_round=0,
    )
    # DELETE did NOT call Repair Worker; REPLACE called m1 (rejected editorial note) then m2 (accepted)
    assert len(worker_calls) == 2
    assert res["deleted_count"] == 1
    assert res["repaired_count"] == 1
    updated = chunk_p.read_text(encoding="utf-8")
    assert "（删除该重复句）" not in updated
    assert "正确中文新译文。" in updated
    assert updated.count("重复句内容。") == 1


def test_pdf_tail_pollution_visual_adjudication_keep_exclude_uncertain(tmp_path: Path, monkeypatch) -> None:
    import scripts.pdf_vision_fallback as pvf

    pdf_p = tmp_path / "paper.pdf"
    pdf_p.write_bytes(b"%PDF-1.4\n")
    src = (
        "## --- Page 9 ---\n"
        "H. Wu discloses support from NSFC [52472250].\n\n"
        "y\ng\ng,\ng\ng,\ndu.cn; s.j.zhang@cityu.edu.hk; ljin@mail.xjtu.edu.cn\n\n"
        "e-mail: zly0110@xjtu.edu.cn; wuhaijunnavy@xjtu.e\n"
    )
    spans = wo._detect_suspected_pdf_tail_spans(src)
    assert len(spans) == 2 and all(s["page_number"] == 9 for s in spans)

    monkeypatch.setattr(
        pvf,
        "adjudicate_pdf_page_suspected_spans",
        lambda **kw: {
            "status": "COMPLETED",
            "judgments": [
                {"span_id": spans[0]["span_id"], "decision": "EXCLUDE", "page": 9},
                {"span_id": spans[1]["span_id"], "decision": "UNCERTAIN", "page": 9},
            ],
        },
    )
    filtered, adj = wo._adjudicate_and_filter_pdf_tail_pollution(
        source_text=src,
        pdf_path=pdf_p,
        translation_dir=tmp_path,
        project_root=str(tmp_path),
    )
    assert filtered == src
    assert adj["excluded_span_ids"] == []
    assert adj["vision_flagged_exclude_ids"] == [spans[0]["span_id"]]
    # UNCERTAIN span and normal funding prose are preserved without regex deletion
    assert "H. Wu discloses support from NSFC [52472250]." in filtered
    assert "wuhaijunnavy@xjtu.e" in filtered


def test_adjudicate_pdf_page_suspected_spans_real_render_integration(tmp_path: Path, monkeypatch) -> None:
    import fitz
    import scripts.pdf_vision_fallback as pvf

    real_pdf = Path(r"E:\Agent\WeChat\data\literature_cache\10_1038_s41467-026-79625-z\paper.pdf")
    if real_pdf.is_file():
        pdf_p = real_pdf
        target_pg = 9
    else:
        pdf_p = tmp_path / "sample.pdf"
        doc = fitz.open()
        for _ in range(9):
            p = doc.new_page()
            p.insert_text((72, 72), "Sample page body text.")
        doc.save(str(pdf_p))
        doc.close()
        target_pg = 9

    captured_pngs: list[Path] = []

    def _fake_invoke(**kwargs):
        png = Path(kwargs["png_path"])
        captured_pngs.append(png)
        assert png.is_file() and png.stat().st_size > 1000
        return {
            "assistant_text": (
                '{"judgments": ['
                '{"span_id": "s_excl", "decision": "EXCLUDE", "page": 9, "evidence": "margin", "reason": "footer"},'
                '{"span_id": "s_keep", "decision": "KEEP", "page": 9, "evidence": "body", "reason": "valid"},'
                '{"span_id": "s_unc", "decision": "UNCERTAIN", "page": 9, "evidence": "", "reason": "unclear"}'
                "]}"
            ),
            "elapsed_s": 0.1,
            "session_id": "s1",
        }

    monkeypatch.setattr(pvf, "select_vision_candidates", lambda **kw: [{"model_id": "hy4-flash-free"}])
    monkeypatch.setattr(pvf, "invoke_vision_model", _fake_invoke)
    monkeypatch.setattr(pvf, "record_vision_outcome", lambda **kw: None)

    out_dir = tmp_path / "render_out"
    res = pvf.adjudicate_pdf_page_suspected_spans(
        pdf_path=pdf_p,
        suspected_spans=[
            {"span_id": "s_excl", "page_number": target_pg, "text": "y\ng\ng,"},
            {"span_id": "s_keep", "page_number": target_pg, "text": "Funding prose."},
            {"span_id": "s_unc", "page_number": target_pg, "text": "e-mail: a@b.c"},
        ],
        out_dir=out_dir,
        models=[{"model_id": "hy4-flash-free"}],
        policy={},
        project_root=tmp_path,
    )
    assert res["status"] == "COMPLETED"
    assert len(captured_pngs) == 1
    assert captured_pngs[0].name == f"pdf_span_p{target_pg}_page_{target_pg:02d}_250dpi.png"
    dec_map = {j["span_id"]: j["decision"] for j in res["judgments"]}
    assert dec_map == {"s_excl": "EXCLUDE", "s_keep": "KEEP", "s_unc": "UNCERTAIN"}


def test_glossary_and_pending_conflicts_injected_across_all_prompts(tmp_path: Path) -> None:
    from scripts import pdf_vision_fallback as pvf
    from scripts import translation_context as tc

    ctx = {
        "schema_version": 1,
        "context_version": 2,
        "paper_meta": {"doi": "10.1038/s41467-026-79625-z", "journal": "Nat Commun", "title": "Dielectric ES"},
        "glossary": [
            {
                "source_term": "Dielectric energy-storage",
                "abbreviation": "ES",
                "target_term": "介电储能_SENTINEL",
                "trust_level": tc.TRUST_REVIEWER_APPROVED,
                "conflicts": [
                    {"proposed_target": "电致伸缩_SENTINEL", "chunk_id": "body_0002", "status": "pending_review"}
                ],
            }
        ],
    }
    ctx_file = tmp_path / "translation_context.json"
    ctx_file.write_text(json.dumps(ctx, ensure_ascii=False, indent=2), encoding="utf-8")

    brief = wo._require_context_brief(ctx, translation_dir=tmp_path, context_translation_enabled=True, asset_name="body")
    assert str(ctx_file.resolve()) in brief
    assert "介电储能_SENTINEL" not in brief
    assert "电致伸缩_SENTINEL" not in brief

    review_brief = wo._require_context_brief(
        ctx, translation_dir=tmp_path, context_translation_enabled=True, asset_name="review", include_pending_conflicts=True
    )
    assert str(ctx_file.resolve()) in review_brief
    assert "pending_review" in review_brief
    assert "介电储能_SENTINEL" not in review_brief
    assert "电致伸缩_SENTINEL" not in review_brief

    rep_prompt = wo._build_repair_translation_prompt(
        asset_name="body",
        chunk_id="body_0002",
        output_path=tmp_path / "b2.md",
        artifact_instruction="inst",
        source_chunk="ES capacitors",
        candidate_draft="电致伸缩电容器",
        validation=tv.validate_translation_chunk("ES capacitors", "电致伸缩电容器"),
        repair_round=1,
        context_brief=brief,
    )
    assert str(ctx_file.resolve()) in rep_prompt
    assert "介电储能_SENTINEL" not in rep_prompt

    sent_prompt = wo._build_sentence_repair_prompt(
        issue_id="issue_1",
        original_en="ES performance",
        current_zh="电致伸缩性能。",
        reason="ES term error",
        guidance="Fix ES term",
        surrounding_context="...",
        context_brief=brief,
    )
    assert str(ctx_file.resolve()) in sent_prompt
    assert "介电储能_SENTINEL" not in sent_prompt

    vis_prompt = pvf._build_vision_prompt("start", "end", context_brief=brief)
    assert str(ctx_file.resolve()) in vis_prompt
    assert "介电储能_SENTINEL" not in vis_prompt

    rev_prompt = wo._build_translation_review_prompt(
        source_path=tmp_path / "src.md",
        full_translation_path=tmp_path / "zh.md",
        captions_source_path=tmp_path / "cap_src.md",
        captions_translation_path=tmp_path / "cap_zh.md",
        review_path=tmp_path / "rev.md",
        shards={"src_body": [], "zh_body": [], "src_captions": [], "zh_captions": []},
        context_brief=review_brief,
        programmatic_evidence="- DOI Mismatch Evidence: 10.1038/s41467026-79625-z",
    )
    assert str(ctx_file.resolve()) in rev_prompt
    assert "介电储能_SENTINEL" not in rev_prompt
    assert "电致伸缩_SENTINEL" not in rev_prompt
    assert "PROGRAMMATIC ANOMALY EVIDENCE" in rev_prompt


def test_require_context_brief_fail_closed_on_missing_or_corrupt(tmp_path: Path) -> None:
    import pytest

    with pytest.raises(RuntimeError, match="Context Translation Fail-Closed"):
        wo._require_context_brief(None, translation_dir=tmp_path, context_translation_enabled=True)

    (tmp_path / "translation_context.json").write_text("{bad json", encoding="utf-8")
    with pytest.raises(RuntimeError, match="Context Translation Fail-Closed"):
        wo._require_context_brief(None, translation_dir=tmp_path, context_translation_enabled=True)


def test_pdf_tail_and_doi_evidence_do_not_bypass_reviewer(tmp_path: Path, monkeypatch) -> None:
    run_dir = tmp_path / "run_1"
    ext_dir = run_dir / "extracted"
    tr_dir = run_dir / "translation"
    ext_dir.mkdir(parents=True)
    tr_dir.mkdir(parents=True)
    bundle_p = ext_dir / "full_paper_bundle.json"
    bundle_p.write_text(json.dumps({"doi": None}), encoding="utf-8")
    (run_dir / "source_context.json").write_text(
        json.dumps({"doi": "10.1038/s41467-026-79625-z"}), encoding="utf-8"
    )
    (run_dir / "paper.pdf").write_bytes(b"%PDF-1.4\n")

    assert wo._resolve_canonical_doi(bundle_p, bundle={"doi": None}) == "10.1038/s41467-026-79625-z"

    diag_dir = tr_dir / "diagnostics"
    diag_dir.mkdir(parents=True)
    src = (
        "## --- Page 9 ---\n"
        "Valid text.\n"
        "y\ng\ng,\ng\ng,\ndu.cn; s.j.zhang@cityu.edu.hk\n"
        "e-mail: zly0110@xjtu.edu.cn; wuhaijunnavy@xjtu.e"
    )
    (diag_dir / "pdf_span_adjudication.json").write_text(
        json.dumps({
            "source_sha256": wo._sha256_bytes(src.encode("utf-8")),
            "status": "COMPLETED",
            "judgments": [{"span_id": "tail_vert_p9_L3", "decision": "EXCLUDE", "reason": "margin"}],
        }),
        encoding="utf-8",
    )
    returned_src, adj = wo._adjudicate_and_filter_pdf_tail_pollution(
        source_text=src,
        pdf_path=run_dir / "paper.pdf",
        translation_dir=tr_dir,
        project_root=str(tmp_path),
    )
    assert returned_src == src
    assert adj["evidence_only"] is True
    assert adj["excluded_span_ids"] == []

    ev = wo._collect_translation_anomalies_evidence(
        source_text=src,
        translated_body="参考 DOI 10.1038/s41467026-79625-z。[原文无法辨认/需核验]",
        translated_captions="",
        canonical_doi="10.1038/s41467-026-79625-z",
        pdf_tail_adj=adj,
    )
    assert "DOI Mismatch Evidence" in ev
    assert "10.1038/s41467026-79625-z" in ev
    assert "PDF Margin/Tail Vision Evidence" in ev
    assert "Detected Internal Placeholders" in ev


def test_round3_executes_both_replace_and_delete_without_round4(tmp_path: Path, monkeypatch) -> None:
    run_dir = tmp_path / "run_r3"
    ext_dir = run_dir / "extracted"
    tr_dir = run_dir / "translation"
    sec_dir = tr_dir / "sections"
    ext_dir.mkdir(parents=True)
    sec_dir.mkdir(parents=True)

    src_text = "ES improves performance.\n\nNoisy margin text."
    (ext_dir / "full_text_extracted.md").write_text(src_text, encoding="utf-8")
    bundle_p = ext_dir / "full_paper_bundle.json"
    bundle_p.write_text(json.dumps({"doi": "10.1038/s41467-026-79625-z", "figures": []}), encoding="utf-8")

    chunk_path = sec_dir / "body_0001.zh.md"
    chunk_path.write_text("电致伸缩（ES）提升了性能。页尾噪声句子。", encoding="utf-8")
    src_sha = wo._sha256_bytes(src_text.encode("utf-8"))
    cap_sha = wo._sha256_bytes(b"")
    body_records = [{
        "chunk_id": "body_0001",
        "input_sha256": src_sha,
        "output_path": str(chunk_path),
        "output_sha256": wo._sha256_bytes(chunk_path.read_bytes()),
        "state": "complete",
        "complete": True,
        "model_id": "m1",
    }]

    monkeypatch.setenv("WECHAT_TRANSLATION_REVIEW_MAX_ROUNDS", "0")
    review_calls: list[int] = []

    def fake_start_worker(**kwargs):
        role = kwargs["role"]
        if role == "reviewer":
            review_calls.append(1)
            Path(kwargs["result_path"]).write_text(
                "TRANSLATION_STATUS: FAIL\n\n"
                "### Issue 1\n"
                "- **ACTION:** `REPLACE`\n"
                "- **Location:** body_zh_01.md line 1\n"
                "- **Original English sentence:** \"ES improves performance.\"\n"
                "- **Current Chinese sentence:** \"电致伸缩（ES）提升了性能。\"\n"
                "- **Concrete error and reason:** ES means 介电储能.\n"
                "- **Guidance:** Replace 电致伸缩 with 介电储能.\n\n"
                "### Issue 2\n"
                "- **ACTION:** `DELETE`\n"
                "- **Location:** body_zh_01.md line 1\n"
                "- **Original English sentence:** \"Noisy margin text.\"\n"
                "- **Current Chinese sentence:** \"页尾噪声句子。\"\n"
                "- **Concrete error and reason:** Margin artifact.\n"
                "- **Guidance:** DELETE_WHOLE_SENTENCE\n",
                encoding="utf-8",
            )
            return {"job_id": f"rev-{len(review_calls)}", "session_id": "s-rev"}
        return {"job_id": "rep-1", "session_id": "s-rep"}

    fake_client = SimpleNamespace(
        start_worker=fake_start_worker,
        wait_result=lambda **kw: {"state": "completed", "session_id": "s"},
        job_result=lambda **kw: {
            "state": "completed",
            "session_id": "s",
            "final_text": "介电储能（ES）提升了性能。",
            "usage": {},
        },
    )

    monkeypatch.setattr(wo, "HAS_OPENCODE", True)
    monkeypatch.setattr(wo.core, "CLIENT", fake_client)
    monkeypatch.setattr(wo, "_translate_text_asset", lambda **kw: (chunk_path.read_text(encoding="utf-8"), body_records))
    monkeypatch.setattr(wo, "_reconcile_worker_usage", lambda *a, **kw: None)
    monkeypatch.setattr(wo, "_record_model_attempt", lambda *a, **kw: None)
    monkeypatch.setattr(wo, "_throttle_worker_dispatch", lambda **kw: None)

    res = wo.run_full_translation_worker(
        project_root=str(tmp_path),
        paper_bundle_path=bundle_p,
        translator_candidates=[{"model_id": "m1"}],
        reviewer_candidates=[{"model_id": "r1"}],
        catalog_source="test",
        context_translation_enabled=True,
    )
    assert res["success"] is True
    assert len(review_calls) == 1
    final_body = (tr_dir / "full_translation.md").read_text(encoding="utf-8")
    assert "介电储能（ES）提升了性能。" in final_body
    assert "页尾噪声句子。" not in final_body
    assert "电致伸缩" not in final_body
    manifest = json.loads((tr_dir / "translation_manifest.json").read_text(encoding="utf-8"))
    assert manifest["review_status"] == "PASS"
    assert manifest["round3_repair_summary"]["repaired_count"] == 1
    assert manifest["round3_repair_summary"]["deleted_count"] == 1


def test_parse_reviewer_sentence_issues_supports_h2_and_headingless() -> None:
    h2_report = (
        "TRANSLATION_STATUS: FAIL\n\n"
        "## Issue 1\n"
        "- **ACTION:** DELETE\n"
        "- **Location:** zh_body_02.md, line 10\n"
        "- **Original English sentence:** N/A\n"
        "- **Current Chinese sentence:** \"ells\"\n"
        "- **Concrete error and reason:** artifact\n"
        "- **Guidance:** DELETE_WHOLE_SENTENCE\n\n"
        "## Issue 2\n"
        "- **ACTION:** REPLACE\n"
        "- **Location:** zh_body_02.md, line 15\n"
        "- **Original English sentence:** \"Test.\"\n"
        "- **Current Chinese sentence:** \"测试。\"\n"
        "- **Concrete error and reason:** wrong\n"
        "- **Guidance:** fix\n"
    )
    val_h2 = wo._validate_reviewer_report(h2_report)
    assert val_h2["status"] == "INVALID"
    assert wo._parse_reviewer_sentence_issues(h2_report) == []

    headingless_report = (
        "TRANSLATION_STATUS: FAIL\n\n"
        "- **ACTION:** DELETE\n"
        "  **Location:** `zh_body_02.md`, line 10\n"
        "  **Original English sentence:** \"N/A\"\n"
        "  **Current Chinese sentence:** \"ells\"\n"
        "  **Concrete error and reason:** artifact\n"
        "  **Guidance:** DELETE_WHOLE_SENTENCE\n\n"
        "- **ACTION:** REPLACE\n"
        "  **Location:** `zh_captions_01.md`, line 11\n"
        "  **Original English sentence:** \"Near-ambient operation.\"\n"
        "  **Current Chinese sentence:** \"近常温运行。\"\n"
        "  **Concrete error and reason:** term\n"
        "  **Guidance:** 近环境条件运行\n"
    )
    val_hl = wo._validate_reviewer_report(headingless_report)
    assert val_hl["status"] == "INVALID"
    assert wo._parse_reviewer_sentence_issues(headingless_report) == []


