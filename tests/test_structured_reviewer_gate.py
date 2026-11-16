import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from worker_orchestrator import parse_structured_review_json, render_review_markdown


def _make_payload(
    overall="PASS",
    slot_verdicts=None,
    attempt_id="att-001",
    hashes=None,
    schema_version="1.0",
):
    slot_verdicts = slot_verdicts or {1: "PASS", 2: "PASS", 3: "PASS", 4: "PASS"}
    hashes = hashes if hashes is not None else {f"slot{i}": f"hash{i}" for i in range(1, 5)}
    slots = []
    for i in sorted(slot_verdicts):
        v = slot_verdicts[i]
        slots.append(
            {
                "slot": i,
                "verdict": v,
                "comments": f"Slot {i} {v}",
                "findings": [f"Defect in slot {i}"] if v == "FAIL" else [],
            }
        )
    return {
        "schema_version": schema_version,
        "review_attempt_id": attempt_id,
        "article_hashes": hashes,
        "overall_verdict": overall,
        "slots": slots,
    }


def test_1_all_pass():
    raw = json.dumps(_make_payload())
    res = parse_structured_review_json(raw, expected_attempt_id="att-001", expected_hashes={f"slot{i}": f"hash{i}" for i in range(1, 5)})
    assert res["status"] == "VALID_PASS"
    assert res["overall_verdict"] == "PASS"
    assert res["failed_slots"] == []


def test_2_single_slot_fail():
    raw = json.dumps(_make_payload(overall="FAIL", slot_verdicts={1: "FAIL", 2: "PASS", 3: "PASS", 4: "PASS"}))
    res = parse_structured_review_json(raw)
    assert res["status"] == "VALID_FAIL"
    assert res["failed_slots"] == [1]
    assert 1 in res["slot_issues"] and 2 not in res["slot_issues"]


def test_3_multi_slot_fail():
    raw = json.dumps(_make_payload(overall="FAIL", slot_verdicts={1: "PASS", 2: "FAIL", 3: "FAIL", 4: "PASS"}))
    res = parse_structured_review_json(raw)
    assert res["status"] == "VALID_FAIL"
    assert res["failed_slots"] == [2, 3]


def test_4_fenced_json_extracted():
    raw = "```json\n" + json.dumps(_make_payload()) + "\n```"
    res = parse_structured_review_json(raw)
    assert res["status"] == "VALID_PASS"


def test_5_truncated_json():
    raw = '{"schema_version": "1.0", "overall_verdict": "PASS", "slots": ['
    res = parse_structured_review_json(raw)
    assert res["status"] == "OUTPUT_TRUNCATED"


def test_6_invalid_non_json():
    res = parse_structured_review_json("AUDIT_STATUS: PASS\nSome markdown text")
    assert res["status"] == "OUTPUT_INVALID"


def test_7_missing_slot():
    raw = json.dumps(_make_payload(slot_verdicts={1: "PASS", 2: "PASS", 3: "PASS"}))
    res = parse_structured_review_json(raw, slot_count=4)
    assert res["status"] == "OUTPUT_INVALID"


def test_8_duplicate_slot():
    payload = _make_payload()
    payload["slots"][1]["slot"] = 1
    res = parse_structured_review_json(json.dumps(payload))
    assert res["status"] == "OUTPUT_INVALID"


def test_9_contradictory_pass_with_slot_fail():
    raw = json.dumps(_make_payload(overall="PASS", slot_verdicts={1: "FAIL", 2: "PASS", 3: "PASS", 4: "PASS"}))
    res = parse_structured_review_json(raw)
    assert res["status"] == "OUTPUT_INVALID"


def test_10_contradictory_fail_with_all_pass():
    raw = json.dumps(_make_payload(overall="FAIL", slot_verdicts={1: "PASS", 2: "PASS", 3: "PASS", 4: "PASS"}))
    res = parse_structured_review_json(raw)
    assert res["status"] == "OUTPUT_INVALID"


def test_11_attempt_id_mismatch():
    raw = json.dumps(_make_payload(attempt_id="att-999"))
    res = parse_structured_review_json(raw, expected_attempt_id="att-001")
    assert res["status"] == "OUTPUT_INVALID"


def test_12_article_hash_mismatch_and_markdown_render():
    payload = _make_payload(hashes={"slot1": "wrong", "slot2": "hash2", "slot3": "hash3", "slot4": "hash4"})
    res = parse_structured_review_json(json.dumps(payload), expected_hashes={f"slot{i}": f"hash{i}" for i in range(1, 5)})
    assert res["status"] == "HASH_MISMATCH"
    md = render_review_markdown(payload)
    assert "AUDIT_STATUS: PASS" in md
    assert "[Slot 1] PASS" in md


