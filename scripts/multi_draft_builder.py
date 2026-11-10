"""Multi-Article Bundle Draft Builder
Directly ingests 1 Header + 3 Secondary articles (total 4) into WeChat Official Account draft box
via authenticated browser context session and native in-page WeChat API bridge.
Zero DOM click fragility, 100% reliable multi-article bundling.
"""
from __future__ import annotations
import sys
import os
import json
import re
from pathlib import Path
from playwright.sync_api import sync_playwright
from scripts.dedup_checker import check_duplicate, record_draft_batch
from scripts.collections import ensure_publication_footer

def build_multi_article_draft(account_name: str, articles: list[dict], update_appmsgid: Optional[str | int] = None) -> dict:
    """Builds and saves a multi-article bundle (up to 8, standard 4) into the specified account."""
    accounts_file = Path("config/accounts.json")
    if not accounts_file.exists():
        raise FileNotFoundError("config/accounts.json not found")
        
    with open(accounts_file, "r", encoding="utf-8") as f:
        acc_config = json.load(f)
        
    accounts_dict = acc_config.get("accounts", acc_config)
    if account_name not in accounts_dict:
        raise ValueError(f"Account {account_name} not found in config/accounts.json")
        
    account = accounts_dict[account_name]
    profile_dir = Path(account["profile_dir"])
    
    print(f"\n[MultiDraft] Starting multi-article draft creation for 【{account['display_name']}】...")
    
    with sync_playwright() as pw:
        context = pw.chromium.launch_persistent_context(
            str(profile_dir),
            channel="msedge",
            headless=True,
            viewport={"width": 1440, "height": 960},
            args=["--no-first-run", "--disable-background-networking"]
        )
        page = context.pages[0] if context.pages else context.new_page()
        page.goto("https://mp.weixin.qq.com/", wait_until="domcontentloaded")
        page.wait_for_timeout(3000)
        
        m = re.search(r"token=(\d+)", page.url)
        if not m:
            context.close()
            raise RuntimeError(f"Session expired or failed to find token for {account_name}. Please re-authenticate.")
        token = m.group(1)
        print("[MultiDraft] Account session verified.")

        # 1. Fetch backend material items for cover binding (query up to 100 items to bypass figure uploads)
        res_mat = page.evaluate("""async (tok) => {
            const url = '/cgi-bin/filepage?token=' + tok + '&lang=zh_CN&f=json&ajax=1&type=2&begin=0&count=100';
            const resp = await fetch(url);
            return await resp.json();
        }""", token)
        materials = res_mat.get("page_info", {}).get("file_item", [])
        if not materials:
            print("[MultiDraft] Warning: No materials found in account library, using default placeholders.")
            materials = [{"file_id": 0, "cdn_url": "", "name": "placeholder"}]

        # Strictly exclude in-article figures (named fig_*.png) from being used as article covers!
        cover_materials = [m for m in materials if not m.get("name", "").startswith("fig_")]
        if not cover_materials:
            raise RuntimeError("[MultiDraft Security] No valid non-figure covers found in media library! Fallback to fig_ is forbidden.")

        prepared_articles = []
        for idx, art in enumerate(articles):
            explicit_fid = art.get("file_id")
            explicit_cdn = art.get("cdn_url")
            if explicit_fid and explicit_cdn:
                fid = explicit_fid
                cdn = explicit_cdn
                chosen_name = art.get("cover_name", "explicit_cover")
            else:
                m_item = cover_materials[idx % len(cover_materials)]
                fid = m_item.get("file_id", 0)
                cdn = m_item.get("cdn_url", "")
                chosen_name = m_item.get("name", "")

            # Hard Security Assertion 1: Article cover MUST NEVER be an in-article figure!
            if chosen_name.startswith("fig_"):
                raise AssertionError(f"[CRITICAL PROTOCOL VIOLATION] In-article figure '{chosen_name}' cannot be used as cover!")

            # Hard Security Assertion 2: Literature review articles MUST execute Stage 1-3 with authentic in-article figures!
            art_title = art.get("title", "")
            art_content = art.get("html_body", "")
            if "论文精读" in art_title or "顶刊直译" in art_title or "【论文精读】" in art_content:
                in_article_figs = re.findall(r'<img[^>]+src=["\'](https?://[^"\']+)["\']', art_content)
                if len(in_article_figs) < 2:
                    raise AssertionError(
                        f"[ACADEMIC INTEGRITY VIOLATION] Slot {idx+1} '{art_title}' is marked as '论文精读' "
                        f"but only contains {len(in_article_figs)} in-article figures!\n"
                        f"MANDATORY REQUIREMENT: Every literature review article MUST strictly execute Stage 1 (PDF acquisition), "
                        f"Stage 2 (native PyMuPDF figure extraction), and Stage 3 (figure CDN upload + faithful translation typesetting). "
                        f"Pure-text shortcuts or omitting figures is strictly prohibited by specification!"
                    )

            # Hard Security Assertion 3: Anti-Duplicate & Zero Historical Data Reuse Gate!
            pillar_id = str(art.get("pillar_id") or "").strip()
            if not pillar_id:
                raise ValueError(
                    f"Slot {idx+1} is missing pillar_id. Set it to one of the seven configured collection IDs; "
                    "the publisher will not guess a category."
                )
            content_html, _ = ensure_publication_footer(art_content, account_name, pillar_id)
            art_for_dedup = {**art, "html_body": content_html}
            is_dup, dup_reason = check_duplicate(art_for_dedup, account_name, ignore_appmsgid=update_appmsgid)
            if is_dup:
                raise AssertionError(
                    f"[DUPLICATE / HISTORICAL DATA REUSE VIOLATION] Slot {idx+1} '{art_title}' rejected by deduplication engine:\n{dup_reason}"
                )

            prepared_articles.append({
                "title": art.get("title", f"文章 {idx+1}"),
                "author": art.get("author", account["display_name"]),
                "digest": art.get("digest", "")[:120],
                "content": content_html,
                "file_id": fid,
                "cdn_url": cdn
            })

        # 2. Native Multi-Article POST via in-page session
        print(f"[MultiDraft] Injecting bundle of {len(prepared_articles)} articles into WeChat backend...")
        save_res = page.evaluate("""async (payload) => {
            const { tok, articles, update_id } = payload;
            const fd = new FormData();
            fd.append('token', tok);
            fd.append('lang', 'zh_CN');
            fd.append('f', 'json');
            fd.append('ajax', '1');
            fd.append('AppMsgId', update_id ? update_id.toString() : '');
            fd.append('count', articles.length.toString());
            fd.append('articlenum', articles.length.toString());
            fd.append('isnew', update_id ? '0' : '1');
            fd.append('operate_from', '0');

            articles.forEach((art, idx) => {
                fd.append('title' + idx, art.title);
                fd.append('author' + idx, art.author);
                fd.append('digest' + idx, art.digest);
                fd.append('content' + idx, art.content);
                fd.append('fileid' + idx, art.file_id.toString());
                fd.append('cdn_url' + idx, art.cdn_url);
                fd.append('show_cover_pic' + idx, '1');
                fd.append('need_open_comment' + idx, '1');
                fd.append('only_fans_can_comment' + idx, '0');
                fd.append('is_user_title' + idx, '1');
                fd.append('auto_gen_digest' + idx, '0');
            });

            const sub_act = update_id ? 'update' : 'create';
            const url = '/cgi-bin/operate_appmsg?t=ajax-response&sub=' + sub_act + '&type=77&token=' + tok + '&lang=zh_CN';
            const resp = await fetch(url, {
                method: 'POST',
                body: fd
            });
            return await resp.json();
        }""", {"tok": token, "articles": prepared_articles, "update_id": update_appmsgid})

        print(f"[MultiDraft] Ingest result: {save_res}")
        if save_res.get("base_resp", {}).get("ret") != 0 and save_res.get("ret") != "0":
            context.close()
            raise RuntimeError(f"WeChat backend returned error on save: {save_res}")

        appmsgid = save_res.get("appMsgId")
        if appmsgid:
            record_draft_batch(account_name, articles, appmsgid)

        # 3. Navigate to draft box and capture verification screenshot
        list_url = f"https://mp.weixin.qq.com/cgi-bin/appmsg?begin=0&count=10&type=77&action=list_card&token={token}&lang=zh_CN"
        page.goto(list_url, wait_until="domcontentloaded")
        page.wait_for_timeout(4000)

        shot_dest = Path(f"C:/Users/Administrator/.gemini/antigravity/brain/f9c3db32-8c7f-4c6c-96af-c28d6ae391ed/{account_name}_multi_draft_verified.png")
        page.screenshot(path=str(shot_dest))
        print(f"[MultiDraft] Multi-article draft card screenshot saved: {shot_dest}")

        cards_summary = page.evaluate("""() => {
            return Array.from(document.querySelectorAll('.appmsg-card, .weui-desktop-card, .appmsg_card_wrp')).map(c => c.innerText.trim());
        }""")

        context.close()
        return {
            "success": True,
            "account": account["display_name"],
            "appmsgid": appmsgid,
            "articles_count": len(prepared_articles),
            "screenshot": str(shot_dest),
            "backend_cards": cards_summary
        }

if __name__ == "__main__":
    print("Multi-article draft builder loaded.")
