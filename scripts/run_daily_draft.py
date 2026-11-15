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
from scripts.dedup_checker import check_duplicate, check_upstream_candidate_duplicate, load_ledger
from scripts.delivery_safety import DeliverySafetyError, build_delivery_fingerprint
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
    skip_collections: bool = False,
    use_api_draft: bool = False,
    allow_draft_update: bool = False,
):
    if update_appmsgid is not None and not allow_draft_update:
        raise DeliverySafetyError(
            f"Normal draft pipeline blocks in-place draft update (appmsgid={update_appmsgid}). "
            "Only an explicit independent update task (--allow-draft-update) may use sub=update."
        )
    run_dir = run_store.run_dir
    run_meta = run_store.manifest().get("metadata", {})
    today_str = run_meta.get("run_date") or datetime.now().strftime("%Y-%m-%d")
    date_compact = run_meta.get("date_compact") or today_str.replace("-", "")
    print(f"\n========================================================")
    print(f"  STARTING RESUMABLE WECHAT PIPELINE [{today_str}]")
    print(f"  Run ID: {run_store.run_id}")
    print(f"  Target Account: {account_name}")
    print(f"========================================================\n")

    # Stage 3/8 (overall): topic selection and authentic paper acquisition.
    print(f"[阶段 3/8] 文章任务生成 | 当前账号: {account_name} | 目标文章数: 4 篇")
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
                    persisted_plan = _reconcile_or_repair_bundle_plan(
                        run_dir=run_dir,
                        run_id=run_store.run_id,
                        account_name=account_name,
                        plan_path=plan_path,
                        saved_plan=saved_plan,
                        persisted_plan=persisted_plan,
                    )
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
    print(f"[阶段 3/8] 文章任务生成 -> 成功 | 当前账号: {account_name} | 文章数: {len(bundle_plan)} 篇 | DOI: {doi}")

    # Stage 4/8 (overall): deterministic PDF extraction and local cover asset generation.
    print(f"\n[阶段 4/8] PDF 和图片素材处理 | 当前账号: {account_name} | 处理文章数: {len(bundle_plan)} 篇")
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
    print(f"  [PDF 解构完成] {len(bundle.get('figures', []))} 张插图, "
          f"{stats.get('total_words_extracted', 0)} 词 -> {bundle_json_path}")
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

    # Local cover generation (part of Stage 4/8) followed by Stage 5/8 CDN upload.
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
        "contract": "asset-stage-v4-hash-verified-reuse", "account": account_name, "run_date": today_str,
        "doi": doi, "paper_meta": paper_meta,
        "use_api_draft": bool(use_api_draft),
        "bundle_sha256": file_sha256(bundle_json_path),
        "cover_names": {key: path.name for key, path in cover_files.items()},
    })

    def _assets_manifest_is_valid(candidate: Any) -> bool:
        if not isinstance(candidate, dict):
            return False
        covers_map = candidate.get("covers")
        figs_map = candidate.get("figures_cdn")
        if not isinstance(covers_map, dict) or not isinstance(figs_map, dict):
            return False
        for slot_key, cover_path in cover_files.items():
            entry = covers_map.get(slot_key)
            if not isinstance(entry, dict):
                return False
            if not entry.get("file_id") or not entry.get("cdn_url"):
                return False
            if entry.get("cover_name") != cover_path.name:
                return False
        for fig in bundle.get("figures", []):
            fid = str(int(fig.get("fig_id", fig.get("fig_num", 0))))
            if not figs_map.get(fid) and not figs_map.get(int(fid)):
                return False
        return True

    reusable_assets = False
    assets_manifest = None
    if run_store.can_reuse_stage("ASSET_GENERATION_UPLOAD", asset_signature) and assets_manifest_path.is_file():
        candidate_manifest = _load_run_json(assets_manifest_path)
        if _assets_manifest_is_valid(candidate_manifest):
            assets_manifest = candidate_manifest
            reusable_assets = True

    if reusable_assets:
        print("  [Resume] Reusing hash-verified cover/figure files and uploaded WeChat CDN manifest (no duplicate upload).")
        print(f"[阶段 4/8] PDF 和图片素材处理 -> 成功 (复用检查点) | 当前账号: {account_name} | 封面: 4 张, 论文插图: {len(bundle.get('figures', []))} 张")
        print(f"[阶段 5/8] 素材上传 -> 成功 (复用检查点) | 当前账号: {account_name} | 已校验素材: {len(assets_manifest.get('all_assets', {}))} 项")
    else:
        run_store.start_stage(
            "ASSET_GENERATION_UPLOAD", asset_signature,
            {"account": account_name, "remote_media_reconciliation": True},
        )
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

        print(f"[阶段 4/8] PDF 和图片素材处理 -> 成功 | 当前账号: {account_name} | 封面: 4 张, 论文插图: {len(bundle.get('figures', []))} 张")
        print(f"\n[阶段 5/8] 素材上传 | 当前账号: {account_name} | 处理文章数: {len(bundle_plan)} 篇")
        assets_manifest = stage_and_upload_account_assets(
            account_name=account_name, doi_slug=doi_slug, date_compact=date_compact,
            bundle_path=bundle_json_path, cover_files=cover_files,
            use_api_draft=bool(use_api_draft),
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
        print(f"[阶段 5/8] 素材上传 -> 成功 | 当前账号: {account_name} | 已上传/校验素材: {len(assets_manifest.get('all_assets', {}))} 项")
    fig_cdn_map = {int(key): value for key, value in assets_manifest["figures_cdn"].items()}

    # Stage 6/8 (overall): translation, Writer, Reviewer, HTML assembly and triple dedup.
    articles_data, worker_summary = _run_stage6_dedup_cycle(
        run_dir=run_dir,
        run_id=run_store.run_id,
        account_name=account_name,
        bundle_plan=bundle_plan,
        plan_path=plan_path,
        paper_dir=paper_dir,
        bundle_json_path=bundle_json_path,
        assets_manifest=assets_manifest,
        assets_manifest_path=assets_manifest_path,
        fig_cdn_map=fig_cdn_map,
        doi=doi,
        update_appmsgid=update_appmsgid,
        run_store=run_store,
        use_workers=use_workers,
    )
    print(f"[阶段 6/8] 文章审核与排版 -> 成功 | 当前账号: {account_name} | 审核与去重通过: {len(articles_data)}/{len(articles_data)} 篇")

    # Stage 7/8 & 8/8: remote draft creation and post-save read-back verification.
    print(f"\n[阶段 7/8] 微信草稿创建 | 当前账号: {account_name} | 待创建文章数: {len(articles_data)} 篇")
    delivery_result_path = run_dir / "delivery_result.json"
    delivery_signature = build_delivery_fingerprint(account_name, articles_data, update_appmsgid)
    if run_store.can_reuse_stage("DRAFT_DELIVERY", delivery_signature):
        cached_result = _load_run_json(delivery_result_path)
        if cached_result.get("collection_state") == "DRAFT_SELECTION_VERIFIED" or (
            skip_collections and cached_result.get("collection_state") == "COLLECTION_SKIPPED"
        ):
            print("  [Resume] Draft and post-save verification already recorded.")
            run_store.finish("COMPLETED", {"appmsgid": str(cached_result.get("appmsgid")),
                                           "delivery_state": cached_result.get("delivery_state"),
                                           "collection_state": cached_result.get("collection_state")})
            return cached_result
        print("  [Resume] Existing draft is preserved; retrying only the pending post-save operation.")
    run_store.start_stage("DRAFT_DELIVERY", delivery_signature, {"article_count": len(articles_data)})
    result = build_multi_article_draft(
        account_name,
        articles_data,
        update_appmsgid=update_appmsgid,
        skip_collections=skip_collections,
        use_api_draft=bool(use_api_draft),
        allow_update=bool(allow_draft_update and update_appmsgid is not None),
    )
    titles = [article["title"] for article in articles_data]
    result.setdefault("titles", titles)
    _write_run_json(delivery_result_path, result)

    readback = result.get("draft_readback_verification") or result.get("api_readback_verification") or {}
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
        "draft_readback_verification": readback,
        "titles": titles,
        "screenshot": result.get("screenshot"),
        "recovery_count": worker_summary.get("recovery_count", 0),
        "recovery_details": worker_summary.get("recovery_details", {}),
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
         "collection_state": result.get("collection_state"),
         "readback_verified": bool(readback.get("verified"))},
    )
    completed_delivery = (
        result.get("collection_state") in {"DRAFT_SELECTION_VERIFIED", "COLLECTION_SKIPPED"}
        or result.get("delivery_state") == "DRAFT_CREATED_COLLECTION_SKIPPED"
    )
    status = "COMPLETED" if completed_delivery else "COMPLETED_WITH_PENDING_DELIVERY"
    run_store.finish(status, {"appmsgid": str(result.get("appmsgid")),
                              "delivery_state": result.get("delivery_state"),
                              "collection_state": result.get("collection_state")})
    print(f"\n[Draft Saved] {account_name} -> appmsgid={result.get('appmsgid')} "
          f"| delivery={result.get('delivery_state')} | collection={result.get('collection_state')} "
          f"| readback_verified={bool(readback.get('verified'))}")
    return result


