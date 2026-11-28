import json
from pathlib import Path

import pytest

from scripts import run_daily_draft


@pytest.mark.parametrize("target_slot", [1, 2, 3, 4])
def test_four_slot_independent_dedup_state_and_restart_persistence(tmp_path: Path, target_slot: int):
    run_dir = tmp_path / f"run_slot_{target_slot}"
    run_dir.mkdir(parents=True)

    state = run_daily_draft._load_dedup_state(run_dir, f"r{target_slot}", "guoke_lowcarbon")
    assert set(state["slots"].keys()) == {"1", "2", "3", "4"}
    for s in range(1, 5):
        assert state["slots"][str(s)]["retry_count"] == 0

    entry = state["slots"][str(target_slot)]
    entry["retry_count"] = 1
    entry["rejected_candidates"].append({"title": f"Dup {target_slot}", "topic_name": f"t{target_slot}", "doi": f"10.1/{target_slot}"})
    entry["status"] = "RESELECTED"
    run_daily_draft._save_dedup_state(run_dir, state)

    reloaded = run_daily_draft._load_dedup_state(run_dir, f"r{target_slot}", "guoke_lowcarbon")
    assert reloaded["slots"][str(target_slot)]["retry_count"] == 1
    assert len(reloaded["slots"][str(target_slot)]["rejected_candidates"]) == 1
    for other in range(1, 5):
        if other != target_slot:
            assert reloaded["slots"][str(other)]["retry_count"] == 0
            assert reloaded["slots"][str(other)]["rejected_candidates"] == []


def test_multi_slot_conflict_and_account_isolation(tmp_path: Path):
    run_a = tmp_path / "guoke" / "run1"
    run_b = tmp_path / "research" / "run1"
    run_a.mkdir(parents=True)
    run_b.mkdir(parents=True)

    state_a = run_daily_draft._load_dedup_state(run_a, "run1", "guoke_lowcarbon")
    state_a["slots"]["1"]["retry_count"] = 2
    state_a["slots"]["1"]["status"] = "NO_UNIQUE_CONTENT"
    state_a["slots"]["3"]["retry_count"] = 1
    state_a["slots"]["3"]["status"] = "RESELECTED"
    state_a["status"] = "NO_UNIQUE_CONTENT"
    run_daily_draft._save_dedup_state(run_a, state_a)

    reloaded_a = run_daily_draft._load_dedup_state(run_a, "run1", "guoke_lowcarbon")
    assert reloaded_a["status"] == "NO_UNIQUE_CONTENT"
    assert reloaded_a["slots"]["1"]["retry_count"] == 2
    assert reloaded_a["slots"]["3"]["retry_count"] == 1
    assert reloaded_a["slots"]["2"]["retry_count"] == 0
    assert reloaded_a["slots"]["4"]["retry_count"] == 0

    state_b = run_daily_draft._load_dedup_state(run_b, "run1", "research_subscription")
    assert state_b["status"] == "PENDING"
    assert all(state_b["slots"][str(s)]["retry_count"] == 0 for s in range(1, 5))


