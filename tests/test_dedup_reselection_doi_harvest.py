import hashlib
import json
import os
import types
from pathlib import Path

import pytest

from scripts import literature_harvester as lh
from scripts import run_daily_draft


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class _FakeResponse:
    def __init__(self, status_code: int = 200, json_data=None, content: bytes = b""):
        self.status_code = status_code
        self._json = json_data
        self.content = content

    def json(self):
        return self._json


def _make_harvester(tmp_path: Path, monkeypatch) -> lh.LiteratureHarvester:
    cache_dir = tmp_path / "data" / "literature_cache"
    ledger_path = tmp_path / "data" / "editorial" / "history_ledger.json"
    monkeypatch.setattr(lh, "WebVpnDownloader", lambda: types.SimpleNamespace(download_via_webvpn=lambda doi: None))
    return lh.LiteratureHarvester(cache_dir=str(cache_dir), ledger_path=str(ledger_path))


# 1 & 2 & 3 & 4: Exact DOI harvest, project-scoped cache/ledger, no fallback to random discovery
def test_harvest_by_doi_exact_lookup_and_no_random_discovery(tmp_path: Path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    harvester = _make_harvester(tmp_path, monkeypatch)
    target_doi = "10.1038/s41467-026-99999-z"
    requested_urls: list[str] = []

    def fail_discover(*args, **kwargs):
        raise AssertionError("discover_and_download_fresh_paper must NEVER be called by harvest_by_doi")

    monkeypatch.setattr(harvester, "discover_and_download_fresh_paper", fail_discover)

    def fake_get(url, **kwargs):
        requested_urls.append(url)
        if url == f"https://api.openalex.org/works/https://doi.org/{target_doi}":
            return _FakeResponse(
                200,
                json_data={
                    "doi": f"https://doi.org/{target_doi}",
                    "title": "Exact Target Paper Title",
                    "publication_date": "2026-11-01",
                    "publication_year": 2026,
                    "cited_by_count": 5,
                    "open_access": {"oa_url": "https://www.nature.com/articles/s41467-026-99999-z.pdf"},
                    "primary_location": {"source": {"display_name": "Nature Communications"}},
                    "authorships": [{"author": {"display_name": "Alice"}, "institutions": [{"display_name": "UCAS"}]}],
                },
            )
        if url == "https://www.nature.com/articles/s41467-026-99999-z.pdf":
            return _FakeResponse(200, content=b"%PDF-1.4\n" + b"X" * 230_000)
        return _FakeResponse(404)

    monkeypatch.setattr(lh.requests, "get", fake_get)
    monkeypatch.setattr(harvester, "_preflight_verify_figures", lambda pdf_path, min_figures=3: True)

    meta = harvester.harvest_by_doi(target_doi)
    slug = lh.LiteratureHarvester.safe_doi_slug(target_doi)
    expected_dir = tmp_path / "data" / "literature_cache" / slug

    assert meta["doi"] == target_doi
    assert meta["doi_slug"] == slug
    assert meta["title"] == "Exact Target Paper Title"
    assert (expected_dir / "paper.pdf").is_file()
    assert (expected_dir / "metadata.json").is_file()
    assert (expected_dir / "meta.json").is_file()
    assert Path(harvester.cache_dir) == tmp_path / "data" / "literature_cache"
    assert Path(harvester.ledger_path) == tmp_path / "data" / "editorial" / "history_ledger.json"
    assert all("?search=" not in u and "search=" not in u for u in requested_urls)


# 5: Idempotent reuse of valid existing cache (never overwrites PDF or translation)
def test_harvest_by_doi_reuses_valid_cache_idempotently(tmp_path: Path, monkeypatch):
    harvester = _make_harvester(tmp_path, monkeypatch)
    target_doi = "10.1038/s41467-026-11111-a"
    slug = lh.LiteratureHarvester.safe_doi_slug(target_doi)
    pdir = tmp_path / "data" / "literature_cache" / slug
    pdir.mkdir(parents=True, exist_ok=True)
    pdf_path = pdir / "paper.pdf"
    pdf_path.write_bytes(b"%PDF-1.4\nCACHED_CONTENT")
    (pdir / "metadata.json").write_text(json.dumps({"doi": target_doi, "title": "Cached Paper"}), encoding="utf-8")
    trans_file = pdir / "translation" / "full_translation.md"
    trans_file.parent.mkdir(parents=True, exist_ok=True)
    trans_file.write_text("# Cached Translation\n", encoding="utf-8")

    pre_pdf_sha = _sha256_file(pdf_path)
    pre_trans_sha = _sha256_file(trans_file)

    monkeypatch.setattr(lh.requests, "get", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("Network must not be called")))
    monkeypatch.setattr(harvester, "_preflight_verify_figures", lambda p, min_figures=3: True)

    meta = harvester.harvest_by_doi(target_doi)
    assert meta["title"] == "Cached Paper"
    assert _sha256_file(pdf_path) == pre_pdf_sha
    assert _sha256_file(trans_file) == pre_trans_sha