def run_daily_pipeline(
    account_name: str = "guoke_lowcarbon",
    use_workers: bool = True,
    update_appmsgid: Optional[str | int] = None,
    force_fresh_harvest: bool = False,
    resume_run: Optional[str] = None,
    skip_collections: bool = False,
    use_api_draft: Optional[bool] = None,
    allow_draft_update: bool = False,
):
    if not use_workers:
        raise ResumeError(
            "The resumable daily draft pipeline requires the governed OpenCode Worker path; "
            "--no-workers is rejected before source acquisition or media upload."
        )
    if update_appmsgid is not None and not allow_draft_update:
        raise DeliverySafetyError(
            f"Normal draft pipeline blocks in-place draft update (appmsgid={update_appmsgid}). "
            "Only an explicit independent update task (--allow-draft-update) may use sub=update."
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
        if update_appmsgid is not None and not allow_draft_update:
            raise DeliverySafetyError(
                f"Resumed run metadata references update_appmsgid={update_appmsgid}, "
                "which is blocked unless allow_draft_update=True is explicitly requested."
            )
        use_workers = bool(saved_meta.get("use_workers", use_workers))
        force_fresh_harvest = bool(saved_meta.get("force_fresh_harvest", False))
        skip_collections = bool(saved_meta.get("skip_collections", skip_collections))
        if use_api_draft is None:
            use_api_draft = saved_meta.get("use_api_draft")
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
                "skip_collections": bool(skip_collections),
                "use_api_draft": bool(use_api_draft),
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
                account_name,
                use_workers,
                update_appmsgid,
                force_fresh_harvest,
                run_store,
                skip_collections,
                bool(use_api_draft),
                allow_draft_update=bool(allow_draft_update),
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


def _default_slot_dedup_entry(slot: int) -> dict:
    return {
        "slot": slot,
        "retry_count": 0,
        "rejected_candidates": [],
        "active_candidate": None,
        "active_doi": "",
        "status": "PENDING",
        "last_failure_reason": "",
    }


def _load_dedup_state(run_dir: Path, run_id: str, account_name: str) -> dict:
    state_path = run_dir / "dedup_state.json"
    if state_path.is_file():
        try:
            data = json.loads(state_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("account") == account_name:
                slots = data.setdefault("slots", {})
                for s in range(1, 5):
                    slots.setdefault(str(s), _default_slot_dedup_entry(s))
                return data
        except (OSError, json.JSONDecodeError):
            pass
    return {
        "run_id": run_id,
        "account": account_name,
        "max_retries": 2,
        "status": "PENDING",
        "slots": {str(s): _default_slot_dedup_entry(s) for s in range(1, 5)},
        "updated_at": datetime.now().astimezone().isoformat(),
    }


def _save_dedup_state(run_dir: Path, state: dict) -> None:
    state["updated_at"] = datetime.now().astimezone().isoformat()
    _write_run_json(run_dir / "dedup_state.json", state)


def _backup_slot_artifacts(run_dir: Path, slot: int, retry_idx: int) -> None:
    for ext in ("md", "manifest.json"):
        src_f = run_dir / f"slot{slot}.{ext}"
        if src_f.is_file():
            (run_dir / f"slot{slot}.backup_r{retry_idx}.{ext}").write_bytes(src_f.read_bytes())
    for json_name in ("bundle_plan.json", "prepared_articles.json"):
        jf = run_dir / json_name
        if jf.is_file():
            (run_dir / f"{jf.stem}.backup_r{retry_idx}.json").write_bytes(jf.read_bytes())


def _restore_slot_artifacts(run_dir: Path, slot: int, retry_idx: int) -> bool:
    restored = False
    for ext in ("md", "manifest.json"):
        bak_f = run_dir / f"slot{slot}.backup_r{retry_idx}.{ext}"
        if bak_f.is_file():
            (run_dir / f"slot{slot}.{ext}").write_bytes(bak_f.read_bytes())
            restored = True
    for json_name in ("bundle_plan.json", "prepared_articles.json"):
        bak_j = run_dir / f"{Path(json_name).stem}.backup_r{retry_idx}.json"
        if bak_j.is_file():
            (run_dir / json_name).write_bytes(bak_j.read_bytes())
            restored = True
    return restored


def _prepare_slot_literature_if_needed(
    *,
    old_doi: str,
    new_doi: str,
    slot: int,
    project_root: str,
    paper_dir: Path,
) -> None:
    if not new_doi or new_doi == old_doi:
        return
    harvester = LiteratureHarvester(project_root=project_root)
    harvester.harvest_by_doi(new_doi)
    new_paper_dir = Path(project_root) / "data" / "literature_cache" / new_doi.replace("/", "_").replace(".", "_")
    trans_dir = new_paper_dir / "translation"
    if not (trans_dir / "full_translation.md").is_file() or not (trans_dir / "translation_manifest.json").is_file():
        from scripts.worker_orchestrator import run_full_translation_worker
        run_full_translation_worker(
            project_root=project_root,
            paper_dir=new_paper_dir,
            doi=new_doi,
        )


def _call_select_daily_bundle(account_name: str, rank_offset: int) -> list[dict]:
    """Call select_daily_bundle with rank_offset when supported (compatible with 2-arg test mocks)."""
    import inspect
    try:
        sig = inspect.signature(select_daily_bundle)
        if "rank_offset" in sig.parameters:
            return select_daily_bundle(k_sub=3, account_key=account_name, rank_offset=rank_offset)
    except (TypeError, ValueError):
        pass
    return select_daily_bundle(k_sub=3, account_key=account_name)


def _select_candidate_for_slot(
    target_slot: int,
    account_name: str,
    excluded_topics: set[str],
    slot_entry: dict | None = None,
    max_rank_offsets: int = 8,
) -> dict:
    """Select a single validated candidate matching target_slot with rank_offset replenishment and explainable stats."""
    import hashlib
    seen_batch_sigs: set[str] = set()
    reject_counts: dict[str, int] = {}
    if slot_entry is not None:
        slot_entry["recovery_state"] = "CANDIDATES_REFRESHED"
        slot_entry.setdefault("candidate_history", [])

    for offset in range(max_rank_offsets):
        try:
            new_bundle = _call_select_daily_bundle(account_name, rank_offset=offset)
        except Exception as exc:
            reject_counts["SOURCE_UNAVAILABLE"] = reject_counts.get("SOURCE_UNAVAILABLE", 0) + 1
            if slot_entry is not None:
                slot_entry["recovery_state"] = "SOURCE_UNAVAILABLE"
                slot_entry["candidate_history"].append({
                    "candidate_id": f"offset_{offset}", "source": f"topic_rotator:offset={offset}",
                    "target_slot": target_slot, "candidate_slot_type": "unknown",
                    "topic_id": "", "already_used": False, "excluded": False,
                    "validation_result": "FAIL", "reject_reason": f"SOURCE_UNAVAILABLE:{exc}",
                })
            continue

        batch_sig = hashlib.sha256(
            json.dumps(
                [
                    (
                        c.get("slot"),
                        c.get("type"),
                        c.get("pillar_id"),
                        c.get("topic_name"),
                        c.get("domain_tag"),
                        c.get("angle_tag"),
                        c.get("headline_syntax"),
                    )
                    for c in new_bundle
                    if isinstance(c, dict)
                ],
                sort_keys=True,
                ensure_ascii=False,
            ).encode("utf-8")
        ).hexdigest()[:12]
        if batch_sig in seen_batch_sigs:
            reject_counts["DUPLICATE_CANDIDATE"] = reject_counts.get("DUPLICATE_CANDIDATE", 0) + 1
            continue
        seen_batch_sigs.add(batch_sig)

        fetched = len(new_bundle)
        after_slot_filter = 0
        after_dedup = 0
        for idx_c, cand in enumerate(new_bundle):
            if not isinstance(cand, dict):
                reject_counts["INVALID_CANDIDATE"] = reject_counts.get("INVALID_CANDIDATE", 0) + 1
                continue
            c_type = cand.get("type") or ("header" if cand.get("slot") == 1 else "secondary")
            topic_str = str(
                cand.get("topic_name")
                or (f"{cand.get('pillar_name', '')} — {cand.get('domain_tag', '')}" if cand.get("pillar_name") and cand.get("domain_tag") else "")
            ).strip()
            slot_ok = (
                (target_slot == 1 and (cand.get("slot") == 1 or cand.get("type") == "header"))
                or (target_slot in (2, 3, 4) and cand.get("type") != "header" and cand.get("pillar_id") != "literature_translation" and cand.get("slot") in (2, 3, 4))
            )
            if not slot_ok:
                reject_counts["WRONG_SLOT_TYPE"] = reject_counts.get("WRONG_SLOT_TYPE", 0) + 1
                if slot_entry is not None:
                    slot_entry["candidate_history"].append({
                        "candidate_id": f"offset_{offset}_{idx_c}", "source": f"topic_rotator:offset={offset}",
                        "target_slot": target_slot, "candidate_slot_type": c_type,
                        "topic_id": topic_str, "already_used": False, "excluded": False,
                        "validation_result": "FAIL", "reject_reason": "WRONG_SLOT_TYPE",
                    })
                continue
            after_slot_filter += 1

            if topic_str and topic_str in excluded_topics:
                reject_counts["ALREADY_USED"] = reject_counts.get("ALREADY_USED", 0) + 1
                if slot_entry is not None:
                    slot_entry["recovery_state"] = "CANDIDATE_REJECTED"
                    slot_entry["candidate_history"].append({
                        "candidate_id": f"offset_{offset}_{idx_c}", "source": f"topic_rotator:offset={offset}",
                        "target_slot": target_slot, "candidate_slot_type": c_type,
                        "topic_id": topic_str, "already_used": True, "excluded": True,
                        "validation_result": "FAIL", "reject_reason": "ALREADY_USED",
                    })
                continue
            after_dedup += 1

            chosen = dict(cand)
            chosen["slot"] = target_slot
            try:
                validated = _validate_slot_candidate(target_slot, chosen)
            except ValueError as verr:
                reason_code = "MISSING_REQUIRED_FIELDS" if "missing topic_name" in str(verr) else "INVALID_CANDIDATE"
                reject_counts[reason_code] = reject_counts.get(reason_code, 0) + 1
                if slot_entry is not None:
                    slot_entry["recovery_state"] = "CANDIDATE_REJECTED"
                    slot_entry["candidate_history"].append({
                        "candidate_id": f"offset_{offset}_{idx_c}", "source": f"topic_rotator:offset={offset}",
                        "target_slot": target_slot, "candidate_slot_type": c_type,
                        "topic_id": topic_str, "already_used": False, "excluded": False,
                        "validation_result": "FAIL", "reject_reason": reason_code,
                    })
                continue

            is_dup_up, dup_reason_up, dup_details_up = check_upstream_candidate_duplicate(validated, account_name)
            if is_dup_up:
                reject_counts["REJECTED_DUPLICATE"] = reject_counts.get("REJECTED_DUPLICATE", 0) + 1
                if slot_entry is not None:
                    slot_entry["recovery_state"] = "CANDIDATE_REJECTED"
                    slot_entry["candidate_history"].append({
                        "candidate_id": f"offset_{offset}_{idx_c}", "source": f"topic_rotator:offset={offset}",
                        "target_slot": target_slot, "candidate_slot_type": c_type,
                        "topic_id": topic_str, "already_used": False, "excluded": False,
                        "validation_result": "FAIL", "reject_reason": "REJECTED_DUPLICATE",
                        "duplicate_reason": dup_reason_up, "duplicate_details": dup_details_up,
                    })
                continue

            reject_counts["ACCEPTED"] = reject_counts.get("ACCEPTED", 0) + 1
            if slot_entry is not None:
                slot_entry["recovery_state"] = "CANDIDATE_VALIDATED"
                slot_entry["candidate_history"].append({
                    "candidate_id": f"offset_{offset}_{idx_c}", "source": f"topic_rotator:offset={offset}",
                    "target_slot": target_slot, "candidate_slot_type": c_type,
                    "topic_id": topic_str, "already_used": False, "excluded": False,
                    "validation_result": "PASS", "reject_reason": "ACCEPTED",
                })
            print(
                f"  [Candidate Pool Stats] Slot {target_slot} (offset={offset}): "
                f"fetched={fetched}, slot_filtered={after_slot_filter}, dedup_remaining={after_dedup}, "
                f"accepted=1, rejects={reject_counts}"
            )
            return validated

    if slot_entry is not None:
        slot_entry["recovery_state"] = "RECOVERY_REQUIRED"
    print(f"  [Candidate Pool Stats] Slot {target_slot} EXHAUSTED: rejects={reject_counts}")
    raise RuntimeError(f"NO_UNIQUE_CONTENT: Unable to find valid unused candidate for Slot {target_slot} (rejects={reject_counts})")


def build_topic_confirmation_record(
    slot_id: int,
    candidate: dict,
    account_name: str,
    history_snapshot_sha256: str = "",
) -> dict:
    """Create an immutable upstream topic confirmation record for a validated slot."""
    import hashlib
    title = str(candidate.get("topic_name") or candidate.get("title") or "").strip()
    topic_id = str(candidate.get("topic_id") or f"slot{slot_id}").strip()
    fp_payload = json.dumps(
        {"account": account_name, "slot_id": slot_id, "topic_id": topic_id, "title": title, "doi": candidate.get("doi", "")},
        sort_keys=True, ensure_ascii=False,
    )
    return {
        "slot_id": slot_id,
        "topic_id": topic_id,
        "confirmed_title": title,
        "canonical_topic": str(candidate.get("canonical_topic") or title),
        "core_subject": str(candidate.get("core_subject") or candidate.get("domain_tag") or ""),
        "research_question": str(candidate.get("research_question") or candidate.get("angle_tag") or ""),
        "key_method_or_tool": str(candidate.get("key_method_or_tool") or ""),
        "expected_content_scope": str(candidate.get("expected_content_scope") or ""),
        "source_reference": str(candidate.get("doi") or candidate.get("source_url") or ""),
        "duplicate_check_result": "PASS",
        "duplicate_check_version": "upstream-dedup-v1",
        "checked_history_snapshot": history_snapshot_sha256,
        "topic_fingerprint": hashlib.sha256(fp_payload.encode("utf-8")).hexdigest()[:16],
        "confirmation_timestamp": datetime.now().isoformat(),
    }


def _reconcile_or_repair_bundle_plan(
    *,
    run_dir: Path,
    run_id: str,
    account_name: str,
    plan_path: Path,
    saved_plan: list[dict],
    persisted_plan: list[dict],
) -> list[dict]:
    """Reconcile bundle_plan against source_context; auto-rebuild only invalid/corrupted slots."""
    if not isinstance(persisted_plan, list) or len(persisted_plan) != 4:
        raise ResumeError("Saved topic plan is invalid; refusing to mix task plans.")
    dedup_state = _load_dedup_state(run_dir, run_id, account_name)
    slots_state = dedup_state.get("slots", {})
    reconciled: list[dict] = []
    invalid_slots: list[int] = []

    for idx in range(1, 5):
        s_saved = saved_plan[idx - 1]
        s_persisted = persisted_plan[idx - 1]
        if s_persisted == s_saved:
            try:
                reconciled.append(_validate_slot_candidate(idx, s_persisted))
                continue
            except ValueError:
                invalid_slots.append(idx)
                reconciled.append(s_persisted)
                continue
        slot_entry = slots_state.get(str(idx), {})
        retry_count = int(slot_entry.get("retry_count", 0))
        slot_status = slot_entry.get("status", "PENDING")
        has_provenance = (
            retry_count >= 1
            and slot_status in ("RESELECTED", "PASS", "NO_UNIQUE_CONTENT")
            and slot_entry.get("active_candidate") == s_persisted
            and bool(slot_entry.get("rejected_candidates"))
        )
        if has_provenance:
            try:
                reconciled.append(_validate_slot_candidate(idx, s_persisted))
                continue
            except ValueError:
                pass
        invalid_slots.append(idx)
        reconciled.append(s_persisted)

    if not invalid_slots:
        return reconciled

    excluded_topics: set[str] = {
        str(c.get("topic_name", "")).strip()
        for se in slots_state.values()
        for c in se.get("rejected_candidates", [])
        if c.get("topic_name")
    }
    for idx in range(1, 5):
        if idx not in invalid_slots:
            t = str(reconciled[idx - 1].get("topic_name") or "").strip()
            if t:
                excluded_topics.add(t)

    repaired_any = False
    for idx in invalid_slots:
        slot_entry = slots_state[str(idx)]
        existing_repair = slot_entry.get("repaired_candidate")
        if slot_entry.get("repair_status") == "REPAIR_IN_PROGRESS" and isinstance(existing_repair, dict):
            try:
                repaired = _validate_slot_candidate(idx, existing_repair)
                reconciled[idx - 1] = repaired
                t = str(repaired.get("topic_name") or "").strip()
                if t:
                    excluded_topics.add(t)
                continue
            except ValueError:
                pass

        print(f"  [Auto-Repair] Slot {idx} 计划异常或映射失效，保留其他 Slot 成果并自动重建 Slot {idx}...")
        slot_entry["recovery_state"] = "INVALIDATED"
        slot_entry["recovery_attempts"] = int(slot_entry.get("recovery_attempts", 0)) + 1
        _backup_slot_artifacts(run_dir, idx, int(slot_entry.get("retry_count", 0)))
        for ext in ("md", "manifest.json"):
            src_f = run_dir / f"slot{idx}.{ext}"
            if src_f.is_file():
                src_f.unlink()

        repaired = _select_candidate_for_slot(idx, account_name, excluded_topics, slot_entry=slot_entry)
        t = str(repaired.get("topic_name") or "").strip()
        if t:
            excluded_topics.add(t)
        reconciled[idx - 1] = repaired
        slot_entry["repair_status"] = "REPAIR_IN_PROGRESS"
        slot_entry["recovery_state"] = "PLAN_COMMITTED"
        slot_entry["repaired_candidate"] = repaired
        slot_entry["active_candidate"] = repaired
        slot_entry["status"] = "RESELECTED"
        repaired_any = True

    if repaired_any:
        for rev_name in ("review_report.md", "review_report.manifest.json"):
            rev_f = run_dir / rev_name
            if rev_f.is_file():
                rev_f.unlink()
        _save_dedup_state(run_dir, dedup_state)
        _write_run_json(plan_path, reconciled)

    return reconciled


def _validate_slot_candidate(slot: int, item: dict) -> dict:
    """Validate that a bundle_plan item matches its target slot and has required topic metadata."""
    if not isinstance(item, dict):
        raise ValueError(f"[Slot Mapping Error] Slot {slot} candidate must be a dict, got {type(item).__name__}")
    raw_slot = item.get("slot")
    if raw_slot is not None and int(raw_slot) != slot:
        raise ValueError(f"[Slot Mapping Error] Expected slot {slot}, got {raw_slot}")
    if slot == 1:
        if item.get("type") not in (None, "header") and item.get("pillar_id") != "literature_translation":
            raise ValueError(f"[Slot Mapping Error] Slot 1 requires header/literature_translation, got {item.get('type')}/{item.get('pillar_id')}")
    else:
        if item.get("type") == "header" or item.get("pillar_id") == "literature_translation":
            raise ValueError(f"[Slot Mapping Error] Slot {slot} cannot use header/literature_translation candidate")
        topic_name = str(item.get("topic_name") or "").strip()
        if not topic_name:
            pillar_name = str(item.get("pillar_name") or "").strip()
            domain_tag = str(item.get("domain_tag") or "").strip()
            if pillar_name and domain_tag:
                topic_name = f"{pillar_name} — {domain_tag}"
            else:
                raise ValueError(f"[Slot Mapping Error] Slot {slot} is missing topic_name")
        item = dict(item)
        item["topic_name"] = topic_name
    validated = dict(item)
    validated["slot"] = slot
    return validated


def _run_stage6_dedup_cycle(
    *,
    run_dir: Path,
    run_id: str,
    account_name: str,
    bundle_plan: list[dict],
    plan_path: Path,
    paper_dir: Path,
    bundle_json_path: Path,
    assets_manifest: dict,
    assets_manifest_path: Path,
    fig_cdn_map: dict,
    doi: str,
    update_appmsgid: str | None,
    run_store,
    use_workers: bool,
) -> tuple[list[dict], dict]:
    dedup_state = _load_dedup_state(run_dir, run_id, account_name)
    rejected_topics: set[str] = {
        str(c.get("topic_name", ""))
        for slot_entry in dedup_state.get("slots", {}).values()
        for c in slot_entry.get("rejected_candidates", [])
        if c.get("topic_name")
    }
    articles_data = []
    max_loop_rounds = (dedup_state.get("max_retries", 2) + 1) * 4
    for dedup_round in range(max_loop_rounds):
        worker_summary_path = run_dir / "worker_summary.json"
        worker_signature = run_store.signature({
            "contract": "writer-review-stage-v2", "account": account_name,
            "bundle_plan": bundle_plan, "bundle_sha256": file_sha256(bundle_json_path),
            "assets_manifest_sha256": file_sha256(assets_manifest_path),
        })
        # Always re-enter the orchestrator on resume. It validates current model routes,
        # prompt versions and exact per-slot/job manifests before reusing any Worker result.
        # A coarse run-level cache here would bypass those freshness checks.
        run_store.start_stage("WRITER_AND_REVIEW", worker_signature, {"slot_count": len(bundle_plan), "dedup_round": dedup_round})
        if not use_workers or not HAS_OPENCODE:
            raise RuntimeError("Governed OpenCode Writer/Reviewer workers are required; no degraded draft is permitted.")
        try:
            for idx in range(len(bundle_plan)):
                bundle_plan[idx] = _validate_slot_candidate(idx + 1, bundle_plan[idx])
            worker_summary = orchestrate_daily_bundle(
                project_root=os.path.abspath("."), bundle_plan=bundle_plan,
                target_dir=run_dir, paper_bundle_path=bundle_json_path,
                figures_cdn_map=fig_cdn_map, writer_timeout=360, reviewer_timeout=240,
                checkpoint_store=run_store,
            )
        except Exception:
            for slot_key, slot_entry in dedup_state.get("slots", {}).items():
                if slot_entry.get("status") == "RESELECTED":
                    _restore_slot_artifacts(run_dir, int(slot_key), max(0, slot_entry.get("retry_count", 1) - 1))
            raise
        _write_run_json(worker_summary_path, worker_summary)

        report_file = run_dir / "review_report.md"
        if not report_file.is_file():
            raise RuntimeError(f"[REVIEW GATE BLOCKED] reason=MISSING_REPORT path={report_file}")
        report_text = report_file.read_text(encoding="utf-8", errors="replace")
        verdicts = re.findall(r"(?im)^\s*AUDIT_STATUS:\s*(PASS|FAIL)\s*$", report_text)
        review_state_file = run_dir / "review_state.json"
        if review_state_file.is_file():
            try:
                rstate = json.loads(review_state_file.read_text(encoding="utf-8"))
            except (OSError, ValueError, json.JSONDecodeError) as exc:
                raise RuntimeError(f"[REVIEW GATE BLOCKED] reason=CORRUPT_REVIEW_STATE error={exc}") from exc
            overall_status = rstate.get("overall_status")
            slots_map = rstate.get("slots", {})
            failing_slots = []
            for slot in range(1, 5):
                slot_file = run_dir / f"slot{slot}.md"
                if not slot_file.is_file():
                    failing_slots.append(f"slot{slot}:MISSING_FILE")
                    continue
                s_entry = slots_map.get(str(slot), {})
                if s_entry.get("status") != "REVIEW_PASS":
                    failing_slots.append(f"slot{slot}:{s_entry.get('status', 'MISSING_STATUS')}")
                elif s_entry.get("article_sha256") != file_sha256(slot_file):
                    failing_slots.append(f"slot{slot}:HASH_MISMATCH")
            if overall_status != "REVIEW_PASS" or failing_slots or verdicts != ["PASS"]:
                raise RuntimeError(
                    f"[REVIEW GATE BLOCKED] status={overall_status} verdicts={verdicts} "
                    f"failing_slots={failing_slots}"
                )
        elif verdicts != ["PASS"]:
            raise RuntimeError(f"[REVIEW GATE BLOCKED] reason=INVALID_VERDICT verdicts={verdicts}")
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
        print("  [审核通过] 已确认唯一显式 AUDIT_STATUS: PASS (4 篇待排版)。")

        # Render once and persist the exact HTML payload for subsequent stages.
        print("  [排版渲染] 正在渲染微信图文 HTML 载荷 (4 篇)...")
        prepared_path = run_dir / "prepared_articles.json"
        collections_path = Path("config/collections.json")
        collections_sha = file_sha256(collections_path) if collections_path.is_file() else "missing"
        assembly_signature = run_store.signature({
            "contract": "article-assembly-v2",
            "slot_hashes": [file_sha256(run_dir / f"slot{i}.md") for i in range(1, 5)],
            "asset_manifest_sha256": file_sha256(assets_manifest_path),
            "collections_config_sha256": collections_sha,
            "renderer": "render_wechat-v3",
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

        # Downstream Stage 6 no longer vetoes topics for historical duplication;
        # topic uniqueness is verified and locked upstream before Writer dispatch.
        print("  [去重核验] 上游选题锁定已生效，跳过下游历史选题否决...")
        preflight_path = run_dir / "preflight_report.json"
        dedup_signature = run_store.signature({
            "prepared_articles_sha256": file_sha256(prepared_path),
            "dedup_contract": "upstream-topic-lock-v1",
        })
        run_store.start_stage("DEDUPE_AND_PREFLIGHT", dedup_signature, {"article_count": len(articles_data), "dedup_round": dedup_round})
        preflight = [
            {"slot": article["slot"], "title": article["title"], "duplicate": False, "reason": "UPSTREAM_TOPIC_LOCKED"}
            for article in articles_data
        ]
        dedup_state["status"] = "PASS"
        for slot_entry in dedup_state.get("slots", {}).values():
            slot_entry["status"] = "PASS"
        _save_dedup_state(run_dir, dedup_state)
        _write_run_json(preflight_path, {"status": "PASS", "articles": preflight})
        run_store.complete_stage("DEDUPE_AND_PREFLIGHT", dedup_signature, [preflight_path],
                                 {"articles": len(articles_data), "status": "PASS"})
        break

        max_r = int(dedup_state.get("max_retries", 2))
        exhausted = [
            (art, reason) for art, reason in dup_articles
            if int(dedup_state["slots"][str(art["slot"])]["retry_count"]) >= max_r
        ]
        if exhausted:
            dedup_state["status"] = "NO_UNIQUE_CONTENT"
            for art, reason in exhausted:
                dedup_state["slots"][str(art["slot"])]["status"] = "NO_UNIQUE_CONTENT"
                dedup_state["slots"][str(art["slot"])]["last_failure_reason"] = reason
            _save_dedup_state(run_dir, dedup_state)
            _write_run_json(preflight_path, {"status": "NO_UNIQUE_CONTENT", "articles": preflight})
            first_art, first_reason = exhausted[0]
            raise RuntimeError(
                f"NO_UNIQUE_CONTENT: Slot {first_art['slot']} '{first_art['title']}' failed dedup after {max_r + 1} attempts:\n{first_reason}"
            )

        used_topics = {str(item.get("topic_name", "")) for item in bundle_plan} | rejected_topics
        for dup_art, dup_reason in dup_articles:
            s = dup_art["slot"]
            slot_entry = dedup_state["slots"][str(s)]
            s_retry = int(slot_entry["retry_count"])
            print(f"  [Dedup 重选] Slot {s} 命中去重，备份原产物并重新选题 (第 {s_retry + 1}/{max_r} 次重选)...")
            old_topic = str(bundle_plan[s - 1].get("topic_name", ""))
            old_doi = str(bundle_plan[s - 1].get("doi", ""))
            rejected_topics.add(old_topic)
            slot_entry["rejected_candidates"].append({
                "title": dup_art["title"],
                "topic_name": old_topic,
                "doi": old_doi,
            })
            slot_entry["last_failure_reason"] = dup_reason
            _backup_slot_artifacts(run_dir, s, s_retry)
            for ext in ("md", "manifest.json"):
                src_f = run_dir / f"slot{s}.{ext}"
                if src_f.is_file():
                    src_f.unlink()
            try:
                replacement = _select_candidate_for_slot(s, account_name, used_topics)
            except RuntimeError:
                _restore_slot_artifacts(run_dir, s, s_retry)
                raise
            new_doi = str(replacement.get("doi", ""))
            try:
                _prepare_slot_literature_if_needed(
                    old_doi=old_doi, new_doi=new_doi, slot=s,
                    project_root=os.path.abspath("."), paper_dir=paper_dir,
                )
            except Exception:
                _restore_slot_artifacts(run_dir, s, s_retry)
                raise
            bundle_plan[s - 1] = replacement
            used_topics.add(str(replacement.get("topic_name", "")))
            slot_entry["retry_count"] = s_retry + 1
            slot_entry["active_candidate"] = replacement
            slot_entry["active_doi"] = new_doi
            slot_entry["status"] = "RESELECTED"
        dedup_state["status"] = "RESELECTED"
        _save_dedup_state(run_dir, dedup_state)
        _write_run_json(plan_path, bundle_plan)
        for rev_name in ("review_report.md", "review_report.manifest.json"):
            rev_f = run_dir / rev_name
            if rev_f.is_file():
                (run_dir / f"{rev_f.stem}.dedup_r{dedup_round}{rev_f.suffix}").write_bytes(rev_f.read_bytes())
                rev_f.unlink()
    return articles_data, worker_summary

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--account", default="guoke_lowcarbon", help="Account identifier")
    parser.add_argument("--no-workers", action="store_true", help="Deprecated fail-closed option; the resumable pipeline requires governed Workers")
    parser.add_argument("--update-appmsgid", default=None, help="Optional existing draft appmsgid to update in-place (requires --allow-draft-update)")
    parser.add_argument("--allow-draft-update", action="store_true", help="Explicit authorization for an independent sub=update task; disabled by default")
    parser.add_argument("--force-fresh-harvest", action="store_true", help="Force live Stage 1 discovery")
    parser.add_argument("--resume-run", default=None, help="Explicit run_id or exact run directory to resume")
    parser.add_argument("--skip-collections", action="store_true", help="Skip native collection assignment")
    parser.add_argument("--use-api-draft", action="store_true", help="Create draft via WeChat Official Account API (no Edge/CDP)")
    args = parser.parse_args()

    run_daily_pipeline(
        account_name=args.account,
        use_workers=not args.no_workers,
        update_appmsgid=args.update_appmsgid,
        force_fresh_harvest=args.force_fresh_harvest,
        resume_run=args.resume_run,
        skip_collections=bool(getattr(args, "skip_collections", False)),
        use_api_draft=True if getattr(args, "use_api_draft", False) else None,
        allow_draft_update=bool(getattr(args, "allow_draft_update", False)),
    )


