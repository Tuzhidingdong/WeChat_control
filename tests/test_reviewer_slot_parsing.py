"""Regression tests for Reviewer slot-level parsing and Stage 6 recovery."""

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

from worker_orchestrator import parse_slot_review_report, _extract_article_review_issues


def test_historical_round1_fail_report_only_flags_slot_1():
    report_path = (
        ROOT
        / "data"
        / "daily_runs"
        / "2026-11-14"
        / "guoke_lowcarbon"
        / "20261114T183236-4394ea35"
        / "review_report.round1.fail.md"
    )
    text = report_path.read_text(encoding="utf-8")
    parsed = parse_slot_review_report(text, slot_count=4)
    assert parsed["slot_verdicts"][1] == "FAIL"
    assert parsed["slot_verdicts"][2] == "PASS"
    assert parsed["slot_verdicts"][3] == "PASS"
    assert parsed["slot_verdicts"][4] == "PASS"
    assert sorted(parsed["slot_issues"].keys()) == [1]


def test_slot_1_fail_slots_2_to_4_pass():
    report = """AUDIT_STATUS: FAIL
SLOT_1_STATUS: FAIL
SLOT_2_STATUS: PASS
SLOT_3_STATUS: PASS
SLOT_4_STATUS: PASS
- [Slot 1] 图片嵌入顺序错误：必须修复为 图 1、图 2 顺序。
- [Slot 2] 未发现违法违规表述，通过。
- [Slot 3] 中文字符数超过 1000 字红线，通过。
- [Slot 4] 版式与标题层级完整，通过。
"""
    parsed = parse_slot_review_report(report, slot_count=4)
    assert parsed["slot_verdicts"] == {1: "FAIL", 2: "PASS", 3: "PASS", 4: "PASS"}
    assert sorted(parsed["slot_issues"].keys()) == [1]


def test_all_slots_pass_with_non_blocking_warning_triggers_no_writer():
    report = """AUDIT_STATUS: PASS
- [Slot 1] 未发现违法违规表述，通过。
- [Slot 2] 未发现违法违规表述，通过。
- [Slot 3] 未发现违法违规表述，通过。
- [Slot 4] 未发现违法违规表述，通过。
- 提示：建议下次进一步丰富导语过渡句（非阻断建议）。
"""
    parsed = parse_slot_review_report(report, slot_count=4)
    assert all(v == "PASS" for v in parsed["slot_verdicts"].values())
    assert parsed["slot_issues"] == {}


def test_multiple_slots_fail_only_repairs_failed_slots():
    report = """AUDIT_STATUS: FAIL
- [Slot 1] 未发现违法违规表述，通过。
- [Slot 2] 存在未替换占位符 {{FIG1_URL}}，必须修复。
- [Slot 3] 中文字符数超过 1000 字红线，通过。
- [Slot 4] 字数不足 1000 汉字，必须修复。
"""
    issues = _extract_article_review_issues(report, slot_count=4)
    assert sorted(issues.keys()) == [2, 4]


def test_missing_explicit_slot_verdicts_does_not_default_all_four_to_fail():
    report = """AUDIT_STATUS: FAIL
本文整体可读性尚可，但未给出具体篇目编号与缺陷位置。
"""
    parsed = parse_slot_review_report(report, slot_count=4)
    assert parsed["slot_verdicts"] == {1: "UNKNOWN", 2: "UNKNOWN", 3: "UNKNOWN", 4: "UNKNOWN"}
    assert parsed["slot_issues"] == {}


def test_same_slot_with_positive_and_negative_findings_is_fail():
    report = """AUDIT_STATUS: FAIL
- [Slot 2] 未发现违法违规或敏感表述，通过。
- [Slot 2] 但存在未替换占位符，必须修复。
- [Slot 3] 未发现违法违规或敏感表述，通过。
"""
    parsed = parse_slot_review_report(report, slot_count=4)
    assert parsed["slot_verdicts"][2] == "FAIL"
    assert parsed["slot_verdicts"][3] == "PASS"
    assert sorted(parsed["slot_issues"].keys()) == [2]


def test_historical_20261115_pass_report_with_negated_missing_phrase():
    report_path = (
        ROOT
        / "data"
        / "daily_runs"
        / "2026-11-14"
        / "guoke_lowcarbon"
        / "20261114T183236-4394ea35"
        / "review_report.md"
    )
    text = report_path.read_text(encoding="utf-8")
    parsed = parse_slot_review_report(text, slot_count=4)
    assert parsed["slot_verdicts"] == {1: "PASS", 2: "PASS", 3: "PASS", 4: "PASS"}
    assert parsed["slot_issues"] == {}

