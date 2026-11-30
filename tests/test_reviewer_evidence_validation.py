import json
from pathlib import Path

import pytest

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import worker_orchestrator as wo


def _issue(current_zh: str, location: str = "zh_body_01.md line 2") -> dict[str, str]:
    return {
        "issue_id": "iss_001",
        "action": "REPLACE",
        "location": location,
        "original_en": "The second sentence is wrong.",
        "current_zh": current_zh,
        "reason": "The translation reverses the meaning.",
        "guidance": "Translate the sentence as a positive statement.",
    }


def _write_shard(tmp_path: Path, text: str) -> Path:
    shard_dir = tmp_path / "review_shards"
    shard_dir.mkdir(parents=True, exist_ok=True)
    shard = shard_dir / "zh_body_01.md"
    shard.write_text(text, encoding="utf-8")
    return shard


def test_reviewer_evidence_accepts_exact_quote_at_exact_line(tmp_path: Path) -> None:
    _write_shard(tmp_path, "第一句正确。\n第二句需要修改。\n")
    result = wo._validate_reviewer_issue_evidence(
        [_issue("第二句需要修改。")],
        translation_dir=tmp_path,
        body_records=[],
        caption_records=[],
    )
    assert result["valid"] is True
    assert result["valid_issue_ids"] == ["iss_001"]
    assert result["invalid_issues"] == []


def test_reviewer_evidence_rejects_paraphrase_and_returns_authoritative_excerpt(tmp_path: Path) -> None:
    _write_shard(tmp_path, "第一句正确。\n第二句需要修改。\n第三句正确。\n")
    result = wo._validate_reviewer_issue_evidence(
        [_issue("第二句需要修正。")],
        translation_dir=tmp_path,
        body_records=[],
        caption_records=[],
    )
    assert result["valid"] is False
    invalid = result["invalid_issues"][0]
    assert invalid["issue_id"] == "iss_001"
    assert "not an exact" in invalid["validator_error"]
    assert "2: 第二句需要修改。" in invalid["authoritative_excerpt"]


def test_reviewer_evidence_rejects_correct_quote_with_wrong_line(tmp_path: Path) -> None:
    _write_shard(tmp_path, "第一句正确。\n第二句需要修改。\n")
    result = wo._validate_reviewer_issue_evidence(
        [_issue("第二句需要修改。", "zh_body_01.md line 1")],
        translation_dir=tmp_path,
        body_records=[],
        caption_records=[],
    )
    assert result["valid"] is False
    assert "actual start line(s): [2]" in result["invalid_issues"][0]["validator_error"]


def test_evidence_correction_prompt_contains_program_read_text_and_forbids_reconstruction(tmp_path: Path) -> None:
    shard = _write_shard(tmp_path, "第一句正确。\n第二句需要修改。\n")
    result = wo._validate_reviewer_issue_evidence(
        [_issue("第二句需要修正。")],
        translation_dir=tmp_path,
        body_records=[],
        caption_records=[],
    )
    prompt = wo._build_reviewer_evidence_correction_prompt(
        invalid_issues=result["invalid_issues"],
        attempt=1,
    )
    assert "Do not reconstruct Chinese text from memory" in prompt
    assert "CONFIRMED" in prompt and "WITHDRAW" in prompt and "UNRESOLVED" in prompt
    assert "2: 第二句需要修改。" in prompt
    assert wo._sha256_bytes(shard.read_bytes()) in prompt


def test_evidence_correction_confirmed_is_revalidated_and_canonicalized(tmp_path: Path, monkeypatch) -> None:
    _write_shard(tmp_path, "第一句正确。\n第二句需要修改。\n")
    issue = _issue("第二句需要修正。")
    initial = wo._validate_reviewer_issue_evidence(
        [issue],
        translation_dir=tmp_path,
        body_records=[],
        caption_records=[],
    )
    response = json.dumps({
        "corrections": [{
            "issue_id": "iss_001",
            "decision": "CONFIRMED",
            "location": "zh_body_01.md line 2",
            "current_zh": "第二句需要修改。",
            "action": "REPLACE",
            "original_en": "The second sentence is wrong.",
            "reason": "The exact sentence has the wrong meaning.",
            "guidance": "Translate the sentence accurately.",
        }]
    }, ensure_ascii=False)
    monkeypatch.setattr(
        wo,
        "_request_reviewer_evidence_correction",
        lambda **kwargs: {"success": True, "job_id": "correction-1", "raw_output": response},
    )

    result = wo._correct_reviewer_issue_evidence(
        project_root=str(tmp_path),
        translation_dir=tmp_path,
        source_path=tmp_path / "source.md",
        issues=[issue],
        initial_validation=initial,
        body_records=[],
        caption_records=[],
        model_id="reviewer-test",
        review_session_id="session-1",
        review_round=2,
        timeout_seconds=60,
        candidate={"model_id": "reviewer-test"},
        catalog_source="test",
    )
    assert result["success"] is True
    assert result["issues"][0]["current_zh"] == "第二句需要修改。"
    assert result["correction_job_ids"] == ["correction-1"]
    reparsed = wo._validate_reviewer_report(result["report"])
    assert reparsed["status"] == "VALID_FAIL"
    assert reparsed["issues"][0]["current_zh"] == "第二句需要修改。"


