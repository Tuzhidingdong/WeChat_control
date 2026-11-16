import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts import dedup_checker
from scripts.run_daily_draft import build_topic_confirmation_record


def test_norskov_variant_rejected_upstream(monkeypatch):
    fake_ledger = {
        "articles": [
            {
                "account": "guoke_lowcarbon",
                "title": "Nørskov 团队开源 CatMAP 框架：微动力学模拟与火山图绘制实操指南",
                "doi": "10.1000/catmap-1",
            }
        ]
    }
    monkeypatch.setattr(dedup_checker, "load_ledger", lambda: fake_ledger)
    cand = {"topic_name": "诺斯科夫团队微动力学模拟与火山图绘制新范式", "doi": ""}
    is_dup, reason, details = dedup_checker.check_upstream_candidate_duplicate(cand, "guoke_lowcarbon")
    assert is_dup is True
    assert details["match_type"] in ("HISTORY_LEDGER", "NORMALIZED_TOPIC")


def test_different_research_object_not_falsely_rejected(monkeypatch):
    fake_ledger = {
        "articles": [
            {
                "account": "guoke_lowcarbon",
                "title": "单原子铁催化剂在二氧化碳电还原中的配位调控机制",
                "doi": "10.1000/fe-sac",
            }
        ]
    }
    monkeypatch.setattr(dedup_checker, "load_ledger", lambda: fake_ledger)
    cand = {"topic_name": "钙钛矿太阳能电池界面钝化与长期稳定性研究进展", "doi": "10.1000/perovskite"}
    is_dup, reason, _ = dedup_checker.check_upstream_candidate_duplicate(cand, "guoke_lowcarbon")
    assert is_dup is False
    assert reason == "PASS"


def test_cross_slot_duplicate_caught_upstream(monkeypatch):
    monkeypatch.setattr(dedup_checker, "load_ledger", lambda: {"articles": []})
    existing = [{"topic_name": "绿色氢能电解槽质子交换膜衰减机理", "doi": "10.1000/pem-1"}]
    cand = {"topic_name": "绿色氢能电解槽质子交换膜衰减机理研究", "doi": ""}
    is_dup, _, details = dedup_checker.check_upstream_candidate_duplicate(cand, "guoke_lowcarbon", batch_candidates=existing)
    assert is_dup is True
    assert details["match_type"] == "CROSS_SLOT_TOPIC"


def test_topic_confirmation_record_schema():
    cand = {
        "topic_id": "t-004",
        "topic_name": "工业催化反应器传质强化新策略",
        "domain_tag": "低碳化工",
        "angle_tag": "工程放大",
        "doi": "10.1000/reactor-1",
    }
    rec = build_topic_confirmation_record(4, cand, "guoke_lowcarbon", history_snapshot_sha256="abc123")
    for key in (
        "slot_id", "topic_id", "confirmed_title", "canonical_topic",
        "core_subject", "research_question", "key_method_or_tool",
        "expected_content_scope", "source_reference", "duplicate_check_result",
        "duplicate_check_version", "checked_history_snapshot",
        "topic_fingerprint", "confirmation_timestamp",
    ):
        assert key in rec
    assert rec["slot_id"] == 4
    assert rec["duplicate_check_result"] == "PASS"