# 8: Explicit failure when DOI metadata lookup fails
def test_harvest_by_doi_fails_when_metadata_unavailable(tmp_path: Path, monkeypatch):
    harvester = _make_harvester(tmp_path, monkeypatch)
    monkeypatch.setattr(lh.requests, "get", lambda *a, **kw: _FakeResponse(404))
    with pytest.raises(RuntimeError, match="Failed to fetch verified metadata"):
        harvester.harvest_by_doi("10.1038/nonexistent-doi")


# 9: Explicit failure when returned metadata DOI mismatches requested DOI
def test_harvest_by_doi_fails_on_doi_metadata_mismatch(tmp_path: Path, monkeypatch):
    harvester = _make_harvester(tmp_path, monkeypatch)
    monkeypatch.setattr(
        lh.requests,
        "get",
        lambda *a, **kw: _FakeResponse(200, json_data={"doi": "https://doi.org/10.1038/WRONG-DOI", "title": "Wrong"}),
    )
    with pytest.raises(RuntimeError, match="DOI metadata mismatch"):
        harvester.harvest_by_doi("10.1038/RIGHT-DOI")


# 10: Invalid PDF (bad header / fails figure preflight) must fail explicitly and not enter translation
def test_harvest_by_doi_rejects_invalid_pdf_and_blocks_translation(tmp_path: Path, monkeypatch):
    harvester = _make_harvester(tmp_path, monkeypatch)
    target_doi = "10.1038/s41467-026-22222-b"

    def fake_get(url, **kwargs):
        if "openalex.org" in url:
            return _FakeResponse(
                200,
                json_data={
                    "doi": f"https://doi.org/{target_doi}",
                    "title": "Bad PDF Paper",
                    "open_access": {"oa_url": "https://www.nature.com/articles/s41467-026-22222-b.pdf"},
                },
            )
        return _FakeResponse(200, content=b"<html>Not a PDF</html>")

    monkeypatch.setattr(lh.requests, "get", fake_get)
    with pytest.raises(RuntimeError, match="Failed to download a valid PDF"):
        harvester.harvest_by_doi(target_doi)

    slug = lh.LiteratureHarvester.safe_doi_slug(target_doi)
    assert not (tmp_path / "data" / "literature_cache" / slug / "paper.pdf").exists()


