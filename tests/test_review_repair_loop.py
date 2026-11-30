import hashlib
import json
import sys
import tempfile
import unittest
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



def _exercise_slot1_writer_repair_reassembles_before_editor_reviewer_with_new_hash_bound_input(
    tmp_path: Path
):
    target_dir = tmp_path / "run_slot1"
    target_dir.mkdir()
    paper_dir = tmp_path / "paper"
    paper_dir.mkdir()
    paper_bundle_path = paper_dir / "full_paper_bundle.json"
    paper_bundle_path.write_text(
        json.dumps({
            "figures": [{
                "fig_id": 1,
                "label": "Fig. 1",
                "subpanels_detected": ["a"],
                "full_caption": "Figure 1 source caption.",
            }]
        }),
        encoding="utf-8",
    )

    translation_dir = tmp_path / "translation"
    review_shard_dir = translation_dir / "review_shards"
    review_shard_dir.mkdir(parents=True)
    captions_source = (
        "FIGURE_ID: 1\n"
        "ALLOWED_SUBPANELS: a\n"
        "ORIGINAL_CAPTION:\n"
        "Figure 1 source caption.\n"
    )
    caption_chunk_text = "图 1（a）经审核的图注翻译。"
    caption_chunk_path = translation_dir / "caption_chunk_1.md"
    caption_chunk_path.write_text(caption_chunk_text, encoding="utf-8")
    translated_captions = "FIGURE_ID: 1\n" + caption_chunk_text + "\n"
    captions_source_path = translation_dir / "figure_captions_source.md"
    captions_zh_path = translation_dir / "figure_captions_zh.md"
    captions_source_bytes = captions_source.encode("utf-8")
    translated_captions_bytes = translated_captions.encode("utf-8")
    captions_source_path.write_bytes(captions_source_bytes)
    captions_zh_path.write_bytes(translated_captions_bytes)

    source_shard = review_shard_dir / "src_captions_01.md"
    translated_shard = review_shard_dir / "zh_captions_01.md"
    source_shard.write_bytes(captions_source_bytes)
    translated_shard.write_bytes(translated_captions_bytes)
    shard_hashes = {
        source_shard.name: _sha256(source_shard),
        translated_shard.name: _sha256(translated_shard),
    }

    translation_review_text = "TRANSLATION_STATUS: PASS\nReviewer approved caption translation.\n"
    translation_review_path = translation_dir / "translation_review.md"
    translation_review_bytes = translation_review_text.encode("utf-8")
    translation_review_path.write_bytes(translation_review_bytes)
    report_sha = hashlib.sha256(translation_review_bytes).hexdigest()
    report_text_sha = hashlib.sha256(translation_review_bytes.decode("utf-8").encode("utf-8")).hexdigest()
    caption_source_sha = hashlib.sha256(captions_source_bytes).hexdigest()
    translated_caption_sha = hashlib.sha256(translated_captions_bytes).hexdigest()
    chunk_sha = _sha256(caption_chunk_path)
    source_caption_sha = hashlib.sha256(b"Figure 1 source caption.").hexdigest()
    translation_manifest = {
        "complete": True,
        "status": "complete",
        "review_status": "PASS",
        "caption_source_sha256": caption_source_sha,
        "figure_captions_sha256": translated_caption_sha,
        "review_job_id": "translation-review-job",
        "review_model": "translation-reviewer",
        "review_input_signature": "translation-review-input",
        "review_round": 0,
        "review_report_sha256": report_sha,
        "review_text_sha256": report_text_sha,
        "review_shard_sha256": shard_hashes,
        "review_path": str(translation_review_path),
        "figure_caption_identity_map": [{
            "figure_id": 1,
            "source_caption_sha256": source_caption_sha,
            "translation_chunk_ids": ["caption-chunk-1"],
            "translation_input_sha256": [source_caption_sha],
            "translation_output_sha256": [chunk_sha],
        }],
        "caption_chunks": [{
            "state": "complete",
            "chunk_id": "caption-chunk-1",
            "input_sha256": source_caption_sha,
            "output_path": str(caption_chunk_path),
            "output_sha256": chunk_sha,
        }],
    }
    translation_manifest_path = translation_dir / "translation_manifest.json"
    translation_manifest_path.write_text(
        json.dumps(translation_manifest, ensure_ascii=False),
        encoding="utf-8",
    )
    translation_review_job_path = translation_dir / "translation_review_job.json"
    translation_review_job_path.write_text(
        json.dumps({
            "state": "completed",
            "job_id": "translation-review-job",
            "model_id": "translation-reviewer",
            "input_signature": "translation-review-input",
            "review_round": 0,
            "output_sha256": report_sha,
            "report_sha256": report_text_sha,
            "shard_sha256": shard_hashes,
        }),
        encoding="utf-8",
    )

    initial_body = "初始科研论述内容" * 320
    slot1_path = target_dir / "slot1.md"
    slot1_path.write_text(
        "# 初始文章标题\n\n"
        + initial_body
        + "\n\n## 图 1 实验结果\n<!-- FIGURE_CAPTION_SLOT: 1 -->\n",
        encoding="utf-8",
    )
    slot1_manifest_path = target_dir / "slot1.manifest.json"
    slot1_manifest_path.write_text(
        json.dumps({"slot": 1, "output_sha256": _sha256(slot1_path)}),
        encoding="utf-8",
    )

    class Snapshot:
        source = "fixture"

    routes = {
        "writer": [{"model_id": "writer-fixture"}],
        "reviewer": [{"model_id": "editor-reviewer-fixture"}],
    }
    writer_bundle_result = {
        "slots": [{}],
        "full_translation_path": str(translation_dir / "full_translation.md"),
        "translated_captions_path": str(captions_zh_path),
        "_runtime": {
            "snapshot": Snapshot(),
            "routes": routes,
            "allow_over_limit": False,
            "full_translation_path": translation_dir / "full_translation.md",
            "translated_captions_path": captions_zh_path,
        },
    }

    reviewer_events = []
    def fake_reviewer(project_root, run_dir, **kwargs):
        article_sha = _sha256(slot1_path)
        writer_manifest_sha = _sha256(slot1_manifest_path)
        expected_inputs = {
            "prompt_version": "wechat-review-v3",
            "reviewer_models": ["editor-reviewer-fixture"],
            "slot_outputs": [{
                "slot": 1,
                "markdown_sha256": article_sha,
                "writer_manifest_sha256": writer_manifest_sha,
            }],
            "translation_manifest_sha256": _sha256(translation_manifest_path),
        }
        review_signature = hashlib.sha256(
            json.dumps(
                expected_inputs,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()
        expected_attempt_signature = hashlib.sha256(
            f"{review_signature}:output_retry:0".encode("utf-8")
        ).hexdigest()
        assert kwargs["resume_signature"] == expected_attempt_signature
        reviewer_events.append({
            "article_sha256": article_sha,
            "writer_manifest_sha256": writer_manifest_sha,
            "review_input_signature": kwargs["resume_signature"],
        })
        (run_dir / "review_report.md").write_text(
            f"EDITOR_REVIEW_ATTEMPT: {len(reviewer_events)}\n",
            encoding="utf-8",
        )
        return {
            "success": True,
            "job_id": f"editor-review-job-{len(reviewer_events)}",
            "model": "editor-reviewer-fixture",
            "terminal_state": "completed",
            "usage": {},
        }

    def fake_writer(project_root, item, slot_file, **kwargs):
        slot_file.write_text(
            "# 修订后的文章标题\n\n"
            + ("修订后完整科研论述与结果分析" * 320)
            + "\n\n## 图 1 实验结果\n<!-- FIGURE_CAPTION_SLOT: 1 -->\n",
            encoding="utf-8",
        )
        return {
            "success": True,
            "job_id": "writer-repair-job",
            "model": "writer-fixture",
            "terminal_state": "completed",
        }

    parse_calls = {"count": 0}
    def fake_parse(_raw_text, **kwargs):
        parse_calls["count"] += 1
        if parse_calls["count"] == 1:
            return {"status": "VALID_FAIL", "slot_issues": {1: ["Slot 1 needs a targeted correction."]}}
        return {"status": "VALID_PASS", "slot_issues": {}}

    with patch.object(wo, "run_free_reviewer_worker", side_effect=fake_reviewer), \\
         patch.object(wo, "run_free_writer_worker", side_effect=fake_writer), \\
         patch.object(wo, "parse_structured_review_json", side_effect=fake_parse), \\
         patch.object(wo, "_slot_cache_signature", return_value="fixture-slot-signature"):
        result = wo.orchestrate_editor_review(
            project_root=str(tmp_path),
            bundle_plan=[{
                "slot": 1,
                "topic_id": "paper-topic",
                "topic_name": "Paper topic",
                "slot_type": "header",
            }],
            target_dir=target_dir,
            writer_bundle_result=writer_bundle_result,
            paper_bundle_path=paper_bundle_path,
            figures_cdn_map={1: "https://mmbiz.qpic.cn/figure-1.png"},
        )

    assert result["reviewer"]["review_status"] == "REVIEW_PASS"
    assert len(reviewer_events) == 2
    assert reviewer_events[0]["article_sha256"] != reviewer_events[1]["article_sha256"]
    assert reviewer_events[0]["review_input_signature"] != reviewer_events[1]["review_input_signature"]
    assert reviewer_events[1]["article_sha256"] == _sha256(slot1_path)
    assert reviewer_events[1]["writer_manifest_sha256"] == _sha256(slot1_manifest_path)
    assert "修订后的文章标题" in slot1_path.read_text(encoding="utf-8")
    assert "![图 1 ｜" in slot1_path.read_text(encoding="utf-8")
    final_review_state = json.loads((target_dir / "review_state.json").read_text(encoding="utf-8"))
    assert final_review_state["slots"]["1"]["article_sha256"] == reviewer_events[1]["article_sha256"]


class TestSlot1EditorReviewRegression(unittest.TestCase):
    def test_writer_repair_is_reassembled_and_reviewed_with_the_current_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            _exercise_slot1_writer_repair_reassembles_before_editor_reviewer_with_new_hash_bound_input(
                Path(tmp)
            )
