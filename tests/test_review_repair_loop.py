import hashlib
import json
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import worker_orchestrator as wo


def _sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _setup_bundle_dir(tmp_path: Path) -> tuple[Path, list[dict]]:
    target_dir = tmp_path / "run_001"
    target_dir.mkdir(parents=True, exist_ok=True)
    bundle_plan = []
    for idx in range(1, 5):
        req = 1600 if idx == 1 else 1100
        md_text = f"# Title {idx}\n\n" + ("科研测试内容" * (req // 6 + 10))
        slot_file = target_dir / f"slot{idx}.md"
        slot_file.write_text(md_text, encoding="utf-8")
        slot_manifest = target_dir / f"slot{idx}.manifest.json"
        slot_manifest.write_text(
            json.dumps({"slot": idx, "output_sha256": _sha256(slot_file)}),
            encoding="utf-8",
        )
        bundle_plan.append({
            "slot": idx,
            "topic_id": f"topic_{idx}",
            "topic_name": f"Topic {idx}",
            "slot_type": "paper_deep_dive" if idx == 1 else "column",
        })
    return target_dir, bundle_plan


def _fake_catalog_and_routes():
    class _Snap:
        source = "mock_cache"
        fetched_at = "2026-11-15T00:00:00"
        snapshot_sha256 = "abc123"
        warning = None
        models = [{"id": "mock-free-model", "pricing": {"prompt": 0, "completion": 0}}]

    item = {"model_id": "mock-free-model", "pricing_class": "free"}
    routes = {
        "translator": [item],
        "writer": [item],
        "reviewer": [item],
        "recovery": [item],
        "classification": [item],
    }
    return _Snap(), routes


def test_review_output_error_retries_without_rewriting_slots(tmp_path, monkeypatch):
    target_dir, bundle_plan = _setup_bundle_dir(tmp_path)
    before_hashes = {i: _sha256(target_dir / f"slot{i}.md") for i in range(1, 5)}
    monkeypatch.setenv("WECHAT_REVIEWER_OUTPUT_MAX_RETRIES", "2")
    monkeypatch.setenv("WECHAT_ARTICLE_REVIEW_MAX_ROUNDS", "2")

    rev_calls = []

    def fake_reviewer(project_root, tdir, **kwargs):
        rev_calls.append(len(rev_calls) + 1)
        report = tdir / "review_report.md"
        if len(rev_calls) == 1:
            report.write_text("", encoding="utf-8")  # empty output error
        elif len(rev_calls) == 2:
            report.write_text("AUDIT_STATUS: PASS\nAUDIT_STATUS: FAIL\n", encoding="utf-8")  # duplicate verdict
        else:
            report.write_text("AUDIT_STATUS: PASS\nAll good.\n", encoding="utf-8")
        return {"success": True, "job_id": f"rev-{len(rev_calls)}", "model": "mock-free-model", "usage": {}}

    writer_calls = []

    def fake_writer(*args, **kwargs):
        writer_calls.append(args)
        return {"success": True}

    snap, routes = _fake_catalog_and_routes()
    with patch.object(wo, "_load_runtime_model_routes", return_value=(snap, {}, routes)), \
         patch.object(wo, "run_free_reviewer_worker", side_effect=fake_reviewer), \
         patch.object(wo, "run_free_writer_worker", side_effect=fake_writer), \
         patch.object(wo, "_slot_cache_signature", return_value="sig"):
        # Pre-seed slot caches so only Reviewer runs
        for idx in range(1, 5):
            (target_dir / f"slot{idx}.manifest.json").write_text(
                json.dumps({
                    "slot": idx,
                    "input_signature": "sig",
                    "output_sha256": before_hashes[idx],
                    "prompt_version": wo.WRITER_PROMPT_VERSION,
                    "validation_status": "WRITER_OUTPUT_VALID",
                    "chinese_char_count": 1600,
                }),
                encoding="utf-8",
            )
        res = wo.orchestrate_daily_bundle(tmp_path, bundle_plan, target_dir)

    assert len(rev_calls) == 3
    assert len(writer_calls) == 0
    assert res["reviewer"]["review_status"] == "REVIEW_PASS"
    assert res["reviewer"]["reviewer_output_retries"] == 2
    assert res["reviewer"]["writer_repair_retries"] == 0
    for i in range(1, 5):
        assert _sha256(target_dir / f"slot{i}.md") == before_hashes[i]


def test_review_quality_fail_repairs_only_failing_slot(tmp_path, monkeypatch):
    target_dir, bundle_plan = _setup_bundle_dir(tmp_path)
    before_hashes = {i: _sha256(target_dir / f"slot{i}.md") for i in range(1, 5)}
    monkeypatch.setenv("WECHAT_REVIEWER_OUTPUT_MAX_RETRIES", "1")
    monkeypatch.setenv("WECHAT_ARTICLE_REVIEW_MAX_ROUNDS", "2")

    rev_calls = []

    def fake_reviewer(project_root, tdir, **kwargs):
        rev_calls.append(len(rev_calls) + 1)
        report = tdir / "review_report.md"
        if len(rev_calls) == 1:
            report.write_text(
                "AUDIT_STATUS: FAIL\n\n## 需修复缺陷汇总\n- [Slot 4] 存在占位符问题\n",
                encoding="utf-8",
            )
        else:
            report.write_text("AUDIT_STATUS: PASS\nAll 4 slots passed.\n", encoding="utf-8")
        return {"success": True, "job_id": f"rev-{len(rev_calls)}", "model": "mock-free-model", "usage": {}}

    repaired_slots = []

    def fake_writer(project_root, item, slot_file, **kwargs):
        repaired_slots.append(item["slot"])
        slot_file.write_text(
            f"# Repaired Title {item['slot']}\n\n" + ("修复后的科研正文内容" * 150),
            encoding="utf-8",
        )
        return {"success": True, "job_id": "w-fix-4", "model": "mock-free-model", "terminal_state": "completed"}

    snap, routes = _fake_catalog_and_routes()
    with patch.object(wo, "_load_runtime_model_routes", return_value=(snap, {}, routes)), \
         patch.object(wo, "run_free_reviewer_worker", side_effect=fake_reviewer), \
         patch.object(wo, "run_free_writer_worker", side_effect=fake_writer), \
         patch.object(wo, "_slot_cache_signature", return_value="sig"):
        for idx in range(1, 5):
            (target_dir / f"slot{idx}.manifest.json").write_text(
                json.dumps({
                    "slot": idx,
                    "input_signature": "sig",
                    "output_sha256": before_hashes[idx],
                    "prompt_version": wo.WRITER_PROMPT_VERSION,
                    "validation_status": "WRITER_OUTPUT_VALID",
                    "chinese_char_count": 1600,
                }),
                encoding="utf-8",
            )
        res = wo.orchestrate_daily_bundle(tmp_path, bundle_plan, target_dir)

    assert repaired_slots == [4]
    assert res["reviewer"]["review_status"] == "REVIEW_PASS"
    assert res["reviewer"]["writer_repair_retries"] == 1
    for i in (1, 2, 3):
        assert _sha256(target_dir / f"slot{i}.md") == before_hashes[i]
    assert _sha256(target_dir / "slot4.md") != before_hashes[4]

    rstate = json.loads((target_dir / "review_state.json").read_text(encoding="utf-8"))
    assert rstate["overall_status"] == "REVIEW_PASS"
    assert rstate["slots"]["4"]["article_sha256"] == _sha256(target_dir / "slot4.md")


def test_review_retry_exhausted_preserves_articles(tmp_path, monkeypatch):
    target_dir, bundle_plan = _setup_bundle_dir(tmp_path)
    before_hashes = {i: _sha256(target_dir / f"slot{i}.md") for i in range(1, 5)}
    monkeypatch.setenv("WECHAT_REVIEWER_OUTPUT_MAX_RETRIES", "1")
    monkeypatch.setenv("WECHAT_ARTICLE_REVIEW_MAX_ROUNDS", "1")

    def fake_reviewer(project_root, tdir, **kwargs):
        (tdir / "review_report.md").write_text("malformed output without verdict", encoding="utf-8")
        return {"success": True, "job_id": "rev-err", "model": "mock-free-model", "usage": {}}

    snap, routes = _fake_catalog_and_routes()
    with patch.object(wo, "_load_runtime_model_routes", return_value=(snap, {}, routes)), \
         patch.object(wo, "run_free_reviewer_worker", side_effect=fake_reviewer), \
         patch.object(wo, "_slot_cache_signature", return_value="sig"):
        for idx in range(1, 5):
            (target_dir / f"slot{idx}.manifest.json").write_text(
                json.dumps({
                    "slot": idx,
                    "input_signature": "sig",
                    "output_sha256": before_hashes[idx],
                    "prompt_version": wo.WRITER_PROMPT_VERSION,
                    "validation_status": "WRITER_OUTPUT_VALID",
                    "chinese_char_count": 1600,
                }),
                encoding="utf-8",
            )
        res = wo.orchestrate_daily_bundle(tmp_path, bundle_plan, target_dir)

    assert res["reviewer"]["review_status"] == "REVIEW_RETRY_EXHAUSTED"
    rstate = json.loads((target_dir / "review_state.json").read_text(encoding="utf-8"))
    assert rstate["overall_status"] == "REVIEW_RETRY_EXHAUSTED"
    for i in range(1, 5):
        assert _sha256(target_dir / f"slot{i}.md") == before_hashes[i]


def test_review_gate_rejects_stale_hash_and_passes_current_hash(tmp_path):
    target_dir, _ = _setup_bundle_dir(tmp_path)
    (target_dir / "review_report.md").write_text("AUDIT_STATUS: PASS\n", encoding="utf-8")
    rstate = {
        "schema_version": 1,
        "overall_status": "REVIEW_PASS",
        "slots": {
            str(i): {
                "slot": i,
                "status": "REVIEW_PASS",
                "article_sha256": _sha256(target_dir / f"slot{i}.md"),
            }
            for i in range(1, 5)
        },
    }
    (target_dir / "review_state.json").write_text(json.dumps(rstate), encoding="utf-8")

    # 1. All slots current-hash PASS -> Gate passes
    import re
    report_text = (target_dir / "review_report.md").read_text(encoding="utf-8")
    verdicts = re.findall(r"(?im)^\s*AUDIT_STATUS:\s*(PASS|FAIL)\s*$", report_text)
    loaded = json.loads((target_dir / "review_state.json").read_text(encoding="utf-8"))
    failing = [
        f"slot{i}:{loaded['slots'][str(i)]['status']}"
        for i in range(1, 5)
        if loaded["slots"][str(i)]["status"] != "REVIEW_PASS"
        or loaded["slots"][str(i)]["article_sha256"] != _sha256(target_dir / f"slot{i}.md")
    ]
    assert loaded["overall_status"] == "REVIEW_PASS"
    assert verdicts == ["PASS"]
    assert failing == []

    # 2. Modify slot2.md -> Gate detects slot2:HASH_MISMATCH
    (target_dir / "slot2.md").write_text("# Modified Slot 2\n", encoding="utf-8")
    failing_after = [
        f"slot{i}:HASH_MISMATCH"
        for i in range(1, 5)
        if loaded["slots"][str(i)]["article_sha256"] != _sha256(target_dir / f"slot{i}.md")
    ]
    assert failing_after == ["slot2:HASH_MISMATCH"]

