r"""End-to-End Daily Multi-Article Draft Automation Script (v3.1 Upgraded)
Chains:
  Step 1: UCB Secondary Slot Optimization (Slot 1 Locked as Literature Review)
          + Stage 1 Ultra-Recent Hybrid Subscription (WebVPN) / OA Literature Discovery
  Step 2: Stage 2 PyMuPDF 250-DPI Deconstruction (Prose-Masking Crop + Bold-Span Subpanel Detection)
  Step 3: Standardized Cover Generation (900x383 / 500x500) + Immutable Naming CDN Upload
  Step 4: Stage 3 Grounded Translation & UCB Secondary Drafting + Self-Healing 3-Gate Grounding Assertions
  Step 5: Triple Deduplication Barrier (Zero Reuse of Historical or Earlier-Today Content)
  Step 6: Native WeChat Multi-Article Draft Box Ingestion + Ledger Micro-Tag Recording

Internal per-account pipeline component. The supported dual-account entry point is `scripts/run_autonomous.py`; this module is not registered with an external scheduler.
"""
from __future__ import annotations
import re
import sys
import os
import argparse
import json
from pathlib import Path
from datetime import datetime
from typing import Optional

sys.path.insert(0, os.path.abspath("."))
sys.stdout.reconfigure(encoding="utf-8")

from scripts.topic_rotator import select_daily_bundle
from scripts.render_wechat import render
from scripts.multi_draft_builder import build_multi_article_draft
from scripts.worker_orchestrator import orchestrate_daily_bundle, HAS_OPENCODE
from scripts.literature_harvester import LiteratureHarvester, is_whitelisted_journal
from scripts.literature_pdf_extractor import LiteraturePdfExtractor
from scripts.literature_typesetter import (
    account_short_key,
    make_head_cover,
    make_sub_cover,
    stage_and_upload_account_assets,
    verify_grounding_assertions,
    synthesize_pure_zh_headline,
    truncate_wechat_title,
)
from scripts.dedup_checker import check_duplicate, load_ledger
from scripts.delivery_safety import build_delivery_fingerprint
from scripts.pipeline_resume import PipelineRunStore, ResumeError, file_sha256, resolve_run_dir


def slugify(text: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]", "_", text.strip()).strip("_")


def count_chinese_chars(text: str) -> int:
    """Counts Chinese characters (CJK Unified Ideographs)."""
    return len(re.findall(r"[\u4e00-\u9fff]", text))


COLLECTION_PILLAR_IDS = {
    "scientific_agents",
    "computational_chemistry",
    "multiscale_simulation",
    "scientific_ml",
    "research_data",
    "literature_manuscript",
    "industrial_rd",
}


def extract_collection_pillar_id(md_text: str, planned: str | None = None) -> str:
    """Read the hidden machine marker emitted by the writer or an explicit plan."""
    candidate = (planned or "").strip()
    if candidate in COLLECTION_PILLAR_IDS:
        return candidate
    match = re.search(
        r"<!--\s*COLLECTION_PILLAR_ID:\s*([a-z_]+)\s*-->",
        md_text,
        flags=re.IGNORECASE,
    )
    if match and match.group(1).strip().lower() in COLLECTION_PILLAR_IDS:
        return match.group(1).strip().lower()
    return "scientific_agents"


def extract_meta_from_markdown(md_text: str, fallback_title: str) -> tuple[str, str, str]:
    """Extracts title, digest and clean markdown body."""
    lines = md_text.strip().split("\n")
    title = fallback_title
    digest = ""
    body_lines = []

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("# ") and title == fallback_title:
            title = stripped[2:].strip()
            continue
        if stripped.startswith("<!--") and "COLLECTION_PILLAR_ID:" in stripped:
            continue
        if stripped.startswith("> ") and not digest:
            digest = stripped[2:].strip()
            continue
        body_lines.append(line)

    body_md = "\n".join(body_lines)
    if not digest:
        digest = body_md[:100].replace("#", "").replace("\n", " ").strip()
    title = truncate_wechat_title(title, 58)
    return title, digest[:120], body_md


def resolve_stage1_paper(
    account_name: str,
    preferred_domain_tag: Optional[str] = None,
    force_fresh_harvest: bool = True,
) -> tuple[str, Path, dict]:
    """Resolves or harvests a brand-new Stage 1 research paper (Subscription via WebVPN or OA)
    sorted by publication_date:desc and strictly absent from history_ledger.json.
    """
    harvester = LiteratureHarvester()
    rec = harvester.discover_and_download_fresh_paper(
        account_key=account_name,
        preferred_domain_tag=preferred_domain_tag,
        min_figures=3,
    )
    doi = rec["doi"]
    paper_dir = Path(rec.get("folder") or (Path("data/literature_cache") / slugify(doi)))
    return doi, paper_dir, rec