# 6 & 7 & Part B (1-5): _prepare_slot_literature_if_needed NEVER bypasses run_full_translation_worker
@pytest.mark.parametrize(
    "manifest_payload",
    [
        {"review_status": "pending", "status": "in_progress", "complete": False},
        {"status": "complete", "complete": True},  # missing review_status
        {"review_status": "PASS", "status": "complete", "complete": True},
        {"review_status": "FAIL", "status": "complete", "complete": True},
        {"review_status": "PASS", "status": "complete", "complete": True, "full_translation_sha256": "0" * 64, "figure_captions_sha256": "0" * 64},
    ],
)
def test_prepare_slot_literature_never_bypasses_translation_worker(tmp_path: Path, monkeypatch, manifest_payload: dict):
    target_doi = "10.1038/s41467-026-33333-c"
    slug = lh.LiteratureHarvester.safe_doi_slug(target_doi)
    pdir = tmp_path / "data" / "literature_cache" / slug
    trans_dir = pdir / "translation"
    trans_dir.mkdir(parents=True, exist_ok=True)
    (trans_dir / "full_translation.md").write_text("# 已有译文\n内容", encoding="utf-8")
    (trans_dir / "translation_manifest.json").write_text(json.dumps(manifest_payload), encoding="utf-8")

    ext_dir = pdir / f"pdf_extracted_v{run_daily_draft.EXTRACTOR_VERSION}"
    ext_dir.mkdir(parents=True, exist_ok=True)
    (ext_dir / "full_paper_bundle.json").write_text(json.dumps({"doi": target_doi}), encoding="utf-8")
    (ext_dir / "full_text_extracted.md").write_text("Extracted text", encoding="utf-8")

    monkeypatch.setattr(lh, "WebVpnDownloader", lambda: types.SimpleNamespace(download_via_webvpn=lambda d: None))
    monkeypatch.setattr(lh.LiteratureHarvester, "harvest_by_doi", lambda self, d, **kw: {"doi": d, "title": "Paper C"})

    import scripts.worker_orchestrator as wo
    worker_calls: list[Path] = []
    monkeypatch.setattr(
        wo,
        "_load_runtime_model_routes",
        lambda pr, **kw: (types.SimpleNamespace(source="live"), {}, {"translator": [{"model_id": "m-free"}], "reviewer": [{"model_id": "m-free"}]}),
    )
    monkeypatch.setattr(
        wo,
        "run_full_translation_worker",
        lambda **kw: worker_calls.append(kw["paper_bundle_path"]) or {"success": True},
    )

    run_daily_draft._prepare_slot_literature_if_needed(
        old_doi="10.1038/old", new_doi=target_doi, slot=3, project_root=str(tmp_path), paper_dir=tmp_path
    )
    assert len(worker_calls) == 1
    assert worker_calls[0] == ext_dir / "full_paper_bundle.json"


def test_prepare_slot_literature_extracts_pdf_when_missing_before_worker(tmp_path: Path, monkeypatch):
    target_doi = "10.1038/s41467-026-44444-d"
    slug = lh.LiteratureHarvester.safe_doi_slug(target_doi)
    pdir = tmp_path / "data" / "literature_cache" / slug
    pdir.mkdir(parents=True, exist_ok=True)
    (pdir / "paper.pdf").write_bytes(b"%PDF-1.4\n" + b"0" * 1024)

    monkeypatch.setattr(lh, "WebVpnDownloader", lambda: types.SimpleNamespace(download_via_webvpn=lambda d: None))
    monkeypatch.setattr(lh.LiteratureHarvester, "harvest_by_doi", lambda self, d, **kw: {"doi": d, "title": "Paper D"})

    extracted_calls: list[Path] = []
    translated_calls: list[Path] = []

    class FakeExtractor:
        def __init__(self, dpi=250):
            self.dpi = dpi

        def extract(self, *, pdf_path: Path, output_dir: Path, meta: dict):
            extracted_calls.append(output_dir)
            output_dir.mkdir(parents=True, exist_ok=True)
            (output_dir / "full_paper_bundle.json").write_text(json.dumps({"doi": meta["doi"]}), encoding="utf-8")
            (output_dir / "full_text_extracted.md").write_text("Extracted text", encoding="utf-8")
            return {"doi": meta["doi"]}

    import scripts.worker_orchestrator as wo
    monkeypatch.setattr(run_daily_draft, "LiteraturePdfExtractor", FakeExtractor)
    monkeypatch.setattr(
        wo,
        "_load_runtime_model_routes",
        lambda pr, **kw: (types.SimpleNamespace(source="live"), {}, {"translator": [{"model_id": "m-free"}], "reviewer": [{"model_id": "m-free"}]}),
    )
    monkeypatch.setattr(
        wo,
        "run_full_translation_worker",
        lambda **kw: translated_calls.append(kw["paper_bundle_path"]) or {"success": True},
    )

    run_daily_draft._prepare_slot_literature_if_needed(
        old_doi="10.1038/old", new_doi=target_doi, slot=3, project_root=str(tmp_path), paper_dir=tmp_path
    )
    assert len(extracted_calls) == 1
    assert len(translated_calls) == 1
    assert translated_calls[0] == pdir / f"pdf_extracted_v{run_daily_draft.EXTRACTOR_VERSION}" / "full_paper_bundle.json"


