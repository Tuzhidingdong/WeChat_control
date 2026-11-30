from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from scripts import opencode_cli_runner as ocr
from scripts import pdf_vision_fallback as pvf
from scripts import translation_context as tc
from scripts import translation_validator as tv
from scripts import worker_orchestrator as wo


# ---------------------------------------------------------------------------
# A. Reviewer fixed format, strict validation & format-reoutput tests
# ---------------------------------------------------------------------------

def test_reviewer_validator_accepts_canonical_pass_and_fail_and_rejects_malformed() -> None:
    pass_res = wo._validate_reviewer_report("TRANSLATION_STATUS: PASS\n\nAll shards verified.\n")
    assert pass_res["status"] == "VALID_PASS"
    assert pass_res["issues"] == []

    bad_pass = wo._validate_reviewer_report(
        "TRANSLATION_STATUS: PASS\n\n### Issue 1\n- **ACTION:** REPLACE\n"
    )
    assert bad_pass["status"] == "INVALID"

    # Historical task-1778 style (## Issue) must be rejected
    task_1778_style = (
        "TRANSLATION_STATUS: FAIL\n\n"
        "## Issue 1\n"
        "- **ACTION:** DELETE\n"
        "- **Location:** zh_body_02.md, line 10\n"
        "- **Original English sentence:** \"N/A\"\n"
        "- **Current Chinese sentence:** \"ells\"\n"
        "- **Concrete error and reason:** PDF fragment.\n"
        "- **Guidance:** DELETE_WHOLE_SENTENCE\n"
    )
    res_1778 = wo._validate_reviewer_report(task_1778_style)
    assert res_1778["status"] == "INVALID"
    assert any("heading level" in e for e in res_1778["errors"])
    assert wo._parse_reviewer_sentence_issues(task_1778_style) == []

    # Historical task-1879 style (missing leading '- ' on Location/etc.) must be rejected
    task_1879_style = (
        "TRANSLATION_STATUS: FAIL\n\n"
        "- **ACTION:** REPLACE\n"
        "  **Location:** `zh_captions_01.md`, line 11\n"
        "  **Original English sentence:** \"Near-ambient operation.\"\n"
        "  **Current Chinese sentence:** \"近常温运行。\"\n"
        "  **Concrete error and reason:** Term mismatch.\n"
        "  **Guidance:** 近环境条件运行。\n"
    )
    res_1879 = wo._validate_reviewer_report(task_1879_style)
    assert res_1879["status"] == "INVALID"
    assert wo._parse_reviewer_sentence_issues(task_1879_style) == []

    # Truncated / missing Guidance must be rejected
    truncated = (
        "TRANSLATION_STATUS: FAIL\n\n"
        "### Issue 1\n"
        "- **ACTION:** REPLACE\n"
        "- **Location:** zh_body_01.md, line 3\n"
        "- **Original English sentence:** \"Test.\"\n"
        "- **Current Chinese sentence:** \"测试。\"\n"
        "- **Concrete error and reason:** Truncated...\n"
    )
    res_trunc = wo._validate_reviewer_report(truncated)
    assert res_trunc["status"] == "INVALID"
    assert any("Guidance" in e for e in res_trunc["errors"])

    # Canonical FAIL format must pass validation
    canonical = (
        "TRANSLATION_STATUS: FAIL\n\n"
        "### Issue 1\n"
        "- **ACTION:** REPLACE\n"
        "- **Location:** zh_body_01.md, line 1\n"
        "- **Original English sentence:** \"ES improves performance.\"\n"
        "- **Current Chinese sentence:** \"电致伸缩提升了性能。\"\n"
        "- **Concrete error and reason:** ES means 介电储能.\n"
        "- **Guidance:** Replace 电致伸缩 with 介电储能.\n"
    )
    res_ok = wo._validate_reviewer_report(canonical)
    assert res_ok["status"] == "VALID_FAIL"
    assert len(res_ok["issues"]) == 1
    assert res_ok["issues"][0]["action"] == "REPLACE"