@pytest.mark.parametrize("target_slot", [1, 2, 3, 4])
def test_backup_and_restore_any_slot_artifacts_on_failure(tmp_path: Path, target_slot: int):
    run_dir = tmp_path / f"run_bak_{target_slot}"
    run_dir.mkdir(parents=True)
    (run_dir / f"slot{target_slot}.md").write_text(f"# Original Slot {target_slot}\nBody", encoding="utf-8")
    (run_dir / f"slot{target_slot}.manifest.json").write_text(json.dumps({"slot": target_slot, "v": 1}), encoding="utf-8")
    (run_dir / "bundle_plan.json").write_text(json.dumps([{"slot": target_slot, "topic_name": "orig"}]), encoding="utf-8")
    (run_dir / "prepared_articles.json").write_text(json.dumps([{"slot": target_slot, "title": "orig"}]), encoding="utf-8")

    run_daily_draft._backup_slot_artifacts(run_dir, target_slot, 0)
    (run_dir / f"slot{target_slot}.md").write_text("# Corrupted", encoding="utf-8")
    (run_dir / f"slot{target_slot}.manifest.json").unlink()
    (run_dir / "bundle_plan.json").write_text('[{"slot": 0, "topic_name": "broken"}]', encoding="utf-8")
    (run_dir / "prepared_articles.json").write_text('[{"slot": 0, "title": "broken"}]', encoding="utf-8")

    restored = run_daily_draft._restore_slot_artifacts(run_dir, target_slot, 0)
    assert restored is True
    assert (run_dir / f"slot{target_slot}.md").read_text(encoding="utf-8") == f"# Original Slot {target_slot}\nBody"
    assert json.loads((run_dir / f"slot{target_slot}.manifest.json").read_text(encoding="utf-8")) == {"slot": target_slot, "v": 1}
    assert json.loads((run_dir / "bundle_plan.json").read_text(encoding="utf-8")) == [{"slot": target_slot, "topic_name": "orig"}]
    assert json.loads((run_dir / "prepared_articles.json").read_text(encoding="utf-8")) == [{"slot": target_slot, "title": "orig"}]


def test_prepare_slot_literature_and_translation_for_new_doi(tmp_path: Path, monkeypatch):
    harvest_calls: list[tuple[str, str, str]] = []
    translate_calls: list[tuple[str, Path]] = []

    class DummyHarvester:
        def __init__(self, cache_dir: str = "", ledger_path: str = ""):
            self.cache_dir = cache_dir
            self.ledger_path = ledger_path

        @staticmethod
        def safe_doi_slug(doi: str) -> str:
            import re
            clean = doi.replace("https://doi.org/", "").strip()
            return re.sub(r"[^a-zA-Z0-9_-]", "_", clean).strip("_")

        def harvest_by_doi(self, doi: str):
            harvest_calls.append((doi, self.cache_dir, self.ledger_path))
            slug = self.safe_doi_slug(doi)
            pdir = Path(self.cache_dir) / slug
            ext = pdir / f"pdf_extracted_v{run_daily_draft.EXTRACTOR_VERSION}"
            ext.mkdir(parents=True, exist_ok=True)
            (pdir / "paper.pdf").write_bytes(b"%PDF-1.4\n" + b"0" * 1024)
            (ext / "full_paper_bundle.json").write_text('{"doi": "' + doi + '"}', encoding="utf-8")
            (ext / "full_text_extracted.md").write_text("Sample text.", encoding="utf-8")
            return {"doi": doi, "title": "Paper B"}

    import types
    import scripts.worker_orchestrator as wo

    def fake_routes(project_root: str, *, force_refresh: bool = False):
        snap = types.SimpleNamespace(source="live")
        return snap, {}, {"translator": [{"model_id": "m-free"}], "reviewer": [{"model_id": "m-free"}]}

    def fake_translate(*, project_root: str, paper_bundle_path: Path, **kwargs):
        translate_calls.append((project_root, paper_bundle_path))
        return {"success": True}

    monkeypatch.setattr(run_daily_draft, "LiteratureHarvester", DummyHarvester)
    monkeypatch.setattr(wo, "_load_runtime_model_routes", fake_routes)
    monkeypatch.setattr(wo, "run_full_translation_worker", fake_translate)

    # Same DOI -> 0 harvest, 0 translate
    run_daily_draft._prepare_slot_literature_if_needed(
        old_doi="10.1038/a", new_doi="10.1038/a", slot=2, project_root=str(tmp_path), paper_dir=tmp_path
    )
    assert harvest_calls == []
    assert translate_calls == []

    # New DOI -> triggers both harvest_by_doi (with project_root-scoped cache/ledger) and run_full_translation_worker
    run_daily_draft._prepare_slot_literature_if_needed(
        old_doi="10.1038/a", new_doi="10.1038/b", slot=2, project_root=str(tmp_path), paper_dir=tmp_path
    )
    assert len(harvest_calls) == 1
    assert harvest_calls[0][0] == "10.1038/b"
    assert Path(harvest_calls[0][1]) == tmp_path.resolve() / "data" / "literature_cache"
    assert Path(harvest_calls[0][2]) == tmp_path.resolve() / "data" / "editorial" / "history_ledger.json"
    assert len(translate_calls) == 1
    assert translate_calls[0][1].name == "full_paper_bundle.json"


