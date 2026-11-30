"""One-off manual assembly + draft-save driver for issue #24 user directive.

This is a NEW diagnostic file. It does not modify any product code, test,
assertion, BAT, config or dependency. It reuses the existing project renderer
and the existing build_multi_article_draft adapter directly, bypassing only the
orchestration-layer reviewer gate as explicitly authorized in issue #24 comment
7295530807. No REVIEW_PASS / PASS provenance is forged; the historical FAIL
report is left untouched and the bypass is recorded in
manual_revision_and_review_bypass_record.json.

Usage:
  python -X utf8 evidence3/manual_assemble_and_save_draft.py --dry-run
  python -X utf8 evidence3/manual_assemble_and_save_draft.py --save
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.multi_draft_builder import build_multi_article_draft  # noqa: E402
from scripts.render_wechat import render  # noqa: E402
from scripts.run_daily_draft import (  # noqa: E402
    extract_collection_pillar_id,
    extract_meta_from_markdown,
)
from scripts.literature_typesetter import count_chinese_chars  # noqa: E402

ACCOUNT = "research_subscription"
RUN_DIR = ROOT / "data" / "daily_runs" / "2026-11-30" / ACCOUNT / "20261130T214221-223fa2a1"
EVIDENCE = ROOT / "evidence3"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def build_articles() -> list[dict]:
    plan = load_json(RUN_DIR / "bundle_plan.json")
    assets = load_json(RUN_DIR / "uploaded_assets_manifest.json")
    articles: list[dict] = []
    for slot in range(1, 5):
        slot_file = RUN_DIR / f"slot{slot}.md"
        markdown = slot_file.read_text(encoding="utf-8")
        item = plan[slot - 1]
        title, digest, body_md = extract_meta_from_markdown(
            markdown, item.get("topic_name", f"Slot {slot}")
        )
        pillar_id = extract_collection_pillar_id(
            markdown, item.get("collection_pillar_id")
        )
        html_body = render(
            body_md,
            metadata={"account_key": ACCOUNT, "pillar_id": pillar_id},
        )
        cover = assets["covers"][f"slot{slot}"]
        tags = {
            "domain_tag": item.get("domain_tag", ""),
            "angle_tag": item.get("angle_tag", ""),
            "headline_syntax": item.get("headline_syntax", ""),
            "sentiment_archetype": item.get("sentiment_archetype", ""),
        }
        article = {
            "slot": slot,
            "type": "header" if slot == 1 else "secondary",
            "pillar_id": pillar_id,
            "taxonomy_pillar_id": (
                "literature_translation" if slot == 1 else item.get("pillar_id", pillar_id)
            ),
            "topic_name": item.get("topic_name", ""),
            "micro_tags": tags,
            "title": title,
            "digest": digest,
            "doi": "10.1002/aenm.71872" if slot == 1 else "",
            "md_body": markdown,
            "raw_markdown": markdown,
            "bundle_path": str(RUN_DIR / "bundle.json") if slot == 1 else "",
            "html_body": html_body,
            "file_id": cover["file_id"],
            "cdn_url": cover["cdn_url"],
            "cover_name": cover["cover_name"],
            "strict_zero_reuse": True,
            # Explicit, honest audit bypass markers (do NOT forge PASS).
            "review_skipped_by_user_directive": True,
            "user_authorized_review_bypass": True,
            "historical_reviewer_status": "FAIL",
            "historical_reviewer_report_sha256": (
                "4462781F223454777FA4EF6951CD7A12AD3206275ADD0597C2144D619B2A9DEE"
            ),
            "audit_status": "NOT_RUN_BY_USER_DIRECTIVE",
            "review_pass_forged": False,
        }
        articles.append(article)
    return articles


def preflight(articles: list[dict]) -> dict:
    checks = {
        "article_count": len(articles),
        "titles": [a["title"] for a in articles],
        "chinese_chars": [count_chinese_chars(a["html_body"]) for a in articles],
        "in_article_figures": [
            len(re.findall(r'<img[^>]+src=["\'](https?://[^"\']+)["\']', a["html_body"]))
            for a in articles
        ],
        "all_covers_explicit": all(a.get("file_id") and a.get("cdn_url") for a in articles),
        "cover_names": [a["cover_name"] for a in articles],
        "pillar_ids": [a["pillar_id"] for a in articles],
        "no_forged_pass": all(a["review_pass_forged"] is False for a in articles),
        "slot1_chars_ok": count_chinese_chars(articles[0]["html_body"]) >= 1500,
        "slot1_figures_ok": len(
            re.findall(r'<img[^>]+src=["\'](https?://[^"\']+)["\']', articles[0]["html_body"])
        ) >= 2,
        "slots2to4_chars_ok": all(
            count_chinese_chars(a["html_body"]) >= 1000 for a in articles[1:]
        ),
    }
    checks["pass"] = (
        checks["article_count"] == 4
        and checks["all_covers_explicit"]
        and checks["no_forged_pass"]
        and checks["slot1_chars_ok"]
        and checks["slot1_figures_ok"]
        and checks["slots2to4_chars_ok"]
    )
    return checks


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--save", action="store_true")
    args = parser.parse_args()
    if not (args.dry_run or args.save):
        parser.error("choose --dry-run or --save")

    articles = build_articles()
    checks = preflight(articles)
    write_json(EVIDENCE / "manual_prepared_articles.json", articles)
    write_json(EVIDENCE / "manual_assembly_preflight.json", checks)
    print("[ASSEMBLY] preflight =", json.dumps(checks, ensure_ascii=False, indent=2))
    if not checks["pass"]:
        print("[ASSEMBLY] BLOCKED: preflight failed; no draft save attempted.")
        return 2
    if args.dry_run:
        print("[ASSEMBLY] DRY-RUN complete; no draft save attempted.")
        return 0

    print("[SAVE] Calling existing build_multi_article_draft adapter (sub=create, isnew=1)...")
    result = build_multi_article_draft(
        ACCOUNT,
        articles,
        update_appmsgid=None,
        skip_collections=False,
        use_api_draft=False,
        allow_update=False,
    )
    write_json(EVIDENCE / "manual_delivery_result.json", result)
    print("[SAVE] result =", json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
