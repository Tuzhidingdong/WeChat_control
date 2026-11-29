"""Isolated regression tests for candidate pool root-cause fix (domain tag reuse,
source-backed deduplication, dual-account isolation, legacy plan compatibility,
and source discovery status distinction).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts import dedup_checker, run_daily_draft, topic_rotator


def _write_isolated_ledger(tmp_path: Path, monkeypatch, records: list[dict]) -> Path:
    ledger_path = tmp_path / "history_ledger.json"
    ledger_path.write_text(
        json.dumps({"version": "1.0.0", "records": records}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    monkeypatch.setattr(dedup_checker, "LEDGER_PATH", ledger_path)
    return ledger_path


def test_01_domain_tag_reusable_across_days_for_new_article(tmp_path, monkeypatch):
    """Test 1: Historical domain_tag=X must NOT block a new distinct article in domain X."""
    _write_isolated_ledger(
        tmp_path,
        monkeypatch,
        [
            {
                "id": "hist_1",
                "appmsgid": "1001",
                "account": "guoke_lowcarbon",
                "slot": 2,
                "pillar_id": "global_tech_news",
                "topic_name": "全球前沿科技与产业突破 — 兆瓦级PEM/AEM绿氢电解槽",
                "title": "全球前沿科技与产业突破 — 兆瓦级PEM/AEM绿氢电解槽",
                "source_url": "https://example.org/hydrogen-old",
                "doi": "",
                "micro_tags": {"domain_tag": "兆瓦级PEM/AEM绿氢电解槽"},
                "content_hash": "hash_old_1",
                "sample_ngrams": [],
            }
        ],
    )
    # New distinct article under the exact same domain_tag
    cand = {
        "slot": 2,
        "type": "secondary",
        "pillar_id": "global_tech_news",
        "pillar_name": "全球前沿科技与产业突破",
        "domain_tag": "兆瓦级PEM/AEM绿氢电解槽",
        "source_title": "10 MW Alkaline-PEM Hybrid Electrolyzer Achieves 82% Efficiency in Grid-Coupled Trial",
        "source_url": "https://example.org/hydrogen-new-2026",
        "topic_name": "全球前沿科技与产业突破 — 10 MW Alkaline-PEM Hybrid Electrolyzer Achieves 82% Efficiency in Grid-Coupled Trial",
        "candidate_kind": "source_backed",
        "source_backed": True,
    }
    is_dup, reason, _ = dedup_checker.check_upstream_candidate_duplicate(cand, "guoke_lowcarbon")
    assert not is_dup, f"Same domain_tag with a new article must pass, got: {reason}"


def test_02_same_doi_rejected_regardless_of_tag_pillar_or_account(tmp_path, monkeypatch):
    """Test 2: Same DOI must be rejected even if domain_tag, pillar_id, and account change."""
    _write_isolated_ledger(
        tmp_path,
        monkeypatch,
        [
            {
                "id": "hist_doi",
                "appmsgid": "1002",
                "account": "guoke_lowcarbon",
                "slot": 1,
                "title": "Original Paper Title",
                "doi": "10.1038/s41467-024-52074-2",
                "content_hash": "hash_doi_1",
                "sample_ngrams": [],
            }
        ],
    )
    cand = {
        "slot": 2,
        "type": "secondary",
        "pillar_id": "academic_gossip_trends",
        "domain_tag": "Completely Different Tag",
        "source_title": "Completely Different Paraphrased Title",
        "doi": "10.1038/S41467-024-52074-2",
        "candidate_kind": "source_backed",
        "source_backed": True,
    }
    is_dup, reason, _ = dedup_checker.check_upstream_candidate_duplicate(cand, "research_subscription")
    assert is_dup and "DOI" in reason


def test_03_same_normalized_url_rejected(tmp_path, monkeypatch):
    """Test 3: Same source URL after normalization (scheme/host case, utm params, trailing slash) must be rejected."""
    _write_isolated_ledger(
        tmp_path,
        monkeypatch,
        [
            {
                "id": "hist_url",
                "appmsgid": "1003",
                "account": "guoke_lowcarbon",
                "slot": 2,
                "title": "OpenAI Releases New Reasoning Model",
                "source_url": "https://openai.com/index/new-model/",
                "content_hash": "hash_url_1",
                "sample_ngrams": [],
            }
        ],
    )
    cand = {
        "slot": 3,
        "type": "secondary",
        "pillar_id": "global_tech_news",
        "domain_tag": "大模型推理",
        "source_title": "Different Headline Referring to Same Post",
        "source_url": "HTTPS://OpenAI.com/index/new-model?utm_source=rss&utm_medium=feed#section1",
        "candidate_kind": "source_backed",
        "source_backed": True,
    }
    is_dup, reason, _ = dedup_checker.check_upstream_candidate_duplicate(cand, "guoke_lowcarbon")
    assert is_dup and "URL" in reason


def test_04_real_title_dedup_preserved(tmp_path, monkeypatch):
    """Test 4: Same/near-identical real article title within same account is still rejected."""
    _write_isolated_ledger(
        tmp_path,
        monkeypatch,
        [
            {
                "id": "hist_title",
                "appmsgid": "1004",
                "account": "research_subscription",
                "slot": 2,
                "title": "Cryo-EM Reveals Atomic Structure of Solid-State Lithium Interface",
                "source_url": "https://example.org/a1",
                "content_hash": "hash_t1",
                "sample_ngrams": [],
            }
        ],
    )
    cand = {
        "slot": 2,
        "type": "secondary",
        "pillar_id": "domestic_science_news",
        "domain_tag": "冷冻电镜",
        "source_title": "Cryo-EM Reveals Atomic Structure of Solid-State Lithium Interface!",
        "source_url": "https://example.org/a2-mirror",
        "candidate_kind": "source_backed",
        "source_backed": True,
    }
    is_dup, _, _ = dedup_checker.check_upstream_candidate_duplicate(cand, "research_subscription")
    assert is_dup


def test_05_different_articles_in_same_domain_pass_separately(tmp_path, monkeypatch):
    """Test 5: Two distinct articles sharing the same domain_tag can both be used."""
    _write_isolated_ledger(
        tmp_path,
        monkeypatch,
        [
            {
                "id": "hist_dom_1",
                "appmsgid": "1005",
                "account": "guoke_lowcarbon",
                "slot": 3,
                "title": "Single-Atom Fe-N4 Catalyst for CO2 Electroreduction",
                "source_url": "https://doi.org/10.1000/paper-a",
                "doi": "10.1000/paper-a",
                "micro_tags": {"domain_tag": "单原子催化"},
                "content_hash": "hash_d1",
                "sample_ngrams": [],
            }
        ],
    )
    cand_b = {
        "slot": 3,
        "type": "secondary",
        "pillar_id": "domestic_science_news",
        "domain_tag": "单原子催化",
        "source_title": "Dual-Site Ni-Cu Diatomic Catalyst Boosts Nitrate-to-Ammonia Selectivity",
        "source_url": "https://doi.org/10.1000/paper-b",
        "doi": "10.1000/paper-b",
        "candidate_kind": "source_backed",
        "source_backed": True,
    }
    is_dup, reason, _ = dedup_checker.check_upstream_candidate_duplicate(cand_b, "guoke_lowcarbon")
    assert not is_dup, f"Distinct article in same domain should pass, got: {reason}"


def test_06_same_day_slot_uniqueness_preserved(tmp_path, monkeypatch):
    """Test 6: Same real source cannot enter two slots on the same day, while two distinct sources in same domain can."""
    _write_isolated_ledger(tmp_path, monkeypatch, [])
    slot2 = {
        "slot": 2,
        "type": "secondary",
        "pillar_id": "global_tech_news",
        "domain_tag": "绿氢电解槽",
        "source_title": "Breakthrough Ir-Free Anode for PEM Water Electrolysis",
        "source_url": "https://example.org/pem-anode",
        "candidate_kind": "source_backed",
        "source_backed": True,
    }
    slot3_same = dict(slot2, slot=3)
    is_dup_same, _, details_same = dedup_checker.check_upstream_candidate_duplicate(
        slot3_same, "guoke_lowcarbon", batch_candidates=[slot2]
    )
    assert is_dup_same and details_same.get("match_type") == "CROSS_SLOT_URL"

    slot3_diff = {
        "slot": 3,
        "type": "secondary",
        "pillar_id": "domestic_science_news",
        "domain_tag": "绿氢电解槽",
        "source_title": "High-Temperature Proton Exchange Membrane Durability Study",
        "source_url": "https://example.org/ht-pem",
        "candidate_kind": "source_backed",
        "source_backed": True,
    }
    is_dup_diff, reason_diff, _ = dedup_checker.check_upstream_candidate_duplicate(
        slot3_diff, "guoke_lowcarbon", batch_candidates=[slot2]
    )
    assert not is_dup_diff, f"Distinct sources in same domain should pass same-day batch check: {reason_diff}"


def test_07_dual_account_isolation_and_legacy_compatibility(tmp_path, monkeypatch):
    """Test 7: Account A's historical topics/titles do not consume Account B's pool,
    while exact article reuse and legacy records without account are handled safely.
    """
    _write_isolated_ledger(
        tmp_path,
        monkeypatch,
        [
            {
                "id": "guoke_only",
                "appmsgid": "2001",
                "account": "guoke_lowcarbon",
                "slot": 2,
                "title": "Advances in Operando Raman Spectroscopy for Catalysis",
                "source_url": "https://example.org/guoke-raman",
                "content_hash": "hash_g1",
                "sample_ngrams": [],
            },
            {
                "id": "legacy_no_acc",
                "appmsgid": "2000",
                "slot": 2,
                "title": "Legacy Shared Record Without Account Attribution",
                "source_url": "https://example.org/legacy-shared",
                "content_hash": "hash_legacy",
                "sample_ngrams": [],
            },
        ],
    )
    # Soft title/topic from guoke does NOT block research_subscription when URL/DOI is distinct
    cand_for_research = {
        "slot": 2,
        "type": "secondary",
        "pillar_id": "academic_gossip_trends",
        "domain_tag": "原位拉曼",
        "source_title": "Advances in Operando Raman Spectroscopy for Catalysis",
        "source_url": "https://example.org/research-raman-different",
        "candidate_kind": "source_backed",
        "source_backed": True,
    }
    is_dup_res, _, _ = dedup_checker.check_upstream_candidate_duplicate(cand_for_research, "research_subscription")
    assert not is_dup_res, "guoke history must not consume research_subscription candidate pool"

    # Same account IS blocked
    is_dup_guoke, _, _ = dedup_checker.check_upstream_candidate_duplicate(cand_for_research, "guoke_lowcarbon")
    assert is_dup_guoke, "Same-account title collision must still be blocked"

    # Legacy record without account is conservatively preserved for both accounts
    cand_legacy = {
        "slot": 2,
        "type": "secondary",
        "pillar_id": "global_tech_news",
        "source_title": "Legacy Shared Record Without Account Attribution",
        "source_url": "https://example.org/other",
        "candidate_kind": "source_backed",
        "source_backed": True,
    }
    is_dup_leg, _, _ = dedup_checker.check_upstream_candidate_duplicate(cand_legacy, "research_subscription")
    assert is_dup_leg, "Legacy record missing account must be conservatively checked"


def test_08_legacy_plan_json_compatibility(tmp_path):
    """Test 8: Old plan JSON without candidate_kind/source_backed/source_url remains valid."""
    legacy_slot = {
        "slot": 2,
        "type": "secondary",
        "pillar_id": "global_tech_news",
        "collection_pillar_id": "industrial_rd",
        "pillar_name": "全球前沿科技与产业突破",
        "topic_name": "全球前沿科技与产业突破 — 绿氢电解槽",
        "domain_tag": "绿氢电解槽",
        "angle_tag": "工程降本路径",
        "headline_syntax": "数字冲击型",
        "sentiment_archetype": "前沿洞察",
        "target_word_count": 1350,
        "cover_ratio": "1:1",
    }
    validated = run_daily_draft._validate_slot_candidate(2, legacy_slot)
    assert validated["slot"] == 2
    assert validated["topic_name"] == legacy_slot["topic_name"]


def test_09_distinguish_source_backed_vs_taxonomy_direction(tmp_path, monkeypatch):
    """Test 9: Taxonomy directions cannot masquerade as source-backed articles, and vice versa."""
    _write_isolated_ledger(tmp_path, monkeypatch, [])
    tax_cand = {
        "slot": 2,
        "type": "secondary",
        "pillar_id": "policy_interpretation",
        "pillar_name": "科研基金政策与低碳/材料专项指南",
        "domain_tag": "地方氢能产业集群与绿电制氢电价补贴政策",
        "topic_name": "科研基金政策与低碳/材料专项指南 — 地方氢能产业集群与绿电制氢电价补贴政策",
    }
    assert dedup_checker.is_synthetic_taxonomy_candidate(tax_cand) is True
    _, _, details_tax = dedup_checker.check_upstream_candidate_duplicate(tax_cand, "guoke_lowcarbon")
    assert details_tax["match_type"] == "TAXONOMY_DIRECTION"
    assert details_tax["source_backed"] is False

    src_cand = dict(
        tax_cand,
        source_title="2026 Provincial Green Hydrogen Tariff Subsidy Guidelines",
        source_url="https://example.org/policy/2026-h2",
        candidate_kind="source_backed",
        source_backed=True,
    )
    assert dedup_checker.is_synthetic_taxonomy_candidate(src_cand) is False
    _, _, details_src = dedup_checker.check_upstream_candidate_duplicate(src_cand, "guoke_lowcarbon")
    assert details_src["source_backed"] is True


def test_10_source_discovery_distinguishes_empty_duplicate_and_fresh(tmp_path, monkeypatch):
    """Test 10: Distinguish NO_SOURCE_CAPABILITY, NO_SOURCE_FOUND, ALL_DISCOVERED_DUPLICATE, and SOURCE_DISCOVERED;
    never raise NO_UNIQUE_CONTENT merely because domain_tag was previously used.
    """
    _write_isolated_ledger(
        tmp_path,
        monkeypatch,
        [
            {
                "id": "hist_rss_1",
                "appmsgid": "3001",
                "account": "guoke_lowcarbon",
                "slot": 2,
                "title": "Used Tech News Item",
                "source_url": "https://example.org/used-news",
                "content_hash": "hash_used",
                "sample_ngrams": [],
            }
        ],
    )
    # 1) policy_interpretation -> NO_SOURCE_CAPABILITY
    pol_items, pol_status = run_daily_draft.discover_secondary_source_candidates(
        {"slot": 2, "pillar_id": "policy_interpretation", "domain_tag": "氢能政策"},
        "guoke_lowcarbon",
        rss_cache={"records": []},
    )
    assert pol_items == [] and pol_status == "NO_SOURCE_CAPABILITY"

    # 2) global_tech_news with empty pool -> NO_SOURCE_FOUND
    empty_items, empty_status = run_daily_draft.discover_secondary_source_candidates(
        {"slot": 2, "pillar_id": "global_tech_news", "domain_tag": "绿氢"},
        "guoke_lowcarbon",
        rss_cache={"records": []},
    )
    assert empty_items == [] and empty_status == "NO_SOURCE_FOUND"

    # 3) All discovered items collide with history -> ALL_DISCOVERED_DUPLICATE (and retains reusable taxonomy direction)
    dup_cache = {
        "records": [
            {
                "title": "Used Tech News Item",
                "url": "https://example.org/used-news",
                "source_name": "TechFeed",
                "published_at": "2026-11-23T00:00:00Z",
                "summary": "Summary",
                "record_id": "rec_used",
                "category": "technology",
            }
        ]
    }
    res_dup = run_daily_draft._enrich_secondary_slot_with_source(
        {
            "slot": 2,
            "type": "secondary",
            "pillar_id": "global_tech_news",
            "pillar_name": "全球前沿科技与产业突破",
            "domain_tag": "绿氢",
            "topic_name": "全球前沿科技与产业突破 — 绿氢",
        },
        "guoke_lowcarbon",
        rss_cache=dup_cache,
    )
    assert res_dup["source_discovery_status"] == "ALL_DISCOVERED_DUPLICATE"

    # 4) Fresh source item available -> SOURCE_DISCOVERED
    fresh_cache = {
        "records": [
            {
                "title": "Fresh Electrolyzer Breakthrough 2026",
                "url": "https://example.org/fresh-electrolyzer",
                "source_name": "MIT Tech Review",
                "published_at": "2026-11-23T01:00:00Z",
                "summary": "New catalyst reduces iridium loading by 90%.",
                "record_id": "rec_fresh",
                "category": "technology",
            }
        ]
    }
    res_fresh = run_daily_draft._enrich_secondary_slot_with_source(
        {
            "slot": 2,
            "type": "secondary",
            "pillar_id": "global_tech_news",
            "pillar_name": "全球前沿科技与产业突破",
            "domain_tag": "绿氢",
            "topic_name": "全球前沿科技与产业突破 — 绿氢",
        },
        "guoke_lowcarbon",
        rss_cache=fresh_cache,
    )
    assert res_fresh["source_discovery_status"] == "SOURCE_DISCOVERED"
    assert res_fresh["source_backed"] is True
    assert res_fresh["source_url"] == "https://example.org/fresh-electrolyzer"