def _write_run_json(path: Path, payload) -> None:
    """Atomically persist a JSON checkpoint artifact."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as stream:
        json.dump(payload, stream, ensure_ascii=False, indent=2, default=str)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def _load_run_json(path: Path) -> dict:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ResumeError(f"Run artifact is missing or unreadable: {path}") from exc
    if not isinstance(payload, dict):
        raise ResumeError(f"Run artifact must be a JSON object: {path}")
    return payload


def _bundle_artifacts(bundle: dict) -> list[Path]:
    paths: list[Path] = []
    for figure in bundle.get("figures", []):
        value = figure.get("local_path")
        if value:
            path = Path(value)
            if not path.is_absolute():
                path = (Path.cwd() / path).resolve()
            paths.append(path)
    return list(dict.fromkeys(paths))


def _run_daily_pipeline_impl(
    account_name: str,
    use_workers: bool,
    update_appmsgid: Optional[str | int],
    force_fresh_harvest: bool,
    run_store: PipelineRunStore,
):
    run_dir = run_store.run_dir
    run_meta = run_store.manifest().get("metadata", {})
    today_str = run_meta.get("run_date") or datetime.now().strftime("%Y-%m-%d")
    date_compact = run_meta.get("date_compact") or today_str.replace("-", "")
    print(f"\n========================================================")
    print(f"  STARTING RESUMABLE WECHAT PIPELINE [{today_str}]")
    print(f"  Run ID: {run_store.run_id}")
    print(f"  Target Account: {account_name}")
    print(f"========================================================\n")

    # Stage 1: topic selection and authentic paper acquisition.
    print("[Stage 1/8] Topic selection and authentic paper acquisition...")
    source_signature = run_store.signature({
        "contract": "source-acquisition-v2", "account": account_name,
        "fresh_harvest": force_fresh_harvest,
    })
    plan_path = run_dir / "bundle_plan.json"
    source_context_path = run_dir / "source_context.json"
    source_context = None

    if run_store.can_reuse_stage("SOURCE_ACQUISITION", source_signature):
        source_context = _load_run_json(source_context_path)
        print("  [Resume] Reusing verified source-acquisition checkpoint.")
    else:
        run_store.start_stage("SOURCE_ACQUISITION", source_signature, {"account": account_name})
        if source_context_path.is_file():
            candidate = _load_run_json(source_context_path)
            candidate_pdf_value = candidate.get("pdf_path")
            expected_pdf_sha = candidate.get("pdf_sha256")
            if not candidate_pdf_value or not expected_pdf_sha:
                raise ResumeError("Saved source context lacks a PDF path or SHA-256; do not silently reacquire a different paper.")
            candidate_pdf = Path(candidate_pdf_value)
            if not candidate_pdf.is_file():
                raise ResumeError(f"Saved source PDF is missing: {candidate_pdf}. Repair that exact source or start a new run.")
            if file_sha256(candidate_pdf) != expected_pdf_sha:
                raise ResumeError("Saved source PDF hash changed after acquisition; start a new run to avoid silently switching papers.")
            saved_plan = candidate.get("bundle_plan")
            if not isinstance(saved_plan, list) or len(saved_plan) != 4:
                raise ResumeError("Saved source context does not contain the original four-slot topic plan.")
            if plan_path.is_file():
                persisted_plan = json.loads(plan_path.read_text(encoding="utf-8"))
                if persisted_plan != saved_plan:
                    raise ResumeError("Saved topic plan differs from the source-context checkpoint; refusing to mix task plans.")
            else:
                _write_run_json(plan_path, saved_plan)
            source_context = candidate
            print("  [Resume] Recovered source artifact saved before prior process stopped.")

        if source_context is None:
            if plan_path.is_file():
                bundle_plan = json.loads(plan_path.read_text(encoding="utf-8"))
                if not isinstance(bundle_plan, list) or len(bundle_plan) != 4:
                    raise ResumeError(f"Saved topic plan is invalid: {plan_path}")
                print("  [Resume] Retaining the previously selected topic bundle.")
            else:
                bundle_plan = select_daily_bundle(k_sub=3, account_key=account_name)
                if len(bundle_plan) != 4:
                    raise RuntimeError(f"Topic selector returned {len(bundle_plan)} slots; exactly four are required.")
                _write_run_json(plan_path, bundle_plan)
            pref_domain = bundle_plan[0].get("domain_tag") if bundle_plan else None
            doi, paper_dir, paper_meta = resolve_stage1_paper(
                account_name, preferred_domain_tag=pref_domain,
                force_fresh_harvest=force_fresh_harvest,
            )
            pdf_path = paper_dir / "paper.pdf"
            if not pdf_path.is_file() or pdf_path.read_bytes()[:5] != b"%PDF-":
                raise RuntimeError(f"[Stage 1 Error] Missing or invalid PDF header at {pdf_path}")
            source_context = {
                "account_key": account_name, "doi": doi,
                "paper_dir": str(paper_dir.resolve()), "pdf_path": str(pdf_path.resolve()),
                "pdf_sha256": file_sha256(pdf_path), "paper_meta": paper_meta,
                "bundle_plan": bundle_plan,
            }
            _write_run_json(source_context_path, source_context)
        else:
            bundle_plan = source_context.get("bundle_plan", [])
            if len(bundle_plan) != 4:
                raise ResumeError("Recovered source context does not contain four planned slots.")

        pdf_path = Path(source_context["pdf_path"])
        if not pdf_path.is_file() or pdf_path.read_bytes()[:5] != b"%PDF-":
            raise ResumeError(f"Saved source PDF is no longer valid: {pdf_path}")
        run_store.complete_stage(
            "SOURCE_ACQUISITION", source_signature, [source_context_path, plan_path, pdf_path],
            {"doi": source_context["doi"], "pdf_path": str(pdf_path),
             "pdf_sha256": source_context["pdf_sha256"],
             "download_channel": source_context["paper_meta"].get("download_channel", "unknown")},
        )

    pdf_path = Path(source_context["pdf_path"])
    doi = source_context["doi"]
    paper_dir = Path(source_context["paper_dir"])
    paper_meta = source_context["paper_meta"]
    bundle_plan = source_context["bundle_plan"]
    if file_sha256(pdf_path) != source_context.get("pdf_sha256"):
        raise ResumeError("Acquired PDF no longer matches the source checkpoint.")
    print(f"  [Stage 1 PASS] DOI: {doi} | PDF: {pdf_path}")

    # Stage 2: deterministic extraction keyed by the immutable PDF hash.
    print("\n[Stage 2/8] Native PyMuPDF extraction...")
    extracted_dir = paper_dir / "pdf_extracted"
    bundle_json_path = extracted_dir / "full_paper_bundle.json"
    extracted_text_path = extracted_dir / "full_text_extracted.md"
    extraction_manifest_path = run_dir / "pdf_extraction_manifest.json"
    extraction_signature = run_store.signature({
        "contract": "pdf-extraction-v2", "pdf_sha256": source_context["pdf_sha256"],
        "extractor": "LiteraturePdfExtractor", "dpi": 250,
    })
    if run_store.can_reuse_stage("PDF_EXTRACTION", extraction_signature):
        bundle = _load_run_json(bundle_json_path)
        print("  [Resume] Reusing hash-verified PDF extraction.")
    else:
        run_store.start_stage("PDF_EXTRACTION", extraction_signature, {"pdf_path": str(pdf_path)})
        extractor = LiteraturePdfExtractor(dpi=250)
        bundle = extractor.extract(
            pdf_path=pdf_path, output_dir=extracted_dir,
            meta={
                "title": paper_meta.get("title", ""), "doi": doi,
                "journal": paper_meta.get("journal", "Nature Communications"),
                "publication_year": paper_meta.get("publication_year", paper_meta.get("year", 2025)),
                "authors": paper_meta.get("authors", []),
                "institutions": paper_meta.get("institutions", []),
                "source_url": f"https://doi.org/{doi}",
            },
        )
        outputs = [bundle_json_path, extracted_text_path, *_bundle_artifacts(bundle)]
        outputs = list(dict.fromkeys(Path(p).resolve() for p in outputs if Path(p).is_file()))
        if not bundle_json_path.is_file() or not extracted_text_path.is_file():
            raise RuntimeError("PDF extractor did not produce the required bundle and full-text artifacts.")
        _write_run_json(extraction_manifest_path, {
            "input_signature": extraction_signature,
            "pdf_sha256": source_context["pdf_sha256"],
            "bundle_sha256": file_sha256(bundle_json_path),
            "full_text_sha256": file_sha256(extracted_text_path),
            "figure_artifacts": [str(p) for p in _bundle_artifacts(bundle)],
        })
        outputs.append(extraction_manifest_path)
        run_store.complete_stage(
            "PDF_EXTRACTION", extraction_signature, outputs,
            {"bundle_path": str(bundle_json_path), "figures": len(bundle.get("figures", [])),
             "words": bundle.get("deconstruction_statistics", {}).get("total_words_extracted", 0)},
        )

    stats = bundle.get("deconstruction_statistics", {})
    print(f"  [Stage 2 PASS] {len(bundle.get('figures', []))} figures, "
          f"{stats.get('total_words_extracted', 0)} words -> {bundle_json_path}")
    for item in bundle_plan:
        item.setdefault("topic_name", str(item.get("pillar_name") or "Research topic") +
                         " — " + str(item.get("domain_tag") or ""))
        item.setdefault("slot_type", item.get("type", "secondary"))
    bundle_plan[0]["paper_dir"] = str(paper_dir)
    bundle_plan[0]["doi"] = doi
    for item in bundle_plan:
        item.setdefault(
            "topic_name",
            str(item.get("pillar_name") or "Research topic") + " — " + str(item.get("domain_tag") or ""),
        )
        item.setdefault("slot_type", item.get("type", "secondary"))
    # Keep bundle_plan.json as the immutable selector output recorded in source_context.json.
    # paper_dir/DOI enrichment and the display defaults above are derived in memory only.

    # Stage 3: deterministic covers and idempotent WeChat media-library reconciliation.
    print("\n[Stage 3/8] Standardized assets and WeChat CDN upload...")
    acc_short = account_short_key(account_name)
    doi_slug = slugify(doi)
    covers_dir = run_dir / "staged_covers"
    covers_dir.mkdir(parents=True, exist_ok=True)
    cover_files = {
        "slot1": covers_dir / f"cover_head_{acc_short}_{doi_slug}_{date_compact}_v2.png"
    }
    for slot in range(2, 5):
        plan_item = bundle_plan[slot - 1]
        pillar = plan_item.get("collection_pillar_id") or "scientific_agents"
        cover_files[f"slot{slot}"] = covers_dir / f"cover_sub_{acc_short}_s{slot}_{pillar}_{doi_slug}_{date_compact}.png"
    assets_manifest_path = run_dir / "uploaded_assets_manifest.json"
    asset_signature = run_store.signature({
        "contract": "asset-stage-v3-remote-reconcile", "account": account_name, "run_date": today_str,
        "doi": doi, "paper_meta": paper_meta,
        "bundle_sha256": file_sha256(bundle_json_path),
        "cover_names": {key: path.name for key, path in cover_files.items()},
    })
    local_assets_valid = run_store.can_reuse_stage("ASSET_GENERATION_UPLOAD", asset_signature)
    run_store.start_stage(
        "ASSET_GENERATION_UPLOAD", asset_signature,
        {"account": account_name, "remote_media_reconciliation": True},
    )
    if local_assets_valid:
        print("  [Resume] Local cover/figure files are hash-valid; checking the live WeChat media library by immutable filename.")
    else:
        if doi == "10.1038/s41467-024-45990-w":
            make_head_cover(
                out_path=cover_files["slot1"], account_name=account_name,
                journal_tag=f"Nature Communications (2024) | DOI: {doi}",
                headline_line1="原位调控单原子钴配位场破缺电子对称性",
                headline_line2="Cl-Co-N4 动态重构实现超高效氧还原与锌空电池",
                meta_line="中国科大国家同步辐射实验室刘庆华 / 中南大学潘军团队",
            )
        elif doi == "10.1038/s41467-024-47101-1":
            make_head_cover(
                out_path=cover_files["slot1"], account_name=account_name,
                journal_tag=f"Nature Communications (2024) | DOI: {doi}",
                headline_line1="构筑单一 [0001] 取向锌负极消除晶格错配",
                headline_line2="零错配 ~ABABAB~ 持续同质外延实现长寿命水系锌电池",
                meta_line="中南大学周江、梁叔全 / 中科院金属所李江旭团队",
            )
        else:
            journal = paper_meta.get("journal", "Nature Portfolio")
            year = paper_meta.get("year", 2026)
            headline = synthesize_pure_zh_headline(
                paper_meta.get("title", ""), bundle.get("abstract", ""),
                is_guoke=("guoke" in account_name),
            )
            institution = (paper_meta.get("institutions") or ["国际前沿科研团队"])[0]
            author = (paper_meta.get("authors") or ["通讯作者"])[-1]
            make_head_cover(
                out_path=cover_files["slot1"], account_name=account_name,
                journal_tag=f"{journal[:22]} ({year}) | {doi}",
                headline_line1=headline[:22] or "顶刊最新前沿成果深度直译精读",
                headline_line2=headline[22:48] or "多模态原位谱学与原子级微观构效关系解析",
                meta_line=f"{institution[:18]} {author}团队",
            )
        for slot in range(2, 5):
            item = bundle_plan[slot - 1]
            pillar = item.get("collection_pillar_id") or "scientific_agents"
            make_sub_cover(
                out_path=cover_files[f"slot{slot}"], account_name=account_name,
                category_label=(item.get("domain_tag") or "前沿专栏")[:6],
                heading_text=(item.get("pillar_name") or "前沿科研进展")[:12],
                sub_text=(item.get("domain_tag") or "深度技术解析")[:17],
                source_tag=f"TOPIC: {item.get('pillar_id', pillar).upper()}",
            )

    # Always reconcile the remote media library. This function looks up each
    # deterministic filename first and uploads only absent assets.
    assets_manifest = stage_and_upload_account_assets(
        account_name=account_name, doi_slug=doi_slug, date_compact=date_compact,
        bundle_path=bundle_json_path, cover_files=cover_files,
    )
    _write_run_json(assets_manifest_path, assets_manifest)
    asset_outputs = [assets_manifest_path, *cover_files.values()]
    standard_figures = bundle_json_path.parent / "standard_figures"
    if standard_figures.is_dir():
        asset_outputs.extend(p for p in standard_figures.glob("*.png") if p.is_file())
    run_store.complete_stage(
        "ASSET_GENERATION_UPLOAD", asset_signature, asset_outputs,
        {"manifest_path": str(assets_manifest_path), "covers": len(assets_manifest.get("covers", {})),
         "figures": len(assets_manifest.get("figures_cdn", {})),
         "remote_media_reconciled": True},
    )
    print(f"  [Stage 3 PASS] Reconciled {len(assets_manifest.get('all_assets', {}))} remote media assets.")
    fig_cdn_map = {int(key): value for key, value in assets_manifest["figures_cdn"].items()}

    # Stage 4: translation, slot-level Writer caches and Reviewer cache.
    print("\n[Stage 4/8] Translation, Writer and Reviewer...")
    worker_summary_path = run_dir / "worker_summary.json"
    worker_signature = run_store.signature({
        "contract": "writer-review-stage-v2", "account": account_name,
        "bundle_plan": bundle_plan, "bundle_sha256": file_sha256(bundle_json_path),
        "assets_manifest_sha256": file_sha256(assets_manifest_path),
    })
    # Always re-enter the orchestrator on resume. It validates current model routes,
    # prompt versions and exact per-slot/job manifests before reusing any Worker result.
    # A coarse run-level cache here would bypass those freshness checks.
    run_store.start_stage("WRITER_AND_REVIEW", worker_signature, {"slot_count": len(bundle_plan)})
    if not use_workers or not HAS_OPENCODE:
        raise RuntimeError("Governed OpenCode Writer/Reviewer workers are required; no degraded draft is permitted.")
    worker_summary = orchestrate_daily_bundle(
        project_root=os.path.abspath("."), bundle_plan=bundle_plan,
        target_dir=run_dir, paper_bundle_path=bundle_json_path,
        figures_cdn_map=fig_cdn_map, writer_timeout=360, reviewer_timeout=240,
        checkpoint_store=run_store,
    )
    _write_run_json(worker_summary_path, worker_summary)

    report_file = run_dir / "review_report.md"
    if not report_file.is_file():
        raise RuntimeError(f"[REVIEW GATE BLOCKED] Reviewer report is missing: {report_file}")
    report_text = report_file.read_text(encoding="utf-8", errors="replace")
    verdicts = re.findall(r"(?im)^\s*AUDIT_STATUS:\s*(PASS|FAIL)\s*$", report_text)
    if verdicts != ["PASS"]:
        raise RuntimeError("[REVIEW GATE BLOCKED] Missing, duplicate, malformed or FAIL verdict.")
    worker_outputs = [worker_summary_path, report_file]
    for slot in range(1, 5):
        slot_file = run_dir / f"slot{slot}.md"
        slot_manifest = run_dir / f"slot{slot}.manifest.json"
        if not slot_file.is_file() or not slot_manifest.is_file():
            raise RuntimeError(f"Writer slot {slot} lacks output or validation manifest.")
        worker_outputs.extend([slot_file, slot_manifest])
        review_signature = run_store.signature({
            "writer_output_sha256": file_sha256(slot_file),
            "review_report_sha256": file_sha256(report_file),
        })
        run_store.checkpoint_article_stage(
            slot, "REVIEW", "COMPLETED", review_signature, [slot_file, report_file],
            {"verdict": "PASS"},
        )
    translation_dir = paper_dir / "translation"
    for path in (translation_dir / "full_translation.md",
                 translation_dir / "figure_captions_zh.md",
                 translation_dir / "translation_manifest.json",
                 translation_dir / "translation_review.md"):
        if path.is_file():
            worker_outputs.append(path)
    if not run_store.can_reuse_stage("WRITER_AND_REVIEW", worker_signature):
        run_store.complete_stage(
            "WRITER_AND_REVIEW", worker_signature, worker_outputs,
            {"review_report": str(report_file), "audit_status": "PASS", "writer_slots": 4},
        )
    print("  [Stage 4 PASS] Exactly one explicit AUDIT_STATUS: PASS.")

    # Stage 5: render once and persist the exact HTML payload for subsequent stages.
    print("\n[Stage 5/8] Article assembly and WeChat rendering...")
    prepared_path = run_dir / "prepared_articles.json"
    collections_path = Path("config/collections.json")
    collections_sha = file_sha256(collections_path) if collections_path.is_file() else "missing"
    assembly_signature = run_store.signature({
        "contract": "article-assembly-v2",
        "slot_hashes": [file_sha256(run_dir / f"slot{i}.md") for i in range(1, 5)],
        "asset_manifest_sha256": file_sha256(assets_manifest_path),
        "collections_config_sha256": collections_sha,
        "renderer": "render_wechat-v1",
    })
    if run_store.can_reuse_stage("ARTICLE_ASSEMBLY", assembly_signature):
        articles_data = json.loads(prepared_path.read_text(encoding="utf-8"))
        if not isinstance(articles_data, list) or len(articles_data) != 4:
            raise ResumeError("Prepared article artifact must contain exactly four entries.")
        print("  [Resume] Reusing hash-verified prepared HTML payloads.")
    else:
        run_store.start_stage("ARTICLE_ASSEMBLY", assembly_signature, {"slots": 4})
        articles_data = []
        for slot in range(1, 5):
            slot_file = run_dir / f"slot{slot}.md"
            if not slot_file.is_file() or slot_file.stat().st_size < 50:
                raise RuntimeError(f"[Option A Abort] Slot {slot} markdown missing or empty: {slot_file}")
            markdown = slot_file.read_text(encoding="utf-8")
            plan_item = bundle_plan[slot - 1]
            title, digest, body_md = extract_meta_from_markdown(markdown, plan_item.get("topic_name", f"Slot {slot}"))
            pillar_id = extract_collection_pillar_id(markdown, plan_item.get("collection_pillar_id"))
            html_body = render(body_md, metadata={"account_key": account_name, "pillar_id": pillar_id})
            cover = assets_manifest["covers"][f"slot{slot}"]
            article_doi = doi if slot == 1 else plan_item.get("doi", "")
            bundle_ref = str(bundle_json_path) if slot == 1 else ""
            taxonomy_pillar = "literature_translation" if slot == 1 else plan_item.get("pillar_id", pillar_id)
            tags = {
                "domain_tag": plan_item.get("domain_tag", ""),
                "angle_tag": plan_item.get("angle_tag", ""),
                "headline_syntax": plan_item.get("headline_syntax", ""),
                "sentiment_archetype": plan_item.get("sentiment_archetype", ""),
            }
            required_chars = 1500 if slot == 1 else 1000
            actual_chars = count_chinese_chars(html_body)
            if actual_chars < required_chars:
                raise AssertionError(f"Slot {slot} has {actual_chars} Chinese characters; requires {required_chars}.")
            articles_data.append({
                "slot": slot, "type": "header" if slot == 1 else "secondary",
                "pillar_id": pillar_id, "taxonomy_pillar_id": taxonomy_pillar,
                "micro_tags": tags, "title": title, "digest": digest, "doi": article_doi,
                "md_body": markdown, "bundle_path": bundle_ref, "html_body": html_body,
                "file_id": cover["file_id"], "cdn_url": cover["cdn_url"],
                "cover_name": cover["cover_name"], "strict_zero_reuse": not bool(update_appmsgid),
            })
        _write_run_json(prepared_path, articles_data)
        for article in articles_data:
            slot_file = run_dir / f"slot{article['slot']}.md"
            article_sig = run_store.signature({
                "slot_sha256": file_sha256(slot_file),
                "prepared_html_sha256": run_store.signature(article["html_body"]),
                "collections_config_sha256": collections_sha,
            })
            run_store.checkpoint_article_stage(
                article["slot"], "ASSEMBLY", "COMPLETED", article_sig, [slot_file, prepared_path],
                {"title": article["title"]},
            )
        run_store.complete_stage(
            "ARTICLE_ASSEMBLY", assembly_signature, [prepared_path],
            {"article_count": len(articles_data), "payload_sha256": file_sha256(prepared_path)},
        )

    # Stage 6: re-run this inexpensive gate against the live history ledger.
    print("\n[Stage 6/8] Triple deduplication and preflight...")
    preflight_path = run_dir / "preflight_report.json"
    history_path = Path("data/editorial/history_ledger.json")
    dedup_signature = run_store.signature({
        "prepared_articles_sha256": file_sha256(prepared_path),
        "history_ledger_sha256": file_sha256(history_path) if history_path.is_file() else "missing",
        "dedup_contract": "triple-dedup-v1",
    })
    run_store.start_stage("DEDUPE_AND_PREFLIGHT", dedup_signature, {"article_count": len(articles_data)})
    preflight = []
    for article in articles_data:
        ignore_id = update_appmsgid if update_appmsgid else None
        is_duplicate, reason = check_duplicate(article, account_name, ignore_appmsgid=ignore_id)
        preflight.append({"slot": article["slot"], "title": article["title"],
                          "duplicate": bool(is_duplicate), "reason": reason})
        if is_duplicate:
            raise AssertionError(
                f"[STEP 6 DEDUP REJECTION] Slot {article['slot']} '{article['title']}' failed:\n{reason}"
            )
        print(f"  [Dedup PASS] Slot {article['slot']}: '{article['title'][:36]}...'")
    _write_run_json(preflight_path, {"status": "PASS", "articles": preflight})
    run_store.complete_stage("DEDUPE_AND_PREFLIGHT", dedup_signature, [preflight_path],
                             {"articles": len(articles_data), "status": "PASS"})

    # Stage 7: remote side effect. Unknown outcomes remain blocked by the delivery ledger.
    print(f"\n[Stage 7/8] WeChat draft delivery for {account_name}...")
    delivery_result_path = run_dir / "delivery_result.json"
    delivery_signature = build_delivery_fingerprint(account_name, articles_data, update_appmsgid)
    if run_store.can_reuse_stage("DRAFT_DELIVERY", delivery_signature):
        cached_result = _load_run_json(delivery_result_path)
        if cached_result.get("collection_state") == "DRAFT_SELECTION_VERIFIED":
            print("  [Resume] Draft and editor collection selections already verified.")
            run_store.finish("COMPLETED", {"appmsgid": str(cached_result.get("appmsgid")),
                                           "delivery_state": cached_result.get("delivery_state"),
                                           "collection_state": cached_result.get("collection_state")})
            return cached_result
        print("  [Resume] Existing draft is preserved; retrying only the pending post-save operation.")
    run_store.start_stage("DRAFT_DELIVERY", delivery_signature, {"article_count": len(articles_data)})
    result = build_multi_article_draft(account_name, articles_data, update_appmsgid=update_appmsgid)
    _write_run_json(delivery_result_path, result)

    summary = {
        "run_id": run_store.run_id, "date": today_str, "account": account_name, "doi": doi,
        "download_channel": paper_meta.get("download_channel", "unknown"),
        "paper_title": bundle.get("meta", {}).get("title", ""),
        "figures_count": len(bundle.get("figures", [])),
        "appmsgid": result.get("appmsgid"),
        "delivery_state": result.get("delivery_state", "UNKNOWN"),
        "collection_state": result.get("collection_state", "NATIVE_ASSIGNMENT_PENDING"),
        "native_album_membership": result.get("native_album_membership", "PENDING_PUBLICATION"),
        "collection_targets": result.get("collection_targets", []),
        "screenshot": result.get("screenshot"),
        "slots": [{
            "slot": article["slot"], "title": article["title"],
            "pillar_id": article["pillar_id"], "taxonomy_pillar_id": article["taxonomy_pillar_id"],
            "micro_tags": article["micro_tags"], "chinese_chars": count_chinese_chars(article["html_body"]),
            "cover_name": article["cover_name"], "cover_file_id": article["file_id"],
        } for article in articles_data],
    }
    summary_path = run_dir / "pipeline_run_summary.json"
    _write_run_json(summary_path, summary)
    run_store.complete_stage(
        "DRAFT_DELIVERY", delivery_signature, [delivery_result_path, summary_path],
        {"appmsgid": str(result.get("appmsgid")), "delivery_state": result.get("delivery_state"),
         "collection_state": result.get("collection_state")},
    )
    status = "COMPLETED" if result.get("collection_state") == "DRAFT_SELECTION_VERIFIED" else "COMPLETED_WITH_PENDING_DELIVERY"
    run_store.finish(status, {"appmsgid": str(result.get("appmsgid")),
                              "delivery_state": result.get("delivery_state"),
                              "collection_state": result.get("collection_state")})
    print(f"\n[Draft Saved] {account_name} -> appmsgid={result.get('appmsgid')} "
          f"| delivery={result.get('delivery_state')} | collection={result.get('collection_state')}")
    return result


def run_daily_pipeline(
    account_name: str = "guoke_lowcarbon",
    use_workers: bool = True,
    update_appmsgid: Optional[str | int] = None,
    force_fresh_harvest: bool = False,
    resume_run: Optional[str] = None,
):
    if not use_workers:
        raise ResumeError(
            "The resumable daily draft pipeline requires the governed OpenCode Worker path; "
            "--no-workers is rejected before source acquisition or media upload."
        )
    run_root = Path("data/daily_runs")
    is_resume = bool(resume_run)
    if resume_run:
        run_dir = resolve_run_dir(run_root, account_name, resume_run)
        run_store = PipelineRunStore.resume(run_dir, account_name)
        saved_meta = run_store.manifest().get("metadata", {})
        saved_update = saved_meta.get("update_appmsgid")
        if update_appmsgid is not None and str(update_appmsgid) != str(saved_update):
            raise ResumeError("Requested update_appmsgid does not match the saved run.")
        update_appmsgid = saved_update
        use_workers = bool(saved_meta.get("use_workers", use_workers))
        force_fresh_harvest = bool(saved_meta.get("force_fresh_harvest", False))
        print(f"[Resume] Run ID {run_store.run_id}: {run_dir}")
    else:
        now = datetime.now().astimezone()
        run_date = now.strftime("%Y-%m-%d")
        date_compact = now.strftime("%Y%m%d")
        import uuid
        run_id = now.strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:8]
        run_dir = run_root / run_date / account_name / run_id
        run_store = PipelineRunStore(
            run_dir, account_name, create=True,
            metadata={
                "run_date": run_date, "date_compact": date_compact,
                "update_appmsgid": str(update_appmsgid) if update_appmsgid is not None else None,
                "use_workers": bool(use_workers),
                "force_fresh_harvest": bool(force_fresh_harvest),
            },
        )
        print(f"[New run] Created {run_store.run_id}: {run_dir}")

    with run_store.run_lease():
        if is_resume:
            # Acquire the process lease before inspecting interruption state so a
            # second invocation cannot mark a live run as interrupted.
            run_store.mark_interrupted()
        try:
            return _run_daily_pipeline_impl(
                account_name, use_workers, update_appmsgid, force_fresh_harvest, run_store
            )
        except Exception as exc:
            try:
                state = json.loads(run_store.state_path.read_text(encoding="utf-8"))
                current = state.get("current_stage")
                if current:
                    run_store.fail_stage(current, f"{type(exc).__name__}: {exc}")
                else:
                    run_store.finish("FAILED", {"error": f"{type(exc).__name__}: {exc}"})
            except Exception:
                pass
            raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--account", default="guoke_lowcarbon", help="Account identifier")
    parser.add_argument("--no-workers", action="store_true", help="Deprecated fail-closed option; the resumable pipeline requires governed Workers")
    parser.add_argument("--update-appmsgid", default=None, help="Optional existing draft appmsgid to update in-place")
    parser.add_argument("--force-fresh-harvest", action="store_true", help="Force live Stage 1 discovery")
    parser.add_argument("--resume-run", default=None, help="Explicit run_id or exact run directory to resume")
    args = parser.parse_args()

    run_daily_pipeline(
        account_name=args.account,
        use_workers=not args.no_workers,
        update_appmsgid=args.update_appmsgid,
        force_fresh_harvest=args.force_fresh_harvest,
        resume_run=args.resume_run,
    )