# 11 & 12: On harvest/metadata/PDF/translation failure, Slot 3 is restored and Slot 1/2/4 are untouched
@pytest.mark.parametrize("failure_mode", ["download_fail", "doi_mismatch", "invalid_pdf", "translation_fail"])
def test_dedup_reselection_failure_restores_slot3_and_preserves_other_slots(tmp_path: Path, monkeypatch, failure_mode: str):
    monkeypatch.chdir(tmp_path)
    run_dir = tmp_path / "data" / "daily_runs" / "2026-11-28" / "research_subscription" / "run_rec_1"
    run_dir.mkdir(parents=True, exist_ok=True)
    paper_dir = tmp_path / "data" / "literature_cache" / "10_1038_old"
    paper_dir.mkdir(parents=True, exist_ok=True)
    bundle_json_path = paper_dir / "full_paper_bundle.json"
    bundle_json_path.write_text('{"doi": "10.1038/old"}', encoding="utf-8")

    assets_manifest = {
        "covers": {f"slot{i}": {"file_id": f"f{i}", "cdn_url": f"https://c/{i}", "cover_name": f"cover_{i}.png"} for i in range(1, 5)}
    }
    assets_manifest_path = run_dir / "uploaded_assets_manifest.json"
    assets_manifest_path.write_text(json.dumps(assets_manifest), encoding="utf-8")
    bundle_plan = [{"slot": i, "topic_name": f"Topic_{i}_Init", "doi": "10.1038/old", "pillar_id": f"p{i}"} for i in range(1, 5)]
    plan_path = run_dir / "bundle_plan.json"
    plan_path.write_text(json.dumps(bundle_plan), encoding="utf-8")

    slot_hashes_before = {}
    for i in range(1, 5):
        md_p = run_dir / f"slot{i}.md"
        man_p = run_dir / f"slot{i}.manifest.json"
        md_p.write_text(f"# Topic_{i}_Init\n\n" + ("科研内容" * 400), encoding="utf-8")
        man_p.write_text(json.dumps({"slot": i, "doi": "10.1038/old"}), encoding="utf-8")
        slot_hashes_before[f"slot{i}.md"] = _sha256_file(md_p)
        slot_hashes_before[f"slot{i}.manifest.json"] = _sha256_file(man_p)

    (run_dir / "review_report.md").write_text("AUDIT_STATUS: PASS\n", encoding="utf-8")

    class DummyRunStore:
        def signature(self, payload):
            return "sig"
        def can_reuse_stage(self, *a, **kw):
            return False
        def __getattr__(self, name):
            return lambda *a, **kw: None

    monkeypatch.setattr(run_daily_draft, "HAS_OPENCODE", True)
    monkeypatch.setattr(run_daily_draft, "orchestrate_daily_bundle", lambda **kw: {"status": "ok"})
    monkeypatch.setattr(run_daily_draft, "render", lambda md, **kw: f"<p>{md}</p>")
    monkeypatch.setattr(
        run_daily_draft,
        "check_duplicate",
        lambda art, acct, **kw: (True, "dup") if "Topic_3_Init" in art.get("title", "") else (False, ""),
    )
    monkeypatch.setattr(
        run_daily_draft,
        "_select_candidate_for_slot",
        lambda s, acct, used, **kw: {"slot": s, "topic_name": "Topic_3_New", "doi": "10.1038/new_cand", "pillar_id": "p3"},
    )
    monkeypatch.setattr(lh, "WebVpnDownloader", lambda: types.SimpleNamespace(download_via_webvpn=lambda d: None))

    if failure_mode == "download_fail":
        monkeypatch.setattr(lh.requests, "get", lambda *a, **kw: _FakeResponse(404))
    elif failure_mode == "doi_mismatch":
        monkeypatch.setattr(
            lh.requests,
            "get",
            lambda *a, **kw: _FakeResponse(200, json_data={"doi": "https://doi.org/10.1038/OTHER", "title": "Other"}),
        )
    elif failure_mode == "invalid_pdf":
        def fake_get_bad_pdf(url, **kw):
            if "openalex.org" in url:
                return _FakeResponse(200, json_data={"doi": "https://doi.org/10.1038/new_cand", "title": "New", "open_access": {"oa_url": "https://x/bad.pdf"}})
            return _FakeResponse(200, content=b"NOT_A_PDF")
        monkeypatch.setattr(lh.requests, "get", fake_get_bad_pdf)
    elif failure_mode == "translation_fail":
        monkeypatch.setattr(lh.LiteratureHarvester, "harvest_by_doi", lambda self, d, **kw: {"doi": d, "title": "New"})
        new_slug = lh.LiteratureHarvester.safe_doi_slug("10.1038/new_cand")
        ext_dir = tmp_path / "data" / "literature_cache" / new_slug / f"pdf_extracted_v{run_daily_draft.EXTRACTOR_VERSION}"
        ext_dir.mkdir(parents=True, exist_ok=True)
        (ext_dir / "full_paper_bundle.json").write_text('{"doi": "10.1038/new_cand"}', encoding="utf-8")
        (ext_dir / "full_text_extracted.md").write_text("Text", encoding="utf-8")
        import scripts.worker_orchestrator as wo
        monkeypatch.setattr(
            wo,
            "_load_runtime_model_routes",
            lambda pr, **kw: (types.SimpleNamespace(source="live"), {}, {"translator": [{"model_id": "m"}], "reviewer": [{"model_id": "m"}]}),
        )
        monkeypatch.setattr(wo, "run_full_translation_worker", lambda **kw: {"success": False, "error": "Translator failed"})

    with pytest.raises(RuntimeError):
        run_daily_draft._run_stage6_dedup_cycle(
            run_dir=run_dir,
            run_id="run_rec_1",
            account_name="research_subscription",
            bundle_plan=bundle_plan,
            plan_path=plan_path,
            paper_dir=paper_dir,
            bundle_json_path=bundle_json_path,
            assets_manifest=assets_manifest,
            assets_manifest_path=assets_manifest_path,
            fig_cdn_map={},
            doi="10.1038/old",
            update_appmsgid=None,
            run_store=DummyRunStore(),
            use_workers=True,
        )

    for fname, expected_sha in slot_hashes_before.items():
        assert _sha256_file(run_dir / fname) == expected_sha, f"{fname} was altered or not restored!"


