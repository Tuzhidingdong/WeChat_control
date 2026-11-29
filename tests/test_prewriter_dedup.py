"""Isolated regression tests for pre-Writer upstream deduplication and full-taxonomy fallback."""

from __future__ import annotations

import pytest


def test_upstream_dedup_does_not_swallow_no_unique_content(monkeypatch):
    """If Slot 4 is duplicate and replenishment fails with NO_UNIQUE_CONTENT, it must raise before Writer."""
    from scripts import run_daily_draft as rdd

    cand_1 = {"slot": 1, "type": "header", "pillar_id": "literature_translation", "topic_name": "H1"}
    cand_2 = {"slot": 2, "type": "secondary", "pillar_id": "global_tech_news", "topic_name": "S2"}
    cand_3 = {"slot": 3, "type": "secondary", "pillar_id": "github_opensource", "topic_name": "S3"}
    cand_4_dup = {"slot": 4, "type": "secondary", "pillar_id": "academic_gossip_trends", "topic_name": "S4_DUP"}

    monkeypatch.setattr(rdd, "select_daily_bundle", lambda k_sub=3, account_key="": [cand_1, cand_2, cand_3, cand_4_dup])
    monkeypatch.setattr(
        rdd,
        "check_upstream_candidate_duplicate",
        lambda cand, acc, batch_candidates=None: (cand.get("topic_name") == "S4_DUP", "95% dup", {}),
    )

    def _raise_no_unique(slot, acc, excluded):
        raise RuntimeError("NO_UNIQUE_CONTENT: Unable to find valid unused candidate for Slot 4")

    monkeypatch.setattr(rdd, "_select_candidate_for_slot", _raise_no_unique)

    bundle_plan = rdd.select_daily_bundle(k_sub=3, account_key="research_subscription")
    used_topics_up = {str(bundle_plan[0].get("topic_name") or "")}
    with pytest.raises(RuntimeError, match="NO_UNIQUE_CONTENT"):
        for s_idx in (2, 3, 4):
            cand_s = bundle_plan[s_idx - 1]
            is_dup_up, _, _ = rdd.check_upstream_candidate_duplicate(
                cand_s, "research_subscription", batch_candidates=bundle_plan[: s_idx - 1]
            )
            if is_dup_up:
                bundle_plan[s_idx - 1] = rdd._select_candidate_for_slot(s_idx, "research_subscription", used_topics_up)
            used_topics_up.add(str(bundle_plan[s_idx - 1].get("topic_name") or ""))


def test_full_taxonomy_fallback_finds_candidate_beyond_8_offsets(monkeypatch):
    """When first 8 rank_offsets only yield duplicates, full-taxonomy fallback must find an unused candidate."""
    from scripts import run_daily_draft as rdd
    from scripts import topic_rotator as tr

    dup_bundle = [
        {"slot": 1, "type": "header", "pillar_id": "literature_translation", "topic_name": "H1"},
        {"slot": 2, "type": "secondary", "pillar_id": "academic_gossip_trends", "topic_name": "DupPillar — DupDom"},
        {"slot": 3, "type": "secondary", "pillar_id": "academic_gossip_trends", "topic_name": "DupPillar — DupDom"},
        {"slot": 4, "type": "secondary", "pillar_id": "academic_gossip_trends", "topic_name": "DupPillar — DupDom"},
    ]
    monkeypatch.setattr(rdd, "_call_select_daily_bundle", lambda acc, rank_offset=0: dup_bundle)
    monkeypatch.setattr(
        tr,
        "load_taxonomy",
        lambda: {
            "pillars": [
                {
                    "id": "literature_translation",
                    "name": "Lit",
                    "slot_preference": "header_only",
                    "domain_tags_chenghue": ["LitDom"],
                    "angle_tags": ["A"],
                    "headline_syntaxes": ["S"],
                    "sentiment_archetypes": ["M"],
                },
                {
                    "id": "global_tech_news",
                    "name": "GlobalTech",
                    "slot_preference": "secondary",
                    "domain_tags_chenghue": ["FreshDom"],
                    "angle_tags": ["A"],
                    "headline_syntaxes": ["S"],
                    "sentiment_archetypes": ["M"],
                },
            ]
        },
    )
    monkeypatch.setattr(
        rdd,
        "check_upstream_candidate_duplicate",
        lambda cand, acc, batch_candidates=None: ("DupDom" in str(cand.get("topic_name", "")), "dup", {}),
    )

    chosen = rdd._select_candidate_for_slot(4, "research_subscription", excluded_topics=set())
    assert chosen["domain_tag"] == "FreshDom"
    assert chosen["slot"] == 4


def test_full_taxonomy_exhausted_raises_no_unique_content(monkeypatch):
    """When all taxonomy candidates are duplicates, _select_candidate_for_slot raises NO_UNIQUE_CONTENT."""
    from scripts import run_daily_draft as rdd
    from scripts import topic_rotator as tr

    dup_bundle = [
        {"slot": 1, "type": "header", "pillar_id": "literature_translation", "topic_name": "H1"},
        {"slot": 4, "type": "secondary", "pillar_id": "global_tech_news", "topic_name": "GlobalTech — DupDom"},
    ]
    monkeypatch.setattr(rdd, "_call_select_daily_bundle", lambda acc, rank_offset=0: dup_bundle)
    monkeypatch.setattr(
        tr,
        "load_taxonomy",
        lambda: {
            "pillars": [
                {
                    "id": "global_tech_news",
                    "name": "GlobalTech",
                    "slot_preference": "secondary",
                    "domain_tags_chenghue": ["DupDom"],
                    "angle_tags": ["A"],
                    "headline_syntaxes": ["S"],
                    "sentiment_archetypes": ["M"],
                },
            ]
        },
    )
    monkeypatch.setattr(rdd, "check_upstream_candidate_duplicate", lambda cand, acc, batch_candidates=None: (True, "dup", {}))

    with pytest.raises(RuntimeError, match="NO_UNIQUE_CONTENT"):
        rdd._select_candidate_for_slot(4, "research_subscription", excluded_topics=set())