def test_reviewer_invalid_format_triggers_reoutput_then_succeeds(tmp_path: Path, monkeypatch) -> None:
    run_dir = tmp_path / "run_reformat"
    ext_dir = run_dir / "extracted"
    tr_dir = run_dir / "translation"
    sec_dir = tr_dir / "sections"
    ext_dir.mkdir(parents=True)
    sec_dir.mkdir(parents=True)

    src_text = "ES improves performance."
    (ext_dir / "full_text_extracted.md").write_text(src_text, encoding="utf-8")
    bundle_p = ext_dir / "full_paper_bundle.json"
    bundle_p.write_text(json.dumps({"doi": "10.1038/s41467-026-79393-w", "figures": []}), encoding="utf-8")

    chunk_path = sec_dir / "body_0001.zh.md"
    chunk_path.write_text("电致伸缩提升了性能。", encoding="utf-8")
    body_records = [{
        "chunk_id": "body_0001",
        "input_sha256": wo._sha256_bytes(src_text.encode("utf-8")),
        "output_path": str(chunk_path),
        "output_sha256": wo._sha256_bytes(chunk_path.read_bytes()),
        "state": "complete",
        "complete": True,
        "model_id": "m1",
    }]

    monkeypatch.setenv("WECHAT_TRANSLATION_REVIEW_MAX_ROUNDS", "1")
    worker_slots: list[str] = []

    def fake_start_worker(**kwargs):
        slot = kwargs["worker_slot"]
        role = kwargs["role"]
        worker_slots.append(slot)
        if slot.startswith("translation_review_reformat"):
            return {"job_id": "rev-reformat-1", "session_id": "s-rev-1"}
        if role == "reviewer":
            rev_count = len([s for s in worker_slots if not s.startswith("translation_review_reformat") and "sentence_repair" not in s])
            if rev_count == 1:
                # Round 1 initial Reviewer returns task-1879 invalid format
                Path(kwargs["result_path"]).write_text(
                    "TRANSLATION_STATUS: FAIL\n\n"
                    "- **ACTION:** REPLACE\n"
                    "  **Location:** zh_body_01.md line 1\n"
                    "  **Original English sentence:** \"ES improves performance.\"\n"
                    "  **Current Chinese sentence:** \"电致伸缩提升了性能。\"\n"
                    "  **Concrete error and reason:** Term error.\n"
                    "  **Guidance:** Use 介电储能.\n",
                    encoding="utf-8",
                )
                return {"job_id": "rev-invalid-1", "session_id": "s-rev-1"}
            # Round 2 Reviewer passes
            Path(kwargs["result_path"]).write_text("TRANSLATION_STATUS: PASS\n", encoding="utf-8")
            return {"job_id": "rev-pass-2", "session_id": "s-rev-2"}
        return {"job_id": f"rep-{len(worker_slots)}", "session_id": "s-rep"}

    def fake_job_result(**kwargs):
        jid = kwargs["job_id"]
        if jid == "rev-reformat-1":
            return {
                "state": "completed",
                "session_id": "s-rev-1",
                "final_text": (
                    "TRANSLATION_STATUS: FAIL\n\n"
                    "### Issue 1\n"
                    "- **ACTION:** REPLACE\n"
                    "- **Location:** zh_body_01.md line 1\n"
                    "- **Original English sentence:** \"ES improves performance.\"\n"
                    "- **Current Chinese sentence:** \"电致伸缩提升了性能。\"\n"
                    "- **Concrete error and reason:** Term error.\n"
                    "- **Guidance:** Use 介电储能.\n"
                ),
                "usage": {},
            }
        if jid.startswith("rep-"):
            return {"state": "completed", "final_text": "介电储能提升了性能。", "usage": {}}
        return {"state": "completed", "usage": {}}

    fake_client = SimpleNamespace(
        start_worker=fake_start_worker,
        wait_result=lambda **kw: {"state": "completed", "session_id": "s-rev-1"},
        job_result=fake_job_result,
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
    assert any(s.startswith("translation_review_reformat") for s in worker_slots)
    assert (tr_dir / "translation_review_invalid_r1_a1.md").is_file()
    assert (tr_dir / "translation_review_format_error_r1_a1.json").is_file()
    assert "介电储能提升了性能。" in (tr_dir / "full_translation.md").read_text(encoding="utf-8")


def test_reviewer_persistent_invalid_format_fails_explicitly_never_zero_issues(tmp_path: Path, monkeypatch) -> None:
    run_dir = tmp_path / "run_bad_fmt"
    ext_dir = run_dir / "extracted"
    tr_dir = run_dir / "translation"
    sec_dir = tr_dir / "sections"
    ext_dir.mkdir(parents=True)
    sec_dir.mkdir(parents=True)

    src_text = "ES improves performance."
    (ext_dir / "full_text_extracted.md").write_text(src_text, encoding="utf-8")
    bundle_p = ext_dir / "full_paper_bundle.json"
    bundle_p.write_text(json.dumps({"doi": "10.1038/s41467-026-79393-w", "figures": []}), encoding="utf-8")

    chunk_path = sec_dir / "body_0001.zh.md"
    chunk_path.write_text("电致伸缩提升了性能。", encoding="utf-8")
    body_records = [{
        "chunk_id": "body_0001",
        "input_sha256": wo._sha256_bytes(src_text.encode("utf-8")),
        "output_path": str(chunk_path),
        "output_sha256": wo._sha256_bytes(chunk_path.read_bytes()),
        "state": "complete",
        "complete": True,
        "model_id": "m1",
    }]

    def fake_start_worker(**kwargs):
        if kwargs["role"] == "reviewer" and not kwargs["worker_slot"].startswith("translation_review_reformat"):
            Path(kwargs["result_path"]).write_text("TRANSLATION_STATUS: FAIL\n\n## Issue 1\nBroken output\n", encoding="utf-8")
            return {"job_id": "rev-bad", "session_id": "s-bad"}
        return {"job_id": "rev-still-bad", "session_id": "s-bad"}

    fake_client = SimpleNamespace(
        start_worker=fake_start_worker,
        wait_result=lambda **kw: {"state": "completed", "session_id": "s-bad"},
        job_result=lambda **kw: {"state": "completed", "final_text": "Still broken ## Issue 1", "usage": {}},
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
    assert res["success"] is False
    assert "format" in str(res.get("error") or "").lower()
    assert (tr_dir / "translation_review_invalid_r1_a1.md").is_file()
    assert (tr_dir / "translation_review_reformat_invalid_r1_a1.md").is_file()


# ---------------------------------------------------------------------------
# B. Content-modification authority & provenance non-mutation tests
# ---------------------------------------------------------------------------

def test_provenance_gate_never_mutates_body_file_and_records_evidence(tmp_path: Path, monkeypatch) -> None:
    import scripts.provenance_gate as pg

    src_text = (
        "Measured voltage was 5 V in the first cycle, and the specific capacitance remained stable "
        "over 1000 charge-discharge cycles without structural degradation."
    )
    translated_zh = (
        "在第一次循环中测得电压为 5 V，并且在 1000 次充放电循环内比电容保持稳定，未发生结构退化。"
    )
    fake_pg_res = pg.ProvenanceGateResult(
        gate_version="v1",
        status="PROVENANCE_UNVERIFIED",
        final_translated_text="【程序擅自改写的正文】",
        source_sha256="src_sha",
        input_translation_sha256="in_sha",
        final_translation_sha256="mut_sha",
        matched_count=0,
        warnings=["unverified_number:999"],
        modified=True,
    )
    monkeypatch.setattr(pg, "is_provenance_gate_enabled", lambda: True)
    monkeypatch.setattr(pg, "build_paper_provenance_index", lambda *a, **kw: SimpleNamespace())
    monkeypatch.setattr(pg, "run_provenance_gate", lambda **kw: fake_pg_res)

    sec_dir = tmp_path / "sections"
    sec_dir.mkdir(parents=True, exist_ok=True)
    chunk_file = sec_dir / f"body_0001_{wo._sha256_bytes(src_text.encode('utf-8'))[:10]}.zh.md"

    def _pg_start_worker(**kw):
        chunk_file.write_text(translated_zh, encoding="utf-8")
        return {"job_id": "tr-pg-1", "session_id": "s-pg-1"}

    fake_client = SimpleNamespace(
        start_worker=_pg_start_worker,
        wait_result=lambda **kw: {"state": "completed", "session_id": "s-pg-1"},
        job_result=lambda **kw: {"state": "completed", "final_text": translated_zh, "usage": {}},
    )
    monkeypatch.setattr(wo.core, "CLIENT", fake_client)
    monkeypatch.setattr(wo, "worker_artifact_is_usable", lambda *a, **kw: True)
    monkeypatch.setattr(wo, "_reconcile_worker_usage", lambda *a, **kw: None)
    monkeypatch.setattr(wo, "_record_model_attempt", lambda *a, **kw: None)
    monkeypatch.setattr(wo, "_throttle_worker_dispatch", lambda **kw: None)

    full_zh, records = wo._translate_text_asset(
        project_root=str(tmp_path),
        translation_dir=tmp_path,
        output_dir=tmp_path / "sections",
        asset_name="body",
        source_text=src_text,
        model_candidates=[{"model_id": "m1"}],
        catalog_source="test",
        allow_over_limit=False,
        timeout_seconds=60,
        context_translation_enabled=False,
    )

    assert "【程序擅自改写的正文】" not in full_zh
    assert translated_zh in full_zh
    out_path = Path(records[0]["output_path"])
    assert "【程序擅自改写的正文】" not in out_path.read_text(encoding="utf-8")
    assert records[0]["provenance_gate"]["evidence_only"] is True
    assert records[0]["provenance_gate"]["body_mutated_by_program"] is False
    assert records[0]["needs_spot_check"] is True


def test_apply_sentence_repairs_writes_audit_log(tmp_path: Path, monkeypatch) -> None:
    chunk_p = tmp_path / "body_0001.zh.md"
    chunk_p.write_text("第一句正确。第二句有误。", encoding="utf-8")
    rev_report = (
        "TRANSLATION_STATUS: FAIL\n\n"
        "### Issue 1\n"
        "- **ACTION:** REPLACE\n"
        "- **Location:** zh_body_01.md line 1\n"
        "- **Original English sentence:** \"Second sentence is right.\"\n"
        "- **Current Chinese sentence:** \"第二句有误。\"\n"
        "- **Concrete error and reason:** Mistranslation.\n"
        "- **Guidance:** Translate as 第二句正确。\n"
    )
    issues = wo._parse_reviewer_sentence_issues(rev_report)
    fake_client = SimpleNamespace(
        start_worker=lambda **kw: {"job_id": "job-aud-1"},
        wait_result=lambda **kw: {"state": "completed"},
        job_result=lambda **kw: {"state": "completed", "final_text": "第二句正确。", "usage": {}},
    )
    monkeypatch.setattr(wo.core, "CLIENT", fake_client)
    monkeypatch.setattr(wo, "_throttle_worker_dispatch", lambda **kw: None)
    monkeypatch.setattr(wo, "_reconcile_worker_usage", lambda *a, **kw: None)

    (tmp_path / "translation_review_job.json").write_text(
        json.dumps({
            "state": "completed",
            "translation_dir": str(tmp_path.resolve()),
            "report_sha256": wo._sha256_bytes(rev_report.encode("utf-8")),
            "input_signature": "sig-aud-1",
            "review_round": 0,
            "job_id": "rev-aud-1",
        }),
        encoding="utf-8",
    )
    res = wo._apply_sentence_level_review_repairs(
        project_root=str(tmp_path),
        translation_dir=tmp_path,
        issues=issues,
        body_records=[{"chunk_id": "body_0001", "output_path": str(chunk_p)}],
        translator_candidates=[{"model_id": "m1"}],
        catalog_source="test",
        allow_over_limit=False,
        timeout_seconds=60,
        review_report=rev_report,
        expected_review_signature="sig-aud-1",
        expected_review_round=0,
    )
    assert res["repaired_count"] == 1
    audit_path = tmp_path / "review_edit_audit.jsonl"
    assert audit_path.is_file()
    entry = json.loads(audit_path.read_text(encoding="utf-8").strip())
    assert entry["authorized_by"] == "reviewer"
    assert entry["issue_id"] == "iss_001"
    assert entry["action"] == "REPLACE"
    assert entry["repair_job_id"] == "job-aud-1"


def test_arbitrary_unvalidated_issue_id_rejected_without_mutating_chunk(tmp_path: Path, monkeypatch) -> None:
    chunk_p = tmp_path / "body_0001.zh.md"
    orig_text = "第一句正确。第二句有误。"
    chunk_p.write_text(orig_text, encoding="utf-8")

    # Hand-crafted issue dict NOT produced by _validate_reviewer_report / _parse_reviewer_sentence_issues
    forged_issues = [{
        "issue_id": "forged_999",
        "action": "DELETE",
        "location": "zh_body_01.md line 1",
        "original_en": "Second sentence.",
        "current_zh": "第二句有误。",
        "reason": "Forged bypass attempt.",
        "guidance": "DELETE_WHOLE_SENTENCE",
    }]

    with pytest.raises(RuntimeError, match="Authority Violation"):
        wo._apply_sentence_level_review_repairs(
            project_root=str(tmp_path),
            translation_dir=tmp_path,
            issues=forged_issues,
            body_records=[{"chunk_id": "body_0001", "output_path": str(chunk_p)}],
            translator_candidates=[{"model_id": "m1"}],
            catalog_source="test",
            allow_over_limit=False,
            timeout_seconds=60,
        )
    assert chunk_p.read_text(encoding="utf-8") == orig_text


def test_real_historical_acsnano_legacy_review_rejected_as_invalid() -> None:
    hist_path = Path("data/literature_cache/10_1021_acsnano_6c18349/translation/translation_review.round3_recovery_fail.md")
    if not hist_path.is_file():
        pytest.skip("Historical ACNano review artifact not present")
    val = wo._validate_reviewer_report(hist_path.read_text(encoding="utf-8"))
    assert val["status"] == "INVALID"
    assert wo._parse_reviewer_sentence_issues(hist_path.read_text(encoding="utf-8")) == []


def test_mismatched_issue_against_review_report_rejected(tmp_path: Path) -> None:
    chunk_p = tmp_path / "body_0001.zh.md"
    orig_text = "第一句正确。第二句有误。"
    chunk_p.write_text(orig_text, encoding="utf-8")

    valid_report = (
        "TRANSLATION_STATUS: FAIL\n\n"
        "### Issue 1\n"
        "- **ACTION:** DELETE\n"
        "- **Location:** zh_body_01.md line 1\n"
        "- **Original English sentence:** \"First.\"\n"
        "- **Current Chinese sentence:** \"第一句正确。\"\n"
        "- **Concrete error and reason:** Test.\n"
        "- **Guidance:** DELETE_WHOLE_SENTENCE\n"
    )
    mismatched_issues = [{
        "issue_id": "iss_001",
        "action": "DELETE",
        "location": "zh_body_01.md line 1",
        "original_en": "Second.",
        "current_zh": "第二句有误。",
        "reason": "Cross-report mismatch",
        "guidance": "DELETE_WHOLE_SENTENCE",
        "_reviewer_validated": True,
    }]
    with pytest.raises(RuntimeError, match="Authority Violation"):
        wo._apply_sentence_level_review_repairs(
            project_root=str(tmp_path),
            translation_dir=tmp_path,
            issues=mismatched_issues,
            body_records=[{"chunk_id": "body_0001", "output_path": str(chunk_p)}],
            translator_candidates=[{"model_id": "m1"}],
            catalog_source="test",
            allow_over_limit=False,
            timeout_seconds=60,
            review_report=valid_report,
        )
    assert chunk_p.read_text(encoding="utf-8") == orig_text


def test_invoke_vision_model_allows_glossary_read_and_uses_translator_agent(tmp_path: Path, monkeypatch) -> None:
    import subprocess

    repo_root = Path(__file__).resolve().parent.parent
    png_p = tmp_path / "page1.png"
    png_p.write_bytes(b"\x89PNG\r\n\x1a\n")
    out_dir = tmp_path / "vision_out"
    out_dir.mkdir(parents=True)

    captured: dict[str, object] = {}

    class _FakeProc:
        returncode = 0

        def wait(self, timeout=None):
            return 0

    def _fake_popen(cmd, **kwargs):
        captured["cmd"] = list(cmd)
        captured["cwd"] = kwargs.get("cwd")
        captured["env"] = dict(kwargs.get("env") or {})
        return _FakeProc()

    monkeypatch.setattr(pvf, "resolve_opencode_exe", lambda: "opencode.exe")
    monkeypatch.setattr(subprocess, "Popen", _fake_popen)

    pvf.invoke_vision_model(
        model_id="hungerg-free",
        png_path=png_p,
        project_root=repo_root,
        out_dir=out_dir,
        sub_id="sub_01",
        prompt="Read translation_context.json",
        timeout_seconds=30,
    )

    cmd = captured["cmd"]
    assert "--agent" in cmd
    assert cmd[cmd.index("--agent") + 1] == "wechat-translator"
    assert captured["cwd"] == str(repo_root)
    cfg = json.loads(captured["env"]["OPENCODE_CONFIG_CONTENT"])
    perms = {(p["action"], p["resource"], p["effect"]) for p in cfg["permissions"]}
    assert ("*", "*", "deny") in perms
    assert ("external_directory", "*", "deny") in perms
    assert ("read", "**/translation_context.json", "allow") in perms
    assert ("read", "translation_context.json", "allow") in perms


# ---------------------------------------------------------------------------
# E. Unforgeable Reviewer Authorization & Full-Issue Binding Attack Tests (A-J)
# ---------------------------------------------------------------------------

def _sample_valid_fail_report() -> str:
    return (
        "TRANSLATION_STATUS: FAIL\n\n"
        "### Issue 1\n"
        "- **ACTION:** REPLACE\n"
        "- **Location:** zh_body_01.md line 1\n"
        "- **Original English sentence:** \"First sentence accurate.\"\n"
        "- **Current Chinese sentence:** \"第一句有误。\"\n"
        "- **Concrete error and reason:** Mistranslation.\n"
        "- **Guidance:** 第一句准确。\n\n"
        "### Issue 2\n"
        "- **ACTION:** DELETE\n"
        "- **Location:** zh_body_01.md line 2\n"
        "- **Original English sentence:** \"N/A\"\n"
        "- **Current Chinese sentence:** \"多余重复句。\"\n"
        "- **Concrete error and reason:** Duplicate artifact.\n"
        "- **Guidance:** DELETE_WHOLE_SENTENCE\n"
    )


def _spy_worker_client(worker_calls: list[dict]) -> SimpleNamespace:
    def _start(**kw):
        worker_calls.append(kw)
        return {"job_id": f"spy-{len(worker_calls)}"}

    return SimpleNamespace(
        start_worker=_start,
        wait_result=lambda **kw: {"state": "completed"},
        job_result=lambda **kw: {"state": "completed", "final_text": "第一句准确。", "usage": {}},
    )


def test_auth_attack_a_forged_boolean_without_report(tmp_path: Path, monkeypatch) -> None:
    chunk_p = tmp_path / "body_0001.zh.md"
    orig = "第一句有误。\n多余重复句。\n"
    chunk_p.write_text(orig, encoding="utf-8")
    orig_sha = wo._sha256_bytes(chunk_p.read_bytes())

    worker_calls: list[dict] = []
    monkeypatch.setattr(wo.core, "CLIENT", _spy_worker_client(worker_calls))

    forged_issue = {
        "issue_id": "iss_001",
        "action": "REPLACE",
        "location": "zh_body_01.md line 1",
        "original_en": "First sentence accurate.",
        "current_zh": "第一句有误。",
        "reason": "Mistranslation.",
        "guidance": "第一句准确。",
        "_reviewer_validated": True,
    }
    with pytest.raises(RuntimeError, match="Authority Violation"):
        wo._apply_sentence_level_review_repairs(
            project_root=str(tmp_path),
            translation_dir=tmp_path,
            issues=[forged_issue],
            body_records=[{"chunk_id": "body_0001", "output_path": str(chunk_p)}],
            translator_candidates=[{"model_id": "m1"}],
            catalog_source="test",
            allow_over_limit=False,
            timeout_seconds=60,
            review_report=None,
        )
    assert len(worker_calls) == 0
    assert wo._sha256_bytes(chunk_p.read_bytes()) == orig_sha
    assert not (tmp_path / "review_edit_audit.jsonl").exists()


@pytest.mark.parametrize(
    "bad_report",
    [
        "",
        "   \n",
        "VALID_FAIL",
        "TRANSLATION_STATUS: PASS\n",
        "TRANSLATION_STATUS: FAIL\n\n## Issue 1\n- **ACTION:** DELETE\n",
    ],
)
def test_auth_attack_b_invalid_or_fake_status_reports(tmp_path: Path, monkeypatch, bad_report: str) -> None:
    chunk_p = tmp_path / "body_0001.zh.md"
    chunk_p.write_text("第一句有误。\n", encoding="utf-8")
    orig_sha = wo._sha256_bytes(chunk_p.read_bytes())

    worker_calls: list[dict] = []
    monkeypatch.setattr(wo.core, "CLIENT", _spy_worker_client(worker_calls))

    issues = wo._parse_reviewer_sentence_issues(_sample_valid_fail_report())
    with pytest.raises(RuntimeError, match="Authority Violation"):
        wo._apply_sentence_level_review_repairs(
            project_root=str(tmp_path),
            translation_dir=tmp_path,
            issues=issues[:1],
            body_records=[{"chunk_id": "body_0001", "output_path": str(chunk_p)}],
            translator_candidates=[{"model_id": "m1"}],
            catalog_source="test",
            allow_over_limit=False,
            timeout_seconds=60,
            review_report=bad_report,
        )
    assert len(worker_calls) == 0
    assert wo._sha256_bytes(chunk_p.read_bytes()) == orig_sha
    assert not (tmp_path / "review_edit_audit.jsonl").exists()


@pytest.mark.parametrize(
    "field,tampered_val",
    [
        ("issue_id", "iss_999"),
        ("action", "DELETE"),
        ("location", "zh_body_02.md line 99"),
        ("original_en", "Tampered English source."),
        ("current_zh", "多余重复句。"),
        ("reason", "Tampered reason."),
        ("guidance", "Tampered guidance."),
    ],
)
def test_auth_attack_c_tampering_any_of_seven_fields(
    tmp_path: Path, monkeypatch, field: str, tampered_val: str
) -> None:
    chunk_p = tmp_path / "body_0001.zh.md"
    chunk_p.write_text("第一句有误。\n多余重复句。\n", encoding="utf-8")
    orig_sha = wo._sha256_bytes(chunk_p.read_bytes())

    worker_calls: list[dict] = []
    monkeypatch.setattr(wo.core, "CLIENT", _spy_worker_client(worker_calls))

    report = _sample_valid_fail_report()
    issues = wo._parse_reviewer_sentence_issues(report)
    tampered = dict(issues[0])
    tampered[field] = tampered_val

    with pytest.raises(RuntimeError, match="Authority Violation"):
        wo._apply_sentence_level_review_repairs(
            project_root=str(tmp_path),
            translation_dir=tmp_path,
            issues=[tampered],
            body_records=[{"chunk_id": "body_0001", "output_path": str(chunk_p)}],
            translator_candidates=[{"model_id": "m1"}],
            catalog_source="test",
            allow_over_limit=False,
            timeout_seconds=60,
            review_report=report,
        )
    assert len(worker_calls) == 0
    assert wo._sha256_bytes(chunk_p.read_bytes()) == orig_sha
    assert not (tmp_path / "review_edit_audit.jsonl").exists()


def test_auth_attack_d_duplicate_issue_and_e_extra_issue_rejected(tmp_path: Path, monkeypatch) -> None:
    chunk_p = tmp_path / "body_0001.zh.md"
    chunk_p.write_text("第一句有误。\n多余重复句。\n", encoding="utf-8")
    orig_sha = wo._sha256_bytes(chunk_p.read_bytes())

    worker_calls: list[dict] = []
    monkeypatch.setattr(wo.core, "CLIENT", _spy_worker_client(worker_calls))

    report = _sample_valid_fail_report()
    issues = wo._parse_reviewer_sentence_issues(report)

    # D. Duplicate submission of the same canonical issue
    with pytest.raises(RuntimeError, match="Duplicate"):
        wo._apply_sentence_level_review_repairs(
            project_root=str(tmp_path),
            translation_dir=tmp_path,
            issues=[issues[0], dict(issues[0])],
            body_records=[{"chunk_id": "body_0001", "output_path": str(chunk_p)}],
            translator_candidates=[{"model_id": "m1"}],
            catalog_source="test",
            allow_over_limit=False,
            timeout_seconds=60,
            review_report=report,
        )

    # E. Extra unlisted issue appended
    extra_issue = {
        "issue_id": "iss_003",
        "action": "DELETE",
        "location": "zh_body_01.md line 1",
        "original_en": "Extra.",
        "current_zh": "第一句有误。",
        "reason": "Extra",
        "guidance": "DELETE_WHOLE_SENTENCE",
    }
    with pytest.raises(RuntimeError, match="Authority Violation"):
        wo._apply_sentence_level_review_repairs(
            project_root=str(tmp_path),
            translation_dir=tmp_path,
            issues=[issues[0], extra_issue],
            body_records=[{"chunk_id": "body_0001", "output_path": str(chunk_p)}],
            translator_candidates=[{"model_id": "m1"}],
            catalog_source="test",
            allow_over_limit=False,
            timeout_seconds=60,
            review_report=report,
        )

    assert len(worker_calls) == 0
    assert wo._sha256_bytes(chunk_p.read_bytes()) == orig_sha
    assert not (tmp_path / "review_edit_audit.jsonl").exists()


def test_auth_attack_f_cross_target_or_cross_chunk_reuse_rejected(tmp_path: Path, monkeypatch) -> None:
    chunk_b = tmp_path / "body_0002.zh.md"
    orig_b = "第一句有误。\n"
    chunk_b.write_text(orig_b, encoding="utf-8")
    orig_sha = wo._sha256_bytes(chunk_b.read_bytes())

    worker_calls: list[dict] = []
    monkeypatch.setattr(wo.core, "CLIENT", _spy_worker_client(worker_calls))

    # Report explicitly targets body_0001 (or zh_captions_01.md), reused against body_0002
    report_chunk_a = (
        "TRANSLATION_STATUS: FAIL\n\n"
        "### Issue 1\n"
        "- **ACTION:** REPLACE\n"
        "- **Location:** body_0001 line 1\n"
        "- **Original English sentence:** \"First.\"\n"
        "- **Current Chinese sentence:** \"第一句有误。\"\n"
        "- **Concrete error and reason:** Error in chunk A.\n"
        "- **Guidance:** Fix chunk A.\n"
    )
    issues_a = wo._parse_reviewer_sentence_issues(report_chunk_a)
    _write_job(tmp_path, report_chunk_a, sig="sig-f", round_num=0)
    res = wo._apply_sentence_level_review_repairs(
        project_root=str(tmp_path),
        translation_dir=tmp_path,
        issues=issues_a,
        body_records=[{"chunk_id": "body_0002", "output_path": str(chunk_b)}],
        translator_candidates=[{"model_id": "m1"}],
        catalog_source="test",
        allow_over_limit=False,
        timeout_seconds=60,
        review_report=report_chunk_a,
        expected_review_signature="sig-f",
        expected_review_round=0,
    )
    assert res["repaired_count"] == 0
    assert len(res["unlocated_issues"]) == 1
    assert len(worker_calls) == 0
    assert wo._sha256_bytes(chunk_b.read_bytes()) == orig_sha
    assert not (tmp_path / "review_edit_audit.jsonl").exists()


def test_auth_g_valid_replace_and_h_valid_delete_behavior(tmp_path: Path, monkeypatch) -> None:
    chunk_p = tmp_path / "body_0001.zh.md"
    chunk_p.write_text("第一句有误。\n多余重复句。\n", encoding="utf-8")

    worker_calls: list[dict] = []
    monkeypatch.setattr(wo.core, "CLIENT", _spy_worker_client(worker_calls))
    monkeypatch.setattr(wo, "_throttle_worker_dispatch", lambda **kw: None)
    monkeypatch.setattr(wo, "_reconcile_worker_usage", lambda *a, **kw: None)

    report = _sample_valid_fail_report()
    issues = wo._parse_reviewer_sentence_issues(report)
    (tmp_path / "translation_review_job.json").write_text(
        json.dumps({
            "state": "completed",
            "translation_dir": str(tmp_path.resolve()),
            "report_sha256": wo._sha256_bytes(report.encode("utf-8")),
            "input_signature": "sig-gh-1",
            "review_round": 0,
            "job_id": "rev-gh-1",
        }),
        encoding="utf-8",
    )
    res = wo._apply_sentence_level_review_repairs(
        project_root=str(tmp_path),
        translation_dir=tmp_path,
        issues=issues,
        body_records=[{"chunk_id": "body_0001", "output_path": str(chunk_p)}],
        translator_candidates=[{"model_id": "m1"}],
        catalog_source="test",
        allow_over_limit=False,
        timeout_seconds=60,
        review_report=report,
        expected_review_signature="sig-gh-1",
        expected_review_round=0,
    )
    assert res["repaired_count"] == 1
    assert res["deleted_count"] == 1
    # Only REPLACE calls Repair Worker (1 call); DELETE does NOT call Repair Worker
    assert len(worker_calls) == 1
    final_txt = chunk_p.read_text(encoding="utf-8")
    assert "第一句准确。" in final_txt
    assert "第一句有误。" not in final_txt
    assert "多余重复句。" not in final_txt
    audit_lines = (tmp_path / "review_edit_audit.jsonl").read_text(encoding="utf-8").strip().splitlines()
    assert len(audit_lines) == 2


# ---------------------------------------------------------------------------
# F. Gap A (Complete 1-to-1 Issue Set) & Gap B (Shard / Asset / Article / Round Binding)
# ---------------------------------------------------------------------------

def test_gap_a_partial_issue_subset_rejected_and_reordered_complete_allowed(tmp_path: Path, monkeypatch) -> None:
    chunk_p = tmp_path / "body_0001.zh.md"
    orig = "第一句有误。\n多余重复句。\n"
    chunk_p.write_text(orig, encoding="utf-8")
    orig_sha = wo._sha256_bytes(chunk_p.read_bytes())

    worker_calls: list[dict] = []
    monkeypatch.setattr(wo.core, "CLIENT", _spy_worker_client(worker_calls))
    monkeypatch.setattr(wo, "_throttle_worker_dispatch", lambda **kw: None)
    monkeypatch.setattr(wo, "_reconcile_worker_usage", lambda *a, **kw: None)

    report = _sample_valid_fail_report()
    issues = wo._parse_reviewer_sentence_issues(report)
    assert len(issues) == 2
    (tmp_path / "translation_review_job.json").write_text(
        json.dumps({
            "state": "completed",
            "translation_dir": str(tmp_path.resolve()),
            "report_sha256": wo._sha256_bytes(report.encode("utf-8")),
            "input_signature": "sig-gap-a",
            "review_round": 0,
            "job_id": "rev-gap-a",
        }),
        encoding="utf-8",
    )

    # Only first issue supplied -> rejected
    with pytest.raises(RuntimeError, match="Partial issue execution is forbidden"):
        wo._apply_sentence_level_review_repairs(
            project_root=str(tmp_path),
            translation_dir=tmp_path,
            issues=[issues[0]],
            body_records=[{"chunk_id": "body_0001", "output_path": str(chunk_p)}],
            translator_candidates=[{"model_id": "m1"}],
            catalog_source="test",
            allow_over_limit=False,
            timeout_seconds=60,
            review_report=report,
            expected_review_signature="sig-gap-a",
            expected_review_round=0,
        )

    # Only second issue supplied -> rejected
    with pytest.raises(RuntimeError, match="Partial issue execution is forbidden"):
        wo._apply_sentence_level_review_repairs(
            project_root=str(tmp_path),
            translation_dir=tmp_path,
            issues=[issues[1]],
            body_records=[{"chunk_id": "body_0001", "output_path": str(chunk_p)}],
            translator_candidates=[{"model_id": "m1"}],
            catalog_source="test",
            allow_over_limit=False,
            timeout_seconds=60,
            review_report=report,
            expected_review_signature="sig-gap-a",
            expected_review_round=0,
        )

    assert len(worker_calls) == 0
    assert wo._sha256_bytes(chunk_p.read_bytes()) == orig_sha
    assert not (tmp_path / "review_edit_audit.jsonl").exists()

    # Reordered complete list -> allowed!
    res = wo._apply_sentence_level_review_repairs(
        project_root=str(tmp_path),
        translation_dir=tmp_path,
        issues=[issues[1], issues[0]],
        body_records=[{"chunk_id": "body_0001", "output_path": str(chunk_p)}],
        translator_candidates=[{"model_id": "m1"}],
        catalog_source="test",
        allow_over_limit=False,
        timeout_seconds=60,
        review_report=report,
        expected_review_signature="sig-gap-a",
        expected_review_round=0,
    )
    assert res["repaired_count"] == 1
    assert res["deleted_count"] == 1
    assert len(worker_calls) == 1


def test_gap_b_shard_replay_to_wrong_body_chunk_rejected(tmp_path: Path, monkeypatch) -> None:
    sec_dir = tmp_path / "sections"
    shard_dir = tmp_path / "review_shards"
    sec_dir.mkdir(parents=True)
    shard_dir.mkdir(parents=True)

    c1_p = sec_dir / "body_0001.zh.md"
    c2_p = sec_dir / "body_0002.zh.md"
    c1_p.write_text("第一块独有句。\n重复的句子。\n", encoding="utf-8")
    c2_p.write_text("第二块独有句。\n重复的句子。\n", encoding="utf-8")
    c2_sha = wo._sha256_bytes(c2_p.read_bytes())

    # Shard 01 covers chunk 1; Shard 02 covers chunk 2
    (shard_dir / "zh_body_01.md").write_text("第一块独有句。\n重复的句子。\n", encoding="utf-8")
    (shard_dir / "zh_body_02.md").write_text("第二块独有句。\n重复的句子。\n", encoding="utf-8")

    worker_calls: list[dict] = []
    monkeypatch.setattr(wo.core, "CLIENT", _spy_worker_client(worker_calls))

    report = (
        "TRANSLATION_STATUS: FAIL\n\n"
        "### Issue 1\n"
        "- **ACTION:** REPLACE\n"
        "- **Location:** zh_body_01.md line 2\n"
        "- **Original English sentence:** \"Repeated sentence.\"\n"
        "- **Current Chinese sentence:** \"重复的句子。\"\n"
        "- **Concrete error and reason:** Fix in shard 1.\n"
        "- **Guidance:** Fix sentence.\n"
    )
    issues = wo._parse_reviewer_sentence_issues(report)
    (tmp_path / "translation_review_job.json").write_text(
        json.dumps({
            "state": "completed",
            "translation_dir": str(tmp_path.resolve()),
            "report_sha256": wo._sha256_bytes(report.encode("utf-8")),
            "input_signature": "sig-gap-b1",
            "review_round": 0,
            "job_id": "rev-gap-b1",
            "shard_sha256": {
                "zh_body_01.md": wo._sha256_bytes((shard_dir / "zh_body_01.md").read_bytes()),
                "zh_body_02.md": wo._sha256_bytes((shard_dir / "zh_body_02.md").read_bytes()),
            },
        }),
        encoding="utf-8",
    )

    # Replay zh_body_01.md against body_0002 only (which has identical text!) -> must NOT match body_0002
    res = wo._apply_sentence_level_review_repairs(
        project_root=str(tmp_path),
        translation_dir=tmp_path,
        issues=issues,
        body_records=[{"chunk_id": "body_0002", "output_path": str(c2_p)}],
        translator_candidates=[{"model_id": "m1"}],
        catalog_source="test",
        allow_over_limit=False,
        timeout_seconds=60,
        review_report=report,
        expected_review_signature="sig-gap-b1",
        expected_review_round=0,
    )
    assert res["repaired_count"] == 0
    assert len(res["unlocated_issues"]) == 1
    assert len(worker_calls) == 0
    assert wo._sha256_bytes(c2_p.read_bytes()) == c2_sha
    assert not (tmp_path / "review_edit_audit.jsonl").exists()


def test_gap_b_body_report_replayed_to_captions_rejected(tmp_path: Path, monkeypatch) -> None:
    cap_p = tmp_path / "figure_captions_0001.zh.md"
    cap_p.write_text("图注中的相同句子。\n", encoding="utf-8")
    cap_sha = wo._sha256_bytes(cap_p.read_bytes())

    worker_calls: list[dict] = []
    monkeypatch.setattr(wo.core, "CLIENT", _spy_worker_client(worker_calls))

    report = (
        "TRANSLATION_STATUS: FAIL\n\n"
        "### Issue 1\n"
        "- **ACTION:** REPLACE\n"
        "- **Location:** zh_body_01.md line 1\n"
        "- **Original English sentence:** \"Same.\"\n"
        "- **Current Chinese sentence:** \"图注中的相同句子。\"\n"
        "- **Concrete error and reason:** Body error.\n"
        "- **Guidance:** Fix.\n"
    )
    issues = wo._parse_reviewer_sentence_issues(report)
    (tmp_path / "translation_review_job.json").write_text(
        json.dumps({
            "state": "completed",
            "translation_dir": str(tmp_path.resolve()),
            "report_sha256": wo._sha256_bytes(report.encode("utf-8")),
            "input_signature": "sig-gap-b2",
            "review_round": 0,
            "job_id": "rev-gap-b2",
        }),
        encoding="utf-8",
    )
    res = wo._apply_sentence_level_review_repairs(
        project_root=str(tmp_path),
        translation_dir=tmp_path,
        issues=issues,
        body_records=[],
        caption_records=[{"chunk_id": "figure_captions_0001", "output_path": str(cap_p)}],
        translator_candidates=[{"model_id": "m1"}],
        catalog_source="test",
        allow_over_limit=False,
        timeout_seconds=60,
        review_report=report,
        expected_review_signature="sig-gap-b2",
        expected_review_round=0,
    )
    assert res["repaired_count"] == 0
    assert len(res["unlocated_issues"]) == 1
    assert len(worker_calls) == 0
    assert wo._sha256_bytes(cap_p.read_bytes()) == cap_sha
    assert not (tmp_path / "review_edit_audit.jsonl").exists()


def test_gap_b_cross_article_and_cross_round_replay_rejected(tmp_path: Path, monkeypatch) -> None:
    dir_a = tmp_path / "article_a" / "translation"
    dir_b = tmp_path / "article_b" / "translation"
    dir_a.mkdir(parents=True)
    dir_b.mkdir(parents=True)

    chunk_b = dir_b / "body_0001.zh.md"
    chunk_b.write_text("完全相同的中文句子。\n", encoding="utf-8")
    b_sha = wo._sha256_bytes(chunk_b.read_bytes())

    report_a = (
        "TRANSLATION_STATUS: FAIL\n\n"
        "### Issue 1\n"
        "- **ACTION:** DELETE\n"
        "- **Location:** zh_body_01.md line 1\n"
        "- **Original English sentence:** \"Identical.\"\n"
        "- **Current Chinese sentence:** \"完全相同的中文句子。\"\n"
        "- **Concrete error and reason:** Artifact in A.\n"
        "- **Guidance:** DELETE_WHOLE_SENTENCE\n"
    )
    report_b_r2 = (
        "TRANSLATION_STATUS: FAIL\n\n"
        "### Issue 1\n"
        "- **ACTION:** REPLACE\n"
        "- **Location:** zh_body_01.md line 1\n"
        "- **Original English sentence:** \"Identical.\"\n"
        "- **Current Chinese sentence:** \"完全相同的中文句子。\"\n"
        "- **Concrete error and reason:** Error in B Round 2.\n"
        "- **Guidance:** Fix in B.\n"
    )
    (dir_b / "translation_review_job.json").write_text(
        json.dumps({
            "state": "completed",
            "translation_dir": str(dir_b.resolve()),
            "review_round": 1,
            "input_signature": "sig_b_r2",
            "report_sha256": wo._sha256_bytes(report_b_r2.encode("utf-8")),
            "job_id": "rev-b-r2",
        }),
        encoding="utf-8",
    )

    worker_calls: list[dict] = []
    monkeypatch.setattr(wo.core, "CLIENT", _spy_worker_client(worker_calls))

    # Cross-article replay: report_a replayed against dir_b
    with pytest.raises(RuntimeError, match="Authority Violation"):
        wo._apply_sentence_level_review_repairs(
            project_root=str(tmp_path),
            translation_dir=dir_b,
            issues=wo._parse_reviewer_sentence_issues(report_a),
            body_records=[{"chunk_id": "body_0001", "output_path": str(chunk_b)}],
            translator_candidates=[{"model_id": "m1"}],
            catalog_source="test",
            allow_over_limit=False,
            timeout_seconds=60,
            review_report=report_a,
            expected_review_signature="sig_b_r2",
            expected_review_round=1,
        )

    # Cross-round replay: report_b_r2 replayed when expected_review_round is 2 (Round 3)
    with pytest.raises(RuntimeError, match="round mismatch"):
        wo._apply_sentence_level_review_repairs(
            project_root=str(tmp_path),
            translation_dir=dir_b,
            issues=wo._parse_reviewer_sentence_issues(report_b_r2),
            body_records=[{"chunk_id": "body_0001", "output_path": str(chunk_b)}],
            translator_candidates=[{"model_id": "m1"}],
            catalog_source="test",
            allow_over_limit=False,
            timeout_seconds=60,
            review_report=report_b_r2,
            expected_review_signature="sig_b_r2",
            expected_review_round=2,
        )

    assert len(worker_calls) == 0
    assert wo._sha256_bytes(chunk_b.read_bytes()) == b_sha
    assert not (dir_b / "review_edit_audit.jsonl").exists()


# ---------------------------------------------------------------------------
# G. Fail-Closed translation_review_job.json Validation Tests
# ---------------------------------------------------------------------------

def _write_job(
    tr_dir: Path,
    report: str,
    *,
    state: str = "completed",
    sig: str = "sig-fc",
    round_num: int = 0,
    job_id: str = "job-fc-1",
    dir_override: Path | None = None,
    drop_field: str | None = None,
) -> None:
    payload: dict[str, object] = {
        "state": state,
        "translation_dir": str((dir_override or tr_dir).resolve()),
        "report_sha256": wo._sha256_bytes(report.encode("utf-8")),
        "input_signature": sig,
        "review_round": round_num,
        "job_id": job_id,
    }
    if drop_field is not None:
        payload.pop(drop_field, None)
    (tr_dir / "translation_review_job.json").write_text(json.dumps(payload), encoding="utf-8")


def test_job_fail_closed_missing_file_and_missing_expected_params(tmp_path: Path, monkeypatch) -> None:
    chunk_p = tmp_path / "body_0001.zh.md"
    chunk_p.write_text("第一句有误。\n多余重复句。\n", encoding="utf-8")
    orig_sha = wo._sha256_bytes(chunk_p.read_bytes())

    worker_calls: list[dict] = []
    monkeypatch.setattr(wo.core, "CLIENT", _spy_worker_client(worker_calls))

    report = _sample_valid_fail_report()
    issues = wo._parse_reviewer_sentence_issues(report)

    # 1. Missing translation_review_job.json
    with pytest.raises(RuntimeError, match="Missing required translation_review_job.json"):
        wo._apply_sentence_level_review_repairs(
            project_root=str(tmp_path),
            translation_dir=tmp_path,
            issues=issues,
            body_records=[{"chunk_id": "body_0001", "output_path": str(chunk_p)}],
            translator_candidates=[{"model_id": "m1"}],
            catalog_source="test",
            allow_over_limit=False,
            timeout_seconds=60,
            review_report=report,
            expected_review_signature="sig-fc",
            expected_review_round=0,
        )

    # 2. Missing expected_review_signature or expected_review_round even when job file exists
    _write_job(tmp_path, report)
    with pytest.raises(RuntimeError, match="expected_review_signature"):
        wo._apply_sentence_level_review_repairs(
            project_root=str(tmp_path),
            translation_dir=tmp_path,
            issues=issues,
            body_records=[{"chunk_id": "body_0001", "output_path": str(chunk_p)}],
            translator_candidates=[{"model_id": "m1"}],
            catalog_source="test",
            allow_over_limit=False,
            timeout_seconds=60,
            review_report=report,
            expected_review_signature=None,
            expected_review_round=0,
        )
    with pytest.raises(RuntimeError, match="expected_review_round"):
        wo._apply_sentence_level_review_repairs(
            project_root=str(tmp_path),
            translation_dir=tmp_path,
            issues=issues,
            body_records=[{"chunk_id": "body_0001", "output_path": str(chunk_p)}],
            translator_candidates=[{"model_id": "m1"}],
            catalog_source="test",
            allow_over_limit=False,
            timeout_seconds=60,
            review_report=report,
            expected_review_signature="sig-fc",
            expected_review_round=None,
        )

    assert len(worker_calls) == 0
    assert wo._sha256_bytes(chunk_p.read_bytes()) == orig_sha
    assert not (tmp_path / "review_edit_audit.jsonl").exists()


@pytest.mark.parametrize(
    "drop_field",
    ["state", "translation_dir", "report_sha256", "input_signature", "review_round", "job_id"],
)
def test_job_fail_closed_missing_each_required_field(tmp_path: Path, monkeypatch, drop_field: str) -> None:
    chunk_p = tmp_path / "body_0001.zh.md"
    chunk_p.write_text("第一句有误。\n多余重复句。\n", encoding="utf-8")
    orig_sha = wo._sha256_bytes(chunk_p.read_bytes())

    worker_calls: list[dict] = []
    monkeypatch.setattr(wo.core, "CLIENT", _spy_worker_client(worker_calls))

    report = _sample_valid_fail_report()
    issues = wo._parse_reviewer_sentence_issues(report)
    _write_job(tmp_path, report, drop_field=drop_field)

    with pytest.raises(RuntimeError, match="missing required field"):
        wo._apply_sentence_level_review_repairs(
            project_root=str(tmp_path),
            translation_dir=tmp_path,
            issues=issues,
            body_records=[{"chunk_id": "body_0001", "output_path": str(chunk_p)}],
            translator_candidates=[{"model_id": "m1"}],
            catalog_source="test",
            allow_over_limit=False,
            timeout_seconds=60,
            review_report=report,
            expected_review_signature="sig-fc",
            expected_review_round=0,
        )
    assert len(worker_calls) == 0
    assert wo._sha256_bytes(chunk_p.read_bytes()) == orig_sha
    assert not (tmp_path / "review_edit_audit.jsonl").exists()


def test_job_fail_closed_state_mismatches_and_cross_article_job_copy(tmp_path: Path, monkeypatch) -> None:
    dir_a = tmp_path / "article_a" / "translation"
    dir_b = tmp_path / "article_b" / "translation"
    dir_a.mkdir(parents=True)
    dir_b.mkdir(parents=True)

    chunk_b = dir_b / "body_0001.zh.md"
    chunk_b.write_text("第一句有误。\n多余重复句。\n", encoding="utf-8")
    orig_sha = wo._sha256_bytes(chunk_b.read_bytes())

    worker_calls: list[dict] = []
    monkeypatch.setattr(wo.core, "CLIENT", _spy_worker_client(worker_calls))
    monkeypatch.setattr(wo, "_throttle_worker_dispatch", lambda **kw: None)
    monkeypatch.setattr(wo, "_reconcile_worker_usage", lambda *a, **kw: None)

    report = _sample_valid_fail_report()
    issues = wo._parse_reviewer_sentence_issues(report)

    # 1. Non-completed state
    _write_job(dir_b, report, state="running")
    with pytest.raises(RuntimeError, match="state must be 'completed'"):
        wo._apply_sentence_level_review_repairs(
            project_root=str(tmp_path), translation_dir=dir_b, issues=issues,
            body_records=[{"chunk_id": "body_0001", "output_path": str(chunk_b)}],
            translator_candidates=[{"model_id": "m1"}], catalog_source="test",
            allow_over_limit=False, timeout_seconds=60, review_report=report,
            expected_review_signature="sig-fc", expected_review_round=0,
        )

    # 2. Cross-article Job copy: copy Article A's valid job metadata into Article B's dir_b
    _write_job(dir_a, report, dir_override=dir_a)
    (dir_b / "translation_review_job.json").write_text(
        (dir_a / "translation_review_job.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    with pytest.raises(RuntimeError, match="different translation_dir"):
        wo._apply_sentence_level_review_repairs(
            project_root=str(tmp_path), translation_dir=dir_b, issues=issues,
            body_records=[{"chunk_id": "body_0001", "output_path": str(chunk_b)}],
            translator_candidates=[{"model_id": "m1"}], catalog_source="test",
            allow_over_limit=False, timeout_seconds=60, review_report=report,
            expected_review_signature="sig-fc", expected_review_round=0,
        )

    # 3. report_sha256 mismatch
    _write_job(dir_b, report + "\n")
    with pytest.raises(RuntimeError, match="report SHA256"):
        wo._apply_sentence_level_review_repairs(
            project_root=str(tmp_path), translation_dir=dir_b, issues=issues,
            body_records=[{"chunk_id": "body_0001", "output_path": str(chunk_b)}],
            translator_candidates=[{"model_id": "m1"}], catalog_source="test",
            allow_over_limit=False, timeout_seconds=60, review_report=report,
            expected_review_signature="sig-fc", expected_review_round=0,
        )

    # 4. input_signature mismatch
    _write_job(dir_b, report, sig="sig-other")
    with pytest.raises(RuntimeError, match="input_signature mismatch"):
        wo._apply_sentence_level_review_repairs(
            project_root=str(tmp_path), translation_dir=dir_b, issues=issues,
            body_records=[{"chunk_id": "body_0001", "output_path": str(chunk_b)}],
            translator_candidates=[{"model_id": "m1"}], catalog_source="test",
            allow_over_limit=False, timeout_seconds=60, review_report=report,
            expected_review_signature="sig-fc", expected_review_round=0,
        )

    # 5. review_round mismatch
    _write_job(dir_b, report, round_num=1)
    with pytest.raises(RuntimeError, match="round mismatch"):
        wo._apply_sentence_level_review_repairs(
            project_root=str(tmp_path), translation_dir=dir_b, issues=issues,
            body_records=[{"chunk_id": "body_0001", "output_path": str(chunk_b)}],
            translator_candidates=[{"model_id": "m1"}], catalog_source="test",
            allow_over_limit=False, timeout_seconds=60, review_report=report,
            expected_review_signature="sig-fc", expected_review_round=0,
        )

    assert len(worker_calls) == 0
    assert wo._sha256_bytes(chunk_b.read_bytes()) == orig_sha
    assert not (dir_b / "review_edit_audit.jsonl").exists()

    # 6. Valid current Job -> passes!
    _write_job(dir_b, report, sig="sig-fc", round_num=0)
    res = wo._apply_sentence_level_review_repairs(
        project_root=str(tmp_path), translation_dir=dir_b, issues=issues,
        body_records=[{"chunk_id": "body_0001", "output_path": str(chunk_b)}],
        translator_candidates=[{"model_id": "m1"}], catalog_source="test",
        allow_over_limit=False, timeout_seconds=60, review_report=report,
        expected_review_signature="sig-fc", expected_review_round=0,
    )
    assert res["repaired_count"] == 1
    assert res["deleted_count"] == 1
    assert len(worker_calls) == 1


@pytest.mark.parametrize("bad_job_id", [123, {"id": "j1"}, ["j1"], "", "   "])
def test_job_fail_closed_invalid_job_id_types(tmp_path: Path, monkeypatch, bad_job_id) -> None:
    chunk_p = tmp_path / "body_0001.zh.md"
    chunk_p.write_text("第一句有误。\n多余重复句。\n", encoding="utf-8")
    orig_sha = wo._sha256_bytes(chunk_p.read_bytes())

    worker_calls: list[dict] = []
    monkeypatch.setattr(wo.core, "CLIENT", _spy_worker_client(worker_calls))

    report = _sample_valid_fail_report()
    issues = wo._parse_reviewer_sentence_issues(report)
    (tmp_path / "translation_review_job.json").write_text(
        json.dumps({
            "state": "completed",
            "translation_dir": str(tmp_path.resolve()),
            "report_sha256": wo._sha256_bytes(report.encode("utf-8")),
            "input_signature": "sig-jid",
            "review_round": 0,
            "job_id": bad_job_id,
        }),
        encoding="utf-8",
    )

    with pytest.raises(RuntimeError, match="Authority Violation"):
        wo._apply_sentence_level_review_repairs(
            project_root=str(tmp_path),
            translation_dir=tmp_path,
            issues=issues,
            body_records=[{"chunk_id": "body_0001", "output_path": str(chunk_p)}],
            translator_candidates=[{"model_id": "m1"}],
            catalog_source="test",
            allow_over_limit=False,
            timeout_seconds=60,
            review_report=report,
            expected_review_signature="sig-jid",
            expected_review_round=0,
        )

    assert len(worker_calls) == 0
    assert wo._sha256_bytes(chunk_p.read_bytes()) == orig_sha
    assert not (tmp_path / "review_edit_audit.jsonl").exists()


def test_job_fail_closed_valid_nonempty_job_id_passes(tmp_path: Path, monkeypatch) -> None:
    chunk_p = tmp_path / "body_0001.zh.md"
    chunk_p.write_text("第一句有误。\n多余重复句。\n", encoding="utf-8")

    worker_calls: list[dict] = []
    monkeypatch.setattr(wo.core, "CLIENT", _spy_worker_client(worker_calls))
    monkeypatch.setattr(wo, "_throttle_worker_dispatch", lambda **kw: None)
    monkeypatch.setattr(wo, "_reconcile_worker_usage", lambda *a, **kw: None)

    report = _sample_valid_fail_report()
    issues = wo._parse_reviewer_sentence_issues(report)
    _write_job(tmp_path, report, sig="sig-jid-ok", round_num=0, job_id="job-valid-1")

    res = wo._apply_sentence_level_review_repairs(
        project_root=str(tmp_path),
        translation_dir=tmp_path,
        issues=issues,
        body_records=[{"chunk_id": "body_0001", "output_path": str(chunk_p)}],
        translator_candidates=[{"model_id": "m1"}],
        catalog_source="test",
        allow_over_limit=False,
        timeout_seconds=60,
        review_report=report,
        expected_review_signature="sig-jid-ok",
        expected_review_round=0,
    )
    assert res["repaired_count"] == 1
    assert res["deleted_count"] == 1
    assert len(worker_calls) == 1


# ---------------------------------------------------------------------------
# C. Glossary file-path-only & OpenCode permission verification
# ---------------------------------------------------------------------------

def test_glossary_sentinel_never_injected_into_any_prompt_and_agent_policy_valid(tmp_path: Path) -> None:
    sentinel_src = "SENTINEL_ELECTROCALORIC_XYZ"
    sentinel_tgt = "哨兵电卡效应_999"
    ctx = {
        "schema_version": 1,
        "context_version": 3,
        "paper_meta": {"doi": "10.1038/s41467-026-79393-w", "journal": "Nat Commun", "title": "Test"},
        "glossary": [
            {
                "source_term": sentinel_src,
                "abbreviation": "EC",
                "target_term": sentinel_tgt,
                "trust_level": tc.TRUST_REVIEWER_APPROVED,
                "conflicts": [{"proposed_target": "哨兵错误译名_888", "chunk_id": "body_0001", "status": "pending_review"}],
            }
        ],
    }
    ctx_file = tmp_path / "translation_context.json"
    ctx_file.write_text(json.dumps(ctx, ensure_ascii=False, indent=2), encoding="utf-8")

    brief = wo._require_context_brief(ctx, translation_dir=tmp_path, context_translation_enabled=True, asset_name="body")
    review_brief = wo._require_context_brief(
        ctx, translation_dir=tmp_path, context_translation_enabled=True, asset_name="review", include_pending_conflicts=True
    )
    prompts = [
        wo._build_initial_translation_prompt(
            asset_name="body", chunk_id="body_0001", output_path=tmp_path / "b1.md",
            artifact_instruction="inst", source_chunk="Text.", context_brief=brief,
        ),
        wo._build_repair_translation_prompt(
            asset_name="body", chunk_id="body_0001", output_path=tmp_path / "b1.md",
            artifact_instruction="inst", source_chunk="Text.", candidate_draft="文本。",
            validation=tv.validate_translation_chunk("Text.", "文本。"), repair_round=1, context_brief=brief,
        ),
        wo._build_sentence_repair_prompt(
            issue_id="iss_001", original_en="Text.", current_zh="文本。",
            reason="err", guidance="fix", surrounding_context="...", context_brief=brief,
        ),
        pvf._build_vision_prompt("start", "end", context_brief=brief),
        wo._build_translation_review_prompt(
            source_path=tmp_path / "src.md", full_translation_path=tmp_path / "zh.md",
            captions_source_path=tmp_path / "cap_s.md", captions_translation_path=tmp_path / "cap_z.md",
            review_path=tmp_path / "rev.md",
            shards={"src_body": [], "zh_body": [], "src_captions": [], "zh_captions": []},
            context_brief=review_brief,
        ),
    ]
    for p in prompts:
        assert str(ctx_file.resolve()) in p
        assert sentinel_src not in p
        assert sentinel_tgt not in p
        assert "哨兵错误译名_888" not in p

    # Verify OpenCode agent policy files validate and allow reading translation_context.json
    repo_root = Path(__file__).resolve().parent.parent
    sha_tr = ocr._validate_worker_agent(
        repo_root / ".opencode" / "agents" / "wechat-translator.md",
        agent_id=ocr.TRANSLATOR_AGENT_ID,
    )
    sha_wk = ocr._validate_worker_agent(
        repo_root / ".opencode" / "agents" / "wechat-worker.md",
        agent_id=ocr.AGENT_ID,
    )
    assert len(sha_tr) == 64 and len(sha_wk) == 64


# ---------------------------------------------------------------------------
# D. Mock End-to-End Round 1 -> Round 2 -> Round 3 closure test
# ---------------------------------------------------------------------------

def test_mock_e2e_round1_to_round3_closure(tmp_path: Path, monkeypatch) -> None:
    run_dir = tmp_path / "run_e2e"
    ext_dir = run_dir / "extracted"
    tr_dir = run_dir / "translation"
    sec_dir = tr_dir / "sections"
    ext_dir.mkdir(parents=True)
    sec_dir.mkdir(parents=True)

    src_text = "ES improves performance.\n\nMargin noise."
    (ext_dir / "full_text_extracted.md").write_text(src_text, encoding="utf-8")
    bundle_p = ext_dir / "full_paper_bundle.json"
    bundle_p.write_text(json.dumps({"doi": "10.1038/s41467-026-79625-z", "figures": []}), encoding="utf-8")

    chunk_path = sec_dir / "body_0001.zh.md"
    chunk_path.write_text("电致伸缩提升了性能。页尾噪声句。", encoding="utf-8")
    body_records = [{
        "chunk_id": "body_0001",
        "input_sha256": wo._sha256_bytes(src_text.encode("utf-8")),
        "output_path": str(chunk_path),
        "output_sha256": wo._sha256_bytes(chunk_path.read_bytes()),
        "state": "complete",
        "complete": True,
        "model_id": "m1",
    }]

    monkeypatch.setenv("WECHAT_TRANSLATION_REVIEW_MAX_ROUNDS", "2")
    rev_round_calls: list[int] = []

    def fake_start_worker(**kwargs):
        if kwargs["role"] == "reviewer":
            rev_round_calls.append(1)
            r = len(rev_round_calls)
            if r == 1:
                Path(kwargs["result_path"]).write_text(
                    "TRANSLATION_STATUS: FAIL\n\n"
                    "### Issue 1\n"
                    "- **ACTION:** REPLACE\n"
                    "- **Location:** zh_body_01.md line 1\n"
                    "- **Original English sentence:** \"ES improves performance.\"\n"
                    "- **Current Chinese sentence:** \"电致伸缩提升了性能。\"\n"
                    "- **Concrete error and reason:** ES term.\n"
                    "- **Guidance:** Use 介电储能.\n",
                    encoding="utf-8",
                )
            elif r == 2:
                Path(kwargs["result_path"]).write_text(
                    "TRANSLATION_STATUS: FAIL\n\n"
                    "### Issue 1\n"
                    "- **ACTION:** REPLACE\n"
                    "- **Location:** zh_body_01.md line 1\n"
                    "- **Original English sentence:** \"ES improves performance.\"\n"
                    "- **Current Chinese sentence:** \"介电储能提升了性能（初修）。\"\n"
                    "- **Concrete error and reason:** Remove marker.\n"
                    "- **Guidance:** Clean up.\n",
                    encoding="utf-8",
                )
            else:
                Path(kwargs["result_path"]).write_text(
                    "TRANSLATION_STATUS: FAIL\n\n"
                    "### Issue 1\n"
                    "- **ACTION:** DELETE\n"
                    "- **Location:** zh_body_01.md line 1\n"
                    "- **Original English sentence:** \"Margin noise.\"\n"
                    "- **Current Chinese sentence:** \"页尾噪声句。\"\n"
                    "- **Concrete error and reason:** Margin artifact.\n"
                    "- **Guidance:** DELETE_WHOLE_SENTENCE\n",
                    encoding="utf-8",
                )
            return {"job_id": f"rev-r{r}", "session_id": f"s-r{r}"}
        return {"job_id": f"rep-r{len(rev_round_calls)}", "session_id": "s-rep"}

    def fake_job_result(**kwargs):
        jid = kwargs["job_id"]
        if jid == "rep-r1":
            return {"state": "completed", "final_text": "介电储能提升了性能（初修）。", "usage": {}}
        if jid == "rep-r2":
            return {"state": "completed", "final_text": "介电储能提升了性能。", "usage": {}}
        return {"state": "completed", "usage": {}}

    fake_client = SimpleNamespace(
        start_worker=fake_start_worker,
        wait_result=lambda **kw: {"state": "completed", "session_id": "s"},
        job_result=fake_job_result,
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
    assert len(rev_round_calls) == 3  # Round 1, Round 2, Round 3 — NO Round 4!
    final_body = (tr_dir / "full_translation.md").read_text(encoding="utf-8")
    assert "介电储能提升了性能。" in final_body
    assert "页尾噪声句。" not in final_body
    manifest = json.loads((tr_dir / "translation_manifest.json").read_text(encoding="utf-8"))
    assert manifest["review_status"] == "PASS"
    assert manifest["round3_repair_summary"]["deleted_count"] == 1