def test_evidence_correction_withdrawal_removes_false_issue_and_can_pass(tmp_path: Path, monkeypatch) -> None:
    _write_shard(tmp_path, "第一句正确。\n第二句正确。\n")
    issue = _issue("第二句错误。")
    initial = wo._validate_reviewer_issue_evidence(
        [issue],
        translation_dir=tmp_path,
        body_records=[],
        caption_records=[],
    )
    response = json.dumps({
        "corrections": [{
            "issue_id": "iss_001",
            "decision": "WITHDRAW",
            "reason": "The cited error does not exist in the authoritative text.",
        }]
    }, ensure_ascii=False)
    monkeypatch.setattr(
        wo,
        "_request_reviewer_evidence_correction",
        lambda **kwargs: {"success": True, "job_id": "correction-withdraw", "raw_output": response},
    )

    result = wo._correct_reviewer_issue_evidence(
        project_root=str(tmp_path),
        translation_dir=tmp_path,
        source_path=tmp_path / "source.md",
        issues=[issue],
        initial_validation=initial,
        body_records=[],
        caption_records=[],
        model_id="reviewer-test",
        review_session_id="session-1",
        review_round=0,
        timeout_seconds=60,
        candidate={"model_id": "reviewer-test"},
        catalog_source="test",
    )
    assert result["success"] is True
    assert result["issues"] == []
    assert result["report"].startswith("TRANSLATION_STATUS: PASS")


def test_evidence_correction_unresolved_stops_after_two_attempts(tmp_path: Path, monkeypatch) -> None:
    _write_shard(tmp_path, "第一句正确。\n第二句需要修改。\n")
    issue = _issue("第二句需要修正。")
    initial = wo._validate_reviewer_issue_evidence(
        [issue],
        translation_dir=tmp_path,
        body_records=[],
        caption_records=[],
    )
    calls = []

    def unresolved(**kwargs):
        calls.append(kwargs["attempt_index"])
        return {
            "success": True,
            "job_id": f"correction-{kwargs['attempt_index']}",
            "raw_output": json.dumps({
                "corrections": [{
                    "issue_id": "iss_001",
                    "decision": "UNRESOLVED",
                    "reason": "Cannot identify a reliable exact quotation.",
                }]
            }),
        }

    monkeypatch.setattr(wo, "_request_reviewer_evidence_correction", unresolved)
    result = wo._correct_reviewer_issue_evidence(
        project_root=str(tmp_path),
        translation_dir=tmp_path,
        source_path=tmp_path / "source.md",
        issues=[issue],
        initial_validation=initial,
        body_records=[],
        caption_records=[],
        model_id="reviewer-test",
        review_session_id="session-1",
        review_round=0,
        timeout_seconds=60,
        candidate={"model_id": "reviewer-test"},
        catalog_source="test",
    )
    assert result["success"] is False
    assert calls == [1, 2]
    assert "after two correction attempts" in result["error"]


def test_sentence_repair_rejects_changed_reviewer_shard_snapshot(tmp_path: Path) -> None:
    shard = _write_shard(tmp_path, "目标句子。\n")
    chunk = tmp_path / "body_0001.zh.md"
    chunk.write_text("目标句子。\n", encoding="utf-8")
    report = (
        "TRANSLATION_STATUS: FAIL\n\n"
        "### Issue 1\n"
        "- **ACTION:** DELETE\n"
        "- **Location:** zh_body_01.md line 1\n"
        "- **Original English sentence:** \"Duplicated text.\"\n"
        "- **Current Chinese sentence:** \"目标句子。\"\n"
        "- **Concrete error and reason:** Duplicate.\n"
        "- **Guidance:** DELETE_WHOLE_SENTENCE\n"
    )
    (tmp_path / "translation_review_job.json").write_text(json.dumps({
        "state": "completed",
        "translation_dir": str(tmp_path.resolve()),
        "report_sha256": wo._sha256_bytes(report.encode("utf-8")),
        "input_signature": "snapshot-test",
        "review_round": 0,
        "job_id": "review-job",
        "shard_sha256": {"zh_body_01.md": wo._sha256_bytes(shard.read_bytes())},
    }), encoding="utf-8")
    # Simulate a shard mutation after Reviewer completion but before repair.
    shard.write_text("不同的文本。\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="shard snapshot changed"):
        wo._apply_sentence_level_review_repairs(
            project_root=str(tmp_path),
            translation_dir=tmp_path,
            issues=wo._parse_reviewer_sentence_issues(report),
            body_records=[{"chunk_id": "body_0001", "output_path": str(chunk)}],
            translator_candidates=[],
            catalog_source="test",
            allow_over_limit=False,
            timeout_seconds=60,
            review_report=report,
            expected_review_signature="snapshot-test",
            expected_review_round=0,
        )


def test_reviewer_report_parser_preserves_chinese_quotes_inside_verbatim_citation(tmp_path: Path) -> None:
    report = (
        "TRANSLATION_STATUS: FAIL\n\n"
        "### Issue 1\n"
        "- **ACTION:** `REPLACE`\n"
        "- **Location:** zh_body_01.md line 1\n"
        "- **Original English sentence:** \"Quoted source sentence.\"\n"
        "- **Current Chinese sentence:** \"“这是一句原文。”\"\n"
        "- **Concrete error and reason:** The sentence is mistranslated.\n"
        "- **Guidance:** Correct the scientific meaning.\n"
    )
    parsed = wo._validate_reviewer_report(report)
    assert parsed["status"] == "VALID_FAIL"
    assert parsed["issues"][0]["current_zh"] == "“这是一句原文。”"

    shard = _write_shard(tmp_path, "“这是一句原文。”\n")
    evidence = wo._validate_reviewer_issue_evidence(
        parsed["issues"],
        translation_dir=tmp_path,
        body_records=[],
        caption_records=[],
    )
    assert evidence["valid"] is True
    assert evidence["valid_issue_ids"] == ["iss_001"]