def _make_stage6_fixtures(tmp_path: Path, monkeypatch):
    run_dir = tmp_path / "run_stage6"
    run_dir.mkdir(parents=True, exist_ok=True)
    paper_dir = tmp_path / "paper"
    paper_dir.mkdir(parents=True, exist_ok=True)
    bundle_json_path = paper_dir / "full_paper_bundle.json"
    bundle_json_path.write_text('{"doi": "10.1000/init", "title": "Paper"}', encoding="utf-8")
    plan_path = run_dir / "bundle_plan.json"
    assets_manifest_path = run_dir / "uploaded_assets_manifest.json"
    assets_manifest = {"covers": {}}
    for i in range(1, 5):
        assets_manifest["covers"][f"slot{i}"] = {"file_id": f"f{i}", "cdn_url": f"https://c/{i}", "cover_name": f"cover_{i}.png"}
    assets_manifest_path.write_text("{}", encoding="utf-8")

    bundle_plan = [
        {"slot": i, "topic_name": f"Topic_{i}_Init", "doi": "10.1000/init", "pillar_id": f"p{i}"}
        for i in range(1, 5)
    ]
    plan_path.write_text("[]", encoding="utf-8")

    class DummyRunStore:
        def signature(self, payload):
            return "dummy_sig"
        def can_reuse_stage(self, *args, **kwargs):
            return False
        def __getattr__(self, name):
            return lambda *args, **kwargs: None

    def fake_orchestrate_daily_bundle(**kwargs):
        for i in range(1, 5):
            md_p = run_dir / f"slot{i}.md"
            if not md_p.exists():
                t_name = bundle_plan[i - 1]["topic_name"]
                md_p.write_text(f"# {t_name}\n\n" + ("内容" * 800), encoding="utf-8")
            man_p = run_dir / f"slot{i}.manifest.json"
            if not man_p.exists():
                man_p.write_text('{"status": "ok"}', encoding="utf-8")
        (run_dir / "review_report.md").write_text("AUDIT_STATUS: PASS\n", encoding="utf-8")
        return {"status": "ok"}

    monkeypatch.setattr(run_daily_draft, "orchestrate_daily_bundle", fake_orchestrate_daily_bundle)
    monkeypatch.setattr(run_daily_draft, "render", lambda md, **kw: f"<p>{md}</p>")
    monkeypatch.setattr(run_daily_draft, "_prepare_slot_literature_if_needed", lambda **kw: None)
    monkeypatch.setattr(run_daily_draft, "HAS_OPENCODE", True)

    return {
        "run_dir": run_dir,
        "run_id": "20261114T000000-stage6",
        "account_name": "guoke_lowcarbon",
        "bundle_plan": bundle_plan,
        "plan_path": plan_path,
        "paper_dir": paper_dir,
        "bundle_json_path": bundle_json_path,
        "assets_manifest": assets_manifest,
        "assets_manifest_path": assets_manifest_path,
        "fig_cdn_map": {},
        "doi": "10.1000/init",
        "update_appmsgid": None,
        "run_store": DummyRunStore(),
        "use_workers": True,
    }


def test_run_stage6_dedup_cycle_normal_no_dup(tmp_path: Path, monkeypatch):
    kw = _make_stage6_fixtures(tmp_path, monkeypatch)
    monkeypatch.setattr(run_daily_draft, "check_duplicate", lambda art, acct, **kwargs: (False, ""))
    articles, _ = run_daily_draft._run_stage6_dedup_cycle(**kw)
    assert len(articles) == 4


