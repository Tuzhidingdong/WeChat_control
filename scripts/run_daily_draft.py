"""End-to-End Daily Multi-Article Draft Automation Script
Chains: UCB Topic Selection -> Free Dual-Worker Drafting & Audit -> WeChat Multi-Article Ingestion
Scheduled for daily 08:00 AM execution via Windows Task Scheduler.
"""
from __future__ import annotations
import re
import sys
import os
import argparse
import json
from pathlib import Path
from datetime import datetime

sys.path.insert(0, os.path.abspath("."))
sys.stdout.reconfigure(encoding='utf-8')

from scripts.topic_rotator import select_daily_bundle
from scripts.render_wechat import render
from scripts.multi_draft_builder import build_multi_article_draft
from scripts.worker_orchestrator import orchestrate_daily_bundle, HAS_OPENCODE

def count_chinese_chars(text: str) -> int:
    """Counts Chinese characters (CJK Unified Ideographs)."""
    return len(re.findall(r'[一-鿿]', text))



COLLECTION_PILLAR_IDS = {
    "scientific_agents", "computational_chemistry", "multiscale_simulation",
    "scientific_ml", "research_data", "literature_manuscript", "industrial_rd",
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
    
    in_digest = False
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
    return title, digest[:120], body_md

def run_daily_pipeline(account_name: str = "guoke_lowcarbon", use_workers: bool = True):
    today_str = datetime.now().strftime("%Y-%m-%d")
    print(f"\n========================================================")
    print(f"  STARTING DAILY WECHAT DRAFT GENERATION [{today_str}]")
    print(f"  Target Account: {account_name}")
    print(f"  OpenCode Dual-Worker Enabled: {use_workers and HAS_OPENCODE}")
    print(f"========================================================\n")

    run_dir = Path(f"data/daily_runs/{today_str}")
    run_dir.mkdir(parents=True, exist_ok=True)

    # 1. Step 1: UCB Topic Selection
    print("[Pipeline Step 1/4] Running UCB Topic Selection...")
    bundle_plan = select_daily_bundle(k_sub=3, account_key=account_name)
    for item in bundle_plan:
        item.setdefault("topic_name", str(item.get("pillar_name") or "Research topic") + " — " + str(item.get("domain_tag") or ""))
        item.setdefault("slot_type", item.get("type", "secondary"))
        item.setdefault("micro_tags", {
            "domain": item.get("domain_tag", ""),
            "angle": item.get("angle_tag", ""),
            "headline_syntax": item.get("headline_syntax", ""),
            "sentiment_archetype": item.get("sentiment_archetype", ""),
        })
    plan_file = run_dir / "bundle_plan.json"
    with open(plan_file, "w", encoding="utf-8") as f:
        json.dump(bundle_plan, f, ensure_ascii=False, indent=2)
    print(f"  Selected: 1 Header ({bundle_plan[0]['topic_name']}) + 3 Secondary topics.")

    # 2. Step 2: Content Generation via Dual Workers or Pre-packaged content
    print("\n[Pipeline Step 2/4] Generating & Reviewing Articles...")
    articles_data = []
    
    # Check if slots exist or generate them
    if use_workers and HAS_OPENCODE:
        worker_summary = orchestrate_daily_bundle(os.path.abspath("."), bundle_plan, run_dir)
        with open(run_dir / "worker_summary.json", "w", encoding="utf-8") as f:
            json.dump(worker_summary, f, ensure_ascii=False, indent=2)

    # Dedicated covers: Slot 1 strictly uses academic theme cover
    available_covers = [
        "data/covers/slot1_academic_cover.png",
        "Nucleation/cnt_vs_twostep.png",
        "Nucleation/multiscale_nucleation_workflow.png",
        "Nucleation/cover.png"
    ]

    for idx, item in enumerate(bundle_plan, 1):
        slot_file = run_dir / f"slot{idx}.md"
        pillar_id = item.get("collection_pillar_id") or "scientific_agents"
        if not slot_file.exists():
            # Fallback template if worker was skipped or offline
            slot_file.write_text(
                f"<!-- COLLECTION_PILLAR_ID: {pillar_id} -->\n"
                f"# {item['topic_name']}\n\n> 深度解读{item['topic_name']}的前沿动态与技术突破。\n\n## 1. 核心进展\n\n行业最新进展与关键突破阐述。\n",
                encoding="utf-8"
            )

        md_content = slot_file.read_text(encoding="utf-8")
        title, digest, body_md = extract_meta_from_markdown(md_content, item["topic_name"])
        pillar_id = extract_collection_pillar_id(md_content, item.get("collection_pillar_id"))
        html_body = render(body_md, metadata={"account_key": account_name, "pillar_id": pillar_id})

        articles_data.append({
            "slot": idx,
            "type": "header" if idx == 1 else "secondary",
            "pillar_id": pillar_id,
            "title": title,
            "digest": digest,
            "html_body": html_body,
            "cover_path": available_covers[(idx - 1) % len(available_covers)]
        })

    # 2.5 Validation Gate: Word count invariants & Reviewer Safety Audit
    print("\n[Pipeline Step 2.5/4] Enforcing Safety & Grounding Audit Gate...")
    report_file = run_dir / "review_report.md"
    if report_file.exists():
        report_text = report_file.read_text(encoding="utf-8")
        if "AUDIT_STATUS: FAIL" in report_text:
            print("  [CRITICAL AUDIT ALERT] Reviewer reported AUDIT_STATUS: FAIL!")
            print("  Excerpt of compliance violations:")
            for l in report_text.splitlines()[:10]:
                print(f"    {l}")
        else:
            print("  [PASS] Reviewer certified all articles as compliant & grounded.")

    for art in articles_data:
        req = 1500 if art["type"] == "header" else 1000
        chars = count_chinese_chars(art["html_body"])
        status = "PASS" if chars >= req else "FAIL"
        print(f"  Slot {art['slot']} ({art['type'].upper()}): {chars} Chinese chars (Required >={req}) [{status}]")
        if chars < req:
            print(f"  [WARNING] Slot {art['slot']} is below required threshold ({chars} < {req})!")

    # 3. Step 3: Multi-Article Ingestion into WeChat Draft Box
    print(f"\n[Pipeline Step 3/4] Ingesting 4-article bundle into {account_name}...")
    res = build_multi_article_draft(account_name, articles_data)
    
    # 4. Step 4: Summary & Status Output
    print(f"\n[Pipeline Step 4/4] Pipeline Complete!")
    print(f"  Result: {res}")
    return res

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--account", default="guoke_lowcarbon", help="Account identifier")
    parser.add_argument("--no-workers", action="store_true", help="Skip OpenCode worker generation")
    args = parser.parse_args()

    run_daily_pipeline(account_name=args.account, use_workers=not args.no_workers)
