"""upload_assets.py
================
Robust asset uploader for WeChat Official Accounts.
Uploads dedicated covers and in-article figures to WeChat CDN.
"""
from __future__ import annotations
import json
import re
from typing import Any
from pathlib import Path
from playwright.sync_api import sync_playwright

def get_or_upload_file(account_name: str, file_path: Path) -> dict[str, Any]:
    acc_file = Path("config/accounts.json")
    with open(acc_file, "r", encoding="utf-8") as f:
        acc_config = json.load(f)
    accounts = acc_config.get("accounts", acc_config)
    acc = accounts[account_name]
    
    abs_p = file_path.resolve()
    print(f"[Upload] Resolving {abs_p.name} for 【{acc['display_name']}】...")
    
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            acc["profile_dir"],
            channel="msedge",
            headless=True,
            args=["--no-first-run", "--disable-background-networking"]
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto("https://mp.weixin.qq.com/", wait_until="domcontentloaded")
        page.wait_for_timeout(2000)
        m = re.search(r"token=(\d+)", page.url)
        if not m:
            ctx.close()
            raise RuntimeError(f"Session expired for {account_name}")
        token = m.group(1)
        
        filepage_url = f"https://mp.weixin.qq.com/cgi-bin/filepage?token={token}&lang=zh_CN&type=2"
        page.goto(filepage_url, wait_until="domcontentloaded")
        page.wait_for_timeout(2000)
        
        # Check existing items (first 100)
        res = page.evaluate("""async (t) => {
            const resp = await fetch('/cgi-bin/filepage?token=' + t + '&lang=zh_CN&f=json&ajax=1&type=2&begin=0&count=100');
            return await resp.json();
        }""", token)
        items = res.get("page_info", {}).get("file_item", [])
        matched = [it for it in items if it.get("name") == abs_p.name and it.get("cdn_url")]
        
        if matched:
            fid = matched[0]["file_id"]
            cdn = matched[0]["cdn_url"]
            print(f"  [Cached] Found {abs_p.name}: fid={fid}, cdn={cdn[:60]}...")
            ctx.close()
            return {"file_id": fid, "cdn_url": cdn, "name": abs_p.name}
            
        print(f"  Uploading {abs_p.name} ({abs_p.stat().st_size} bytes)...")
        file_input = page.locator('input[type="file"]').first
        file_input.set_input_files(str(abs_p))
        page.wait_for_timeout(4500)
        
        res_up = page.evaluate("""async (t) => {
            const resp = await fetch('/cgi-bin/filepage?token=' + t + '&lang=zh_CN&f=json&ajax=1&type=2&begin=0&count=5');
            return await resp.json();
        }""", token)
        latest = res_up.get("page_info", {}).get("file_item", [])
        if not latest:
            ctx.close()
            raise RuntimeError(f"Failed to retrieve uploaded item for {abs_p.name}")
            
        fid = latest[0]["file_id"]
        cdn = latest[0]["cdn_url"]
        print(f"  [Success] Uploaded! fid={fid}, cdn={cdn[:60]}...")
        ctx.close()
        return {"file_id": fid, "cdn_url": cdn, "name": abs_p.name}

def upload_batch_figures(account_name: str, fig_paths: list[Path]) -> dict[str, str]:
    """Uploads multiple figures and returns {filename: cdn_url}."""
    acc_file = Path("config/accounts.json")
    with open(acc_file, "r", encoding="utf-8") as f:
        acc_config = json.load(f)
    accounts = acc_config.get("accounts", acc_config)
    acc = accounts[account_name]
    
    print(f"\n[BatchUpload] Processing {len(fig_paths)} figures for 【{acc['display_name']}】...")
    result_map = {}
    
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            acc["profile_dir"],
            channel="msedge",
            headless=True,
            args=["--no-first-run", "--disable-background-networking"]
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto("https://mp.weixin.qq.com/", wait_until="domcontentloaded")
        page.wait_for_timeout(2000)
        m = re.search(r"token=(\d+)", page.url)
        if not m:
            ctx.close()
            raise RuntimeError(f"Session expired for {account_name}")
        token = m.group(1)
        
        filepage_url = f"https://mp.weixin.qq.com/cgi-bin/filepage?token={token}&lang=zh_CN&type=2"
        page.goto(filepage_url, wait_until="domcontentloaded")
        page.wait_for_timeout(2000)
        
        # Check existing items first
        res = page.evaluate("""async (t) => {
            const resp = await fetch('/cgi-bin/filepage?token=' + t + '&lang=zh_CN&f=json&ajax=1&type=2&begin=0&count=100');
            return await resp.json();
        }""", token)
        items = res.get("page_info", {}).get("file_item", [])
        
        for fp in fig_paths:
            abs_p = fp.resolve()
            matched = [it for it in items if it.get("name") == abs_p.name and it.get("cdn_url")]
            if matched:
                cdn_url = matched[0]["cdn_url"]
                result_map[abs_p.name] = cdn_url
                print(f"  [Cached] {abs_p.name} -> {cdn_url[:60]}...")
            else:
                print(f"  Uploading {abs_p.name} ({abs_p.stat().st_size} bytes)...")
                file_input = page.locator('input[type="file"]').first
                file_input.set_input_files(str(abs_p))
                page.wait_for_timeout(4500)
                res_up = page.evaluate("""async (t) => {
                    const resp = await fetch('/cgi-bin/filepage?token=' + t + '&lang=zh_CN&f=json&ajax=1&type=2&begin=0&count=5');
                    return await resp.json();
                }""", token)
                latest = res_up.get("page_info", {}).get("file_item", [])
                if not latest or not latest[0].get("cdn_url"):
                    raise RuntimeError(f"Upload verification failed for {abs_p.name}")
                cdn_url = latest[0]["cdn_url"]
                result_map[abs_p.name] = cdn_url
                print(f"  [Uploaded] {abs_p.name} -> {cdn_url[:60]}...")
                # Update items list with newly uploaded item so subsequent iterations know
                items.insert(0, latest[0])
                page.wait_for_timeout(1000)
                
        ctx.close()
    return result_map
