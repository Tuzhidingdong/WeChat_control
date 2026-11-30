import json
from pathlib import Path
from scripts.worker_orchestrator import HAS_OPENCODE, _load_runtime_model_routes, run_full_translation_worker
from scripts.run_daily_draft import load_account_pipeline_features

root = Path.cwd().resolve()
matches = list(root.glob("data/literature_cache/10_1002_adfm_79939/pdf_extracted_v*/full_paper_bundle.json"))
if len(matches) != 1:
    raise SystemExit(f"Expected exactly one existing PDF bundle, found {len(matches)}: {matches}")
if not HAS_OPENCODE:
    raise SystemExit("OpenCode CLI unavailable; do not substitute another translation path.")

bundle_path = matches[0]
features = load_account_pipeline_features(
    "guoke_lowcarbon",
    config_path=root / "config" / "pipeline_features.json",
)
snapshot, _policy, routes = _load_runtime_model_routes(str(root))
result = run_full_translation_worker(
    project_root=str(root),
    paper_bundle_path=bundle_path,
    translator_candidates=routes["translator"],
    reviewer_candidates=routes["reviewer"],
    catalog_source=snapshot.source,
    context_translation_enabled=features["context_translation_enabled"],
)
summary = {
    key: result.get(key)
    for key in ("success", "reused_cache", "status", "error", "figure_captions_path",
                "manifest_path", "review_path", "caption_chunks", "model", "job_id")
}
print(json.dumps(summary, ensure_ascii=False, indent=2))
raise SystemExit(0 if result.get("success") else 3)