@pytest.mark.parametrize("dup_slot", [1, 4])
def test_run_stage6_dedup_cycle_single_slot_dup(tmp_path: Path, monkeypatch, dup_slot: int):
    kw = _make_stage6_fixtures(tmp_path, monkeypatch)

    def fake_check_dup(art, acct, **kwargs):
        if f"Topic_{dup_slot}_Init" in art.get("title", ""):
            return True, "title_similarity >= 60%"
        return False, ""

    def fake_select(k_sub=3, account_key=None):
        return [
            {"slot": i, "topic_name": f"Topic_{i}_New", "doi": "10.1000/init", "pillar_id": f"p{i}"}
            for i in range(1, 5)
        ]

    monkeypatch.setattr(run_daily_draft, "check_duplicate", fake_check_dup)
    monkeypatch.setattr(run_daily_draft, "select_daily_bundle", fake_select)

    articles, _ = run_daily_draft._run_stage6_dedup_cycle(**kw)
    assert len(articles) == 4
    assert "_New" in articles[dup_slot - 1]["title"]


def test_run_stage6_dedup_cycle_multi_slot_sequential_conflict(tmp_path: Path, monkeypatch):
    kw = _make_stage6_fixtures(tmp_path, monkeypatch)

    def fake_check_dup(art, acct, **kwargs):
        title = art.get("title", "")
        if "Topic_1_Init" in title or "Topic_3_Init" in title:
            return True, "body_similarity >= 40%"
        return False, ""

    def fake_select(k_sub=3, account_key=None):
        return [
            {"slot": i, "topic_name": f"Topic_{i}_Fresh", "doi": "10.1000/init", "pillar_id": f"p{i}"}
            for i in range(1, 5)
        ]

    monkeypatch.setattr(run_daily_draft, "check_duplicate", fake_check_dup)
    monkeypatch.setattr(run_daily_draft, "select_daily_bundle", fake_select)

    articles, _ = run_daily_draft._run_stage6_dedup_cycle(**kw)
    assert len(articles) == 4
    assert "_Fresh" in articles[0]["title"]
    assert "_Fresh" in articles[2]["title"]


def test_cli_main_execution_order_defines_stage6_cycle(monkeypatch):
    import runpy
    import sys

    called = {}
    script_path = str(Path(__file__).resolve().parent.parent / "scripts" / "run_daily_draft.py")
    monkeypatch.setattr(sys, "argv", [script_path, "--account", "guoke_lowcarbon", "--resume-run", "dummy-run-id"])

    # Intercept run_daily_pipeline via builtins/module or runpy init_globals?
    # runpy.run_path executes the file top-to-bottom in a fresh dict; we verify _run_stage6_dedup_cycle
    # is defined in that __main__ namespace before run_daily_pipeline is called.
    # To avoid side effects from real run_daily_pipeline, pass --help or mock sys.exit?
    # Better: run with --help? No, --help exits before run_daily_pipeline.
    # Instead, check that _run_stage6_dedup_cycle is defined in AST/source before if __name__ == "__main__"
    # AND execute run_path with init_globals? Note: def _run_daily_pipeline_impl is in the file, so
    # we can't easily override run_daily_pipeline in init_globals because def run_daily_pipeline overwrites it.
    # However, if we pass --resume-run to a non-existent run, run_daily_pipeline will raise FileNotFoundError/ValueError
    # AFTER _run_stage6_dedup_cycle is already defined in __main__!
    with pytest.raises(Exception) as exc_info:
        runpy.run_path(script_path, run_name="__main__")
    # Must NOT fail with NameError for _run_stage6_dedup_cycle
    assert not isinstance(exc_info.value, NameError), f"Unexpected NameError in __main__: {exc_info.value}"
