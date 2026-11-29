"""Targeted unit tests for secondary topic-source matching, metadata persistence,
and per-account pipeline feature flag loading.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts import dedup_checker, run_daily_draft, worker_orchestrator


def _isolate_ledger(tmp_path: Path, monkeypatch) -> None:
    ledger = tmp_path / "history_ledger.json"
    ledger.write_text(json.dumps({"version": "1.0.0", "records": []}), encoding="utf-8")
    monkeypatch.setattr(dedup_checker, "LEDGER_PATH", ledger)


def test_matched_topic_and_source_enters_writing_with_metadata(tmp_path, monkeypatch):
    _isolate_ledger(tmp_path, monkeypatch)
    rss_cache = {
        "records": [
            {
                "title": "Operando TEM characterization of interfacial nucleation in solid-state batteries",
                "url": "https://example.org/tem-battery-2026",
                "doi": "10.1000/test.2026.001",
                "source_name": "Journal Feed",
                "source_type": "rss",
                "published_at": "2026-11-23T00:00:00Z",
                "summary": "In-situ TEM reveals solid electrolyte interface growth.",
                "record_id": "rec_match_1",
                "category": "research",
            }
        ]
    }
    slot_in = {
        "slot": 3,
        "type": "secondary",
        "pillar_id": "domestic_science_news",
        "pillar_name": "国内大科学装置与科研方法论",
        "domain_tag": "固态电池界面原位电镜表征",
        "topic_name": "国内大科学装置与科研方法论 — 固态电池界面原位电镜表征",
    }
    out = run_daily_draft._enrich_secondary_slot_with_source(
        slot_in, "research_subscription", rss_cache=rss_cache
    )
    assert out["source_discovery_status"] == "SOURCE_DISCOVERED"
    assert out["source_backed"] is True
    assert out["source_match_score"] > 0
    assert out["source_match_status"] == "MATCHED"
    meta = out["source_metadata"]
    assert meta["source_url"] == "https://example.org/tem-battery-2026"
    assert meta["doi"] == "10.1000/test.2026.001"
    assert meta["source_type"] == "rss"
    assert len(meta["match_terms"]) > 0

    block = worker_orchestrator._build_secondary_source_prompt_block(out)
    assert "VERIFIED SECONDARY SOURCE GROUNDING" in block
    assert "https://example.org/tem-battery-2026" in block


def test_mismatched_topic_and_source_not_concatenated(tmp_path, monkeypatch):
    _isolate_ledger(tmp_path, monkeypatch)
    monkeypatch.setattr(run_daily_draft, "_fetch_openalex_secondary_items", lambda *a, **kw: [])
    rss_cache = {
        "records": [
            {
                "title": "Reinforcement learning for natural language database querying system",
                "url": "https://example.org/nlp-db-agent",
                "source_name": "AI Preprints",
                "source_type": "rss",
                "published_at": "2026-11-23T00:00:00Z",
                "summary": "Multi-turn SQL generation benchmark with preference tuning.",
                "record_id": "rec_mismatch_1",
                "category": "research",
            }
        ]
    }
    slot_in = {
        "slot": 4,
        "type": "secondary",
        "pillar_id": "academic_gossip_trends",
        "pillar_name": "学术生态观察与青年科研成长",
        "domain_tag": "实验室安全与高精密表征维护",
        "topic_name": "学术生态观察与青年科研成长 — 实验室安全与高精密表征维护",
    }
    out = run_daily_draft._enrich_secondary_slot_with_source(
        slot_in, "research_subscription", rss_cache=rss_cache
    )
    assert out["source_discovery_status"] == "NO_RELEVANT_SOURCE_FOUND"
    assert out["source_match_status"] == "NO_SEMANTIC_MATCH"
    assert out["source_backed"] is False
    assert out["candidate_kind"] == "taxonomy_direction"
    assert out["topic_name"] == slot_in["topic_name"]
    assert out.get("source_title", "") == ""
    assert out["source_metadata"]["source_url"] == ""


def test_missing_url_and_doi_do_not_crash_or_fabricate(tmp_path, monkeypatch):
    _isolate_ledger(tmp_path, monkeypatch)
    rss_cache = {
        "records": [
            {
                "title": "High-resolution crystal nucleation imaging without external DOI",
                "url": "",
                "doi": "",
                "source_name": "Lab Digest",
                "published_at": "2026-11-23T00:00:00Z",
                "summary": "Crystal nucleation microscopy observations.",
                "record_id": "rec_nodoi",
                "category": "research",
            }
        ]
    }
    slot_in = {
        "slot": 3,
        "type": "secondary",
        "pillar_id": "domestic_science_news",
        "pillar_name": "国内大科学装置与科研方法论",
        "domain_tag": "晶体成核显微表征",
        "topic_name": "国内大科学装置与科研方法论 — 晶体成核显微表征",
    }
    out = run_daily_draft._enrich_secondary_slot_with_source(
        slot_in, "research_subscription", rss_cache=rss_cache
    )
    assert out["source_backed"] is True
    assert out["source_metadata"]["source_url"] == ""
    assert out["source_metadata"]["doi"] == ""


def test_slot_manifest_persists_source_metadata(tmp_path):
    slot_item = {
        "slot": 2,
        "type": "secondary",
        "pillar_id": "domestic_science_news",
        "topic_name": "Test Topic",
        "source_backed": True,
        "source_type": "rss",
        "source_name": "Feed",
        "source_title": "Solid-state electrolyte interface study",
        "source_url": "https://example.org/sse",
        "doi": "",
        "source_discovery_status": "SOURCE_DISCOVERED",
        "source_match_score": 2,
        "source_match_terms": ["electrolyte", "solid-state"],
        "source_match_status": "MATCHED",
    }
    slot_item["source_metadata"] = run_daily_draft._build_slot_source_metadata(slot_item)

    target_dir = tmp_path / "run"
    target_dir.mkdir()
    routes = {"writer": [{"model_id": "free-model", "pricing_class": "free"}]}
    snap = SimpleNamespace(source="cache")

    def _fake_writer(project_root, item, slot_file, **kwargs):
        slot_file.write_text("# 测试标题\n\n" + ("科研实验机制分析与表征方法验证。" * 80), encoding="utf-8")
        return {"success": True, "model": "free-model", "job_id": "job-1", "terminal_state": "completed"}

    with patch.object(worker_orchestrator, "run_free_writer_worker", side_effect=_fake_writer):
        worker_orchestrator._run_single_writer_slot(
            2,
            slot_item,
            project_root=str(tmp_path),
            target_dir=target_dir,
            routes=routes,
            snapshot=snap,
            allow_over_limit=False,
            writer_timeout=60,
        )

    manifest = json.loads((target_dir / "slot2.manifest.json").read_text(encoding="utf-8"))
    assert manifest["source_metadata"]["source_url"] == "https://example.org/sse"
    assert manifest["source_metadata"]["match_status"] == "MATCHED"
    assert manifest["source_metadata"]["doi"] == ""


def test_weak_generic_only_match_is_rejected(tmp_path, monkeypatch):
    _isolate_ledger(tmp_path, monkeypatch)
    monkeypatch.setattr(run_daily_draft, "_fetch_openalex_secondary_items", lambda *a, **kw: [])
    rss_cache = {
        "records": [
            {
                "title": "User interface design for mobile software growth analytics",
                "url": "https://example.org/ui-growth",
                "source_name": "Tech News",
                "source_type": "rss",
                "published_at": "2026-11-23T00:00:00Z",
                "summary": "A generic system model for interface growth.",
                "record_id": "rec_weak_1",
                "category": "research",
            }
        ]
    }
    slot_in = {
        "slot": 3,
        "type": "secondary",
        "pillar_id": "domestic_science_news",
        "pillar_name": "国内大科学装置与科研方法论",
        "domain_tag": "固态电池界面成核生长机理",
        "topic_name": "国内大科学装置与科研方法论 — 固态电池界面成核生长机理",
    }
    out = run_daily_draft._enrich_secondary_slot_with_source(
        slot_in, "research_subscription", rss_cache=rss_cache
    )
    assert out["source_discovery_status"] == "NO_RELEVANT_SOURCE_FOUND"
    assert out["source_match_status"] == "NO_SEMANTIC_MATCH"
    assert out["source_backed"] is False
    assert out["topic_name"] == slot_in["topic_name"]


def test_pipeline_features_isolation_and_fallback(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    guoke = run_daily_draft.load_account_pipeline_features("guoke_lowcarbon")
    research = run_daily_draft.load_account_pipeline_features("research_subscription")
    unknown = run_daily_draft.load_account_pipeline_features("unknown_account")
    assert guoke == {"context_translation_enabled": True, "dual_channel_enabled": True}
    assert research == {"context_translation_enabled": True, "dual_channel_enabled": True}
    assert unknown == {"context_translation_enabled": False, "dual_channel_enabled": False}

    missing = run_daily_draft.load_account_pipeline_features("guoke_lowcarbon", config_path=tmp_path / "missing.json")
    assert missing == {"context_translation_enabled": False, "dual_channel_enabled": False}


def test_dual_channel_overlap_with_throttle_lock(tmp_path: Path, monkeypatch):
    """Verify _WORKER_DISPATCH_LOCK only guards dispatch reservation, allowing Channel B to run while Channel A waits."""
    import threading
    monkeypatch.setattr(worker_orchestrator, "HAS_OPENCODE", True)
    monkeypatch.setenv("WECHAT_WORKER_DISPATCH_INTERVAL", "0.05")
    monkeypatch.setenv("WECHAT_WORKER_MAX_RPM", "100")
    monkeypatch.setattr(worker_orchestrator, "_LAST_WORKER_DISPATCH_MONO", 0.0)
    worker_orchestrator._DISPATCH_HISTORY.clear()
    snap = SimpleNamespace(source="live", fetched_at="2026-11-24T14:40:00", snapshot_sha256="snap", warning=None)
    routes = {
        role: [{"model_id": "free-model", "name": "free", "model_status": "listed", "pricing_class": "free", "estimated_cost_usd": 0.0}]
        for role in ("translator", "writer", "reviewer", "recovery", "classification")
    }
    monkeypatch.setattr(worker_orchestrator, "_load_runtime_model_routes", lambda root: (snap, {"allow_over_limit": False}, routes))

    bundle_dir = tmp_path / "paper" / "pdf_extracted_v5"
    bundle_dir.mkdir(parents=True)
    bundle_path = bundle_dir / "full_paper_bundle.json"
    bundle_path.write_text(json.dumps({"doi": "10.1000/test", "figures": []}), encoding="utf-8")

    bundle_plan = [
        {"slot": 1, "type": "header", "topic_name": "Paper 1"},
        {"slot": 2, "type": "secondary", "topic_name": "Topic 2"},
        {"slot": 3, "type": "secondary", "topic_name": "Topic 3"},
        {"slot": 4, "type": "secondary", "topic_name": "Topic 4"},
    ]

    chan_a_waiting = threading.Event()
    chan_b_started_while_a_waits = threading.Event()
    chan_b_order: list[int] = []

    def fake_tr(**kwargs):
        worker_orchestrator._throttle_worker_dispatch(payload_chars=100, force=False)
        chan_a_waiting.set()
        assert chan_b_started_while_a_waits.wait(timeout=3.0), "Channel B did not start while Channel A was waiting"
        tr_dir = bundle_dir.parent / "translation"
        tr_dir.mkdir(parents=True, exist_ok=True)
        ft = tr_dir / "full_translation.md"
        fc = tr_dir / "figure_captions_zh.md"
        ft.write_text("译文正文", encoding="utf-8")
        fc.write_text("图注译文", encoding="utf-8")
        return {"success": True, "full_translation_path": str(ft), "figure_captions_path": str(fc), "body_chunks": 1, "caption_chunks": 1}

    def fake_writer(project_root, slot_info, output_file, **kwargs):
        slot = int(slot_info["slot"])
        worker_orchestrator._throttle_worker_dispatch(payload_chars=100, force=False)
        if slot != 1:
            assert chan_a_waiting.wait(timeout=3.0)
            chan_b_started_while_a_waits.set()
            chan_b_order.append(slot)
        Path(output_file).write_text("# 测试标题\n\n" + ("科研机制与实验分析。" * 200), encoding="utf-8")
        return {"success": True, "job_id": f"job_{slot}", "model": "free-model", "terminal_state": "completed", "output_file": str(output_file)}

    monkeypatch.setattr(worker_orchestrator, "run_full_translation_worker", fake_tr)
    monkeypatch.setattr(worker_orchestrator, "run_free_writer_worker", fake_writer)

    res = worker_orchestrator.orchestrate_writers_and_translation(
        str(tmp_path),
        bundle_plan,
        tmp_path / "run",
        paper_bundle_path=bundle_path,
        context_translation_enabled=True,
        dual_channel_enabled=True,
    )
    assert chan_b_order == [2, 3, 4]
    assert [Path(s["output_file"]).name for s in res["slots"]] == ["slot1.md", "slot2.md", "slot3.md", "slot4.md"]