# 13 & 14: On success, Slot 3 is replaced with new DOI, state file matches new DOI, Slot 1/2/4 untouched
def test_dedup_reselection_success_updates_slot3_and_state_file(tmp_path: Path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    run_dir = tmp_path / "data" / "daily_runs" / "2026-11-28" / "research_subscription" / "run_ok_1"
    run_dir.mkdir(parents=True, exist_ok=True)
    paper_dir = tmp_path / "data" / "literature_cache" / "10_1038_old"
    paper_dir.mkdir(parents=True, exist_ok=True)
    bundle_json_path = paper_dir / "full_paper_bundle.json"
    bundle_json_path.write_text('{"doi": "10.1038/old"}', encoding="utf-8")

    assets_manifest = {
        "covers": {f"slot{i}": {"file_id": f"f{i}", "cdn_url": f"https://c/{i}", "cover_name": f"cover_{i}.png"} for i in range(1, 5)}
    }
    assets_manifest_path = run_dir / "uploaded_assets_manifest.json"
    assets_manifest_path.write_text(json.dumps(assets_manifest), encoding="utf-8")
    bundle_plan = [{"slot": i, "topic_name": f"Topic_{i}_Init", "doi": "10.1038/old", "pillar_id": f"p{i}"} for i in range(1, 5)]
    plan_path = run_dir / "bundle_plan.json"
    plan_path.write_text(json.dumps(bundle_plan), encoding="utf-8")

    for i in range(1, 5):
        (run_dir / f"slot{i}.md").write_text(f"# Topic_{i}_Init\n\n" + ("科研内容" * 400), encoding="utf-8")
        (run_dir / f"slot{i}.manifest.json").write_text(json.dumps({"slot": i, "doi": "10.1038/old"}), encoding="utf-8")
    (run_dir / "review_report.md").write_text("AUDIT_STATUS: PASS\n", encoding="utf-8")

    slot1_sha_before = _sha256_file(run_dir / "slot1.md")
    new_doi = "10.1038/s41467-026-55555-e"

    class DummyRunStore:
        def signature(self, payload):
            return "sig"
        def can_reuse_stage(self, *a, **kw):
            return False
        def __getattr__(self, name):
            return lambda *a, **kw: None

    def fake_orch(**kw):
        bp = kw["bundle_plan"]
        for i in range(1, 5):
            md_p = run_dir / f"slot{i}.md"
            if not md_p.exists():
                md_p.write_text(f"# {bp[i-1]['topic_name']}\n\n" + ("新科研内容" * 400), encoding="utf-8")
                (run_dir / f"slot{i}.manifest.json").write_text(json.dumps({"slot": i, "doi": bp[i-1]["doi"]}), encoding="utf-8")
        (run_dir / "review_report.md").write_text("AUDIT_STATUS: PASS\n", encoding="utf-8")
        return {"status": "ok"}

    monkeypatch.setattr(run_daily_draft, "HAS_OPENCODE", True)
    monkeypatch.setattr(run_daily_draft, "orchestrate_daily_bundle", fake_orch)
    monkeypatch.setattr(run_daily_draft, "render", lambda md, **kw: f"<p>{md}</p>")
    monkeypatch.setattr(
        run_daily_draft,
        "check_duplicate",
        lambda art, acct, **kw: (True, "dup") if "Topic_3_Init" in art.get("title", "") else (False, ""),
    )
    monkeypatch.setattr(
        run_daily_draft,
        "_select_candidate_for_slot",
        lambda s, acct, used, **kw: {"slot": s, "topic_name": "Topic_3_Fresh", "doi": new_doi, "pillar_id": "p3"},
    )
    monkeypatch.setattr(lh, "WebVpnDownloader", lambda: types.SimpleNamespace(download_via_webvpn=lambda d: None))
    monkeypatch.setattr(lh.LiteratureHarvester, "harvest_by_doi", lambda self, d, **kw: {"doi": d, "title": "Fresh Paper"})
    new_slug = lh.LiteratureHarvester.safe_doi_slug(new_doi)
    new_pdir = tmp_path / "data" / "literature_cache" / new_slug
    ext_dir = new_pdir / f"pdf_extracted_v{run_daily_draft.EXTRACTOR_VERSION}"
    ext_dir.mkdir(parents=True, exist_ok=True)
    (ext_dir / "full_paper_bundle.json").write_text(json.dumps({"doi": new_doi}), encoding="utf-8")
    (ext_dir / "full_text_extracted.md").write_text("Text", encoding="utf-8")
    import scripts.worker_orchestrator as wo
    monkeypatch.setattr(
        wo,
        "_load_runtime_model_routes",
        lambda pr, **kw: (types.SimpleNamespace(source="live"), {}, {"translator": [{"model_id": "m"}], "reviewer": [{"model_id": "m"}]}),
    )
    monkeypatch.setattr(wo, "run_full_translation_worker", lambda **kw: {"success": True})

    articles, _ = run_daily_draft._run_stage6_dedup_cycle(
        run_dir=run_dir,
        run_id="run_ok_1",
        account_name="research_subscription",
        bundle_plan=bundle_plan,
        plan_path=plan_path,
        paper_dir=paper_dir,
        bundle_json_path=bundle_json_path,
        assets_manifest=assets_manifest,
        assets_manifest_path=assets_manifest_path,
        fig_cdn_map={},
        doi="10.1038/old",
        update_appmsgid=None,
        run_store=DummyRunStore(),
        use_workers=True,
    )

    assert _sha256_file(run_dir / "slot1.md") == slot1_sha_before
    assert "Topic_3_Fresh" in articles[2]["title"]
    dedup_state = json.loads((run_dir / "dedup_state.json").read_text(encoding="utf-8"))
    assert dedup_state["slots"]["3"]["active_doi"] == new_doi
    assert dedup_state["slots"]["3"]["active_candidate"]["doi"] == new_doi
    assert dedup_state["slots"]["3"]["status"] == "PASS"
    assert dedup_state["slots"]["3"]["retry_count"] == 1