def _setup_fake_run_dir(tmp_path: Path):
    run_dir = tmp_path / "run_001"
    run_dir.mkdir(parents=True, exist_ok=True)
    for i in range(1, 5):
        (run_dir / f"slot{i}.md").write_text(f"# Slot {i}\n" + ("测试内容。" * 400), encoding="utf-8")
    return run_dir


def _run_gate_with_fake_reviewer(tmp_path: Path, monkeypatch, reviewer_outputs: list[str], writer_calls: list[int]):
    import worker_orchestrator as wo

    run_dir = _setup_fake_run_dir(tmp_path)
    idx_holder = {"i": 0}

    def fake_reviewer(project_root, target_dir, **kwargs):
        i = min(idx_holder["i"], len(reviewer_outputs) - 1)
        idx_holder["i"] += 1
        raw = reviewer_outputs[i]
        (target_dir / "review_report.md").write_text(raw, encoding="utf-8")
        return {"success": True, "job_id": f"rev-job-{i+1}", "model": "fake-rev", "terminal_state": "completed", "report_file": str(target_dir / "review_report.md"), "usage": {}}

    def fake_writer(project_root, slot_idx, target_dir, **kwargs):
        writer_calls.append(slot_idx)
        (target_dir / f"slot{slot_idx}.md").write_text(f"# Slot {slot_idx} repaired\n" + ("修复内容。" * 400), encoding="utf-8")
        return {"success": True, "job_id": f"w-job-{slot_idx}", "model": "fake-writer", "terminal_state": "completed", "output_file": str(target_dir / f"slot{slot_idx}.md"), "usage": {}}

    monkeypatch.setattr(wo, "run_free_reviewer_worker", fake_reviewer)
    monkeypatch.setattr(wo, "run_free_writer_worker", fake_writer)
    return wo, run_dir


def test_orchestrator_fake_worker_all_pass(tmp_path, monkeypatch):
    writer_calls = []
    pass_json = json.dumps(_make_payload())
    wo, run_dir = _run_gate_with_fake_reviewer(tmp_path, monkeypatch, [pass_json], writer_calls)
    res = wo.run_free_reviewer_worker(str(tmp_path), run_dir)
    parsed = wo.parse_structured_review_json((run_dir / "review_report.md").read_text(encoding="utf-8"))
    assert res["success"] is True
    assert parsed["status"] == "VALID_PASS"
    assert writer_calls == []


def test_orchestrator_fake_worker_single_slot_fail_then_pass(tmp_path, monkeypatch):
    writer_calls = []
    fail_json = json.dumps(_make_payload(overall="FAIL", slot_verdicts={1: "FAIL", 2: "PASS", 3: "PASS", 4: "PASS"}))
    pass_json = json.dumps(_make_payload())
    wo, run_dir = _run_gate_with_fake_reviewer(tmp_path, monkeypatch, [fail_json, pass_json], writer_calls)
    wo.run_free_reviewer_worker(str(tmp_path), run_dir)
    p1 = wo.parse_structured_review_json((run_dir / "review_report.md").read_text(encoding="utf-8"))
    assert p1["status"] == "VALID_FAIL"
    assert p1["failed_slots"] == [1]
    for s in p1["failed_slots"]:
        wo.run_free_writer_worker(str(tmp_path), s, run_dir)
    assert writer_calls == [1]
    wo.run_free_reviewer_worker(str(tmp_path), run_dir)
    p2 = wo.parse_structured_review_json((run_dir / "review_report.md").read_text(encoding="utf-8"))
    assert p2["status"] == "VALID_PASS"


def test_orchestrator_fake_worker_invalid_json(tmp_path, monkeypatch):
    writer_calls = []
    wo, run_dir = _run_gate_with_fake_reviewer(tmp_path, monkeypatch, ["NOT JSON AT ALL"], writer_calls)
    wo.run_free_reviewer_worker(str(tmp_path), run_dir)
    parsed = wo.parse_structured_review_json((run_dir / "review_report.md").read_text(encoding="utf-8"))
    assert parsed["status"] == "OUTPUT_INVALID"
    assert writer_calls == []


def test_orchestrator_fake_worker_truncated_json(tmp_path, monkeypatch):
    writer_calls = []
    wo, run_dir = _run_gate_with_fake_reviewer(tmp_path, monkeypatch, ['{"schema_version": "1.0", "slots": ['], writer_calls)
    wo.run_free_reviewer_worker(str(tmp_path), run_dir)
    parsed = wo.parse_structured_review_json((run_dir / "review_report.md").read_text(encoding="utf-8"))
    assert parsed["status"] == "OUTPUT_TRUNCATED"
    assert writer_calls == []
