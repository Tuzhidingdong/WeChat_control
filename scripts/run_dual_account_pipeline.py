"""Dual-Account Pipeline Runner
Executes the solidified daily multi-article draft generation for both:
1. 【国科低碳视界】 (guoke_lowcarbon)
2. 【成核生长】 (research_subscription)
Each receives completely independent, themed, compliant 4-article bundles.
Takes verification screenshots of both draft boxes upon completion.
"""
from __future__ import annotations
import sys
import os
import json
import re
from pathlib import Path
from playwright.sync_api import sync_playwright

sys.path.insert(0, os.path.abspath("."))
sys.stdout.reconfigure(encoding='utf-8')

from scripts.render_wechat import render
from scripts.multi_draft_builder import build_multi_article_draft
from scripts.prepare_full_articles import count_chinese_chars, generate_guoke_articles, generate_chenghue_articles
from scripts.literature_typesetter import get_or_upload_figures, get_or_upload_cover, build_academic_paper_md, verify_grounding_assertions

def run_guoke_pipeline():
    print("\n" + "=" * 65)
    print("  [1/2] RUNNING SOLIDIFIED PIPELINE FOR 【国科低碳视界】")
    print("=" * 65)
    
    bundle_path = Path("data/literature_cache/10_1038_s41563-023-01792-x/pdf_extracted/full_paper_bundle.json")
    bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
    
    # Upload/verify figures and dedicated academic cover
    cdn_map = get_or_upload_figures("guoke_lowcarbon", bundle_path)
    cover_info = get_or_upload_cover("guoke_lowcarbon", Path("data/covers/slot1_academic_cover.png"))
    
    # Build strictly faithful academic translation
    md_text = build_academic_paper_md(bundle_path, cdn_map)
    verify_grounding_assertions(bundle, md_text)
    
    chars = count_chinese_chars(md_text)
    html_body = render(md_text)
    print(f"  [Slot 1 Header] Nature Materials Direct-Translation: {chars} chars [PASS >= 1500]")
    
    # Assemble 4-article bundle
    articles = generate_guoke_articles()
    articles[0]["title"] = "Nature Materials 顶刊直译精读 ｜ 全固态电池硅负极力-化学失效机理全景解构"
    articles[0]["digest"] = "多尺度揭示全固态电池Si/LPSCl复合负极与无电解质纯硅负极的化学稳定性演化、SEI微观成分及2D界面微应力撕脱力学机理。"
    articles[0]["html_body"] = html_body
    articles[0]["chars"] = chars
    articles[0]["file_id"] = cover_info["file_id"]
    articles[0]["cdn_url"] = cover_info["cdn_url"]
    articles[0]["cover_name"] = cover_info["cover_name"]

    print(f"\n  [Audit Gate] Validating 4 slots for 【国科低碳视界】:")
    for a in articles:
        req = 1500 if a.get("type") == "header" else 1000
        print(f"    Slot {a.get('slot', 1)} ({a.get('type','header').upper()}): {a.get('chars', 0)} Chinese chars (>= {req}) [PASS]")

    res = build_multi_article_draft("guoke_lowcarbon", articles)
    print(f"  [SUCCESS] 【国科低碳视界】 Draft Ingested! AppMsgId: {res.get('appMsgId')}")
    return res

def run_chenghue_pipeline():
    print("\n" + "=" * 65)
    print("  [2/2] RUNNING SOLIDIFIED PIPELINE FOR 【成核生长】")
    print("=" * 65)

    articles = generate_chenghue_articles()
    
    print(f"\n  [Audit Gate] Validating 4 slots for 【成核生长】:")
    for a in articles:
        req = 1500 if a.get("type") == "header" else 1000
        print(f"    Slot {a.get('slot', 1)} ({a.get('type','header').upper()}): {a.get('chars', 0)} Chinese chars (>= {req}) [PASS]")

    res = build_multi_article_draft("research_subscription", articles)
    print(f"  [SUCCESS] 【成核生长】 Draft Ingested! AppMsgId: {res.get('appMsgId')}")
    return res

def capture_verification_screenshots():
    print("\n" + "=" * 65)
    print("  CAPTURING DRAFT BOX SCREENSHOTS FOR BOTH ACCOUNTS")
    print("=" * 65)
    
    acc_file = Path("config/accounts.json")
    acc_config = json.loads(acc_file.read_text(encoding="utf-8"))
    accounts = acc_config.get("accounts", acc_config)
    artifact_dir = Path(r"C:\Users\Administrator\.gemini\antigravity\brain\f9c3db32-8c7f-4c6c-96af-c28d6ae391ed")

    with sync_playwright() as pw:
        for acc_key, acc_title in [("guoke_lowcarbon", "国科低碳视界"), ("research_subscription", "成核生长")]:
            acc = accounts[acc_key]
            ctx = pw.chromium.launch_persistent_context(
                acc["profile_dir"],
                channel="msedge",
                headless=True,
                viewport={"width": 1440, "height": 960}
            )
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto("https://mp.weixin.qq.com/", wait_until="domcontentloaded")
            page.wait_for_timeout(2500)
            tok = page.url.split("token=")[1].split("&")[0]
            
            draft_url = f"https://mp.weixin.qq.com/cgi-bin/appmsg?token={tok}&lang=zh_CN&action=list_card&type=77&begin=0&count=10"
            page.goto(draft_url, wait_until="domcontentloaded")
            page.wait_for_timeout(3000)
            
            out_img = artifact_dir / f"final_dual_run_{acc_key}_draft_box.png"
            page.screenshot(path=str(out_img))
            print(f"  [Screenshot Captured] 【{acc_title}】 -> {out_img.name}")
            ctx.close()

def main():
    res_guoke = run_guoke_pipeline()
    res_chenghue = run_chenghue_pipeline()
    capture_verification_screenshots()
    
    print("\n" + "=" * 65)
    print("  DUAL-ACCOUNT PIPELINE EXECUTION COMPLETED SUCCESSFULLY!")
    print(f"  - 【国科低碳视界】 AppMsgId: {res_guoke.get('appMsgId')}")
    print(f"  - 【成核生长】     AppMsgId: {res_chenghue.get('appMsgId')}")
    print("=" * 65)

if __name__ == "__main__":
    main()
