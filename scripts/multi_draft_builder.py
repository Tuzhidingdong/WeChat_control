from __future__ import annotations
import re
import sys
import json
import time
from pathlib import Path
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent

def dismiss_all_dialogs(page):
    """Dismiss onboarding, education, or guide popups."""
    for sel in [
        '.education-dialog button:has-text("我知道了")',
        '.education-dialog .weui-desktop-dialog__close-btn',
        '.weui-desktop-dialog button:has-text("我知道了")',
        '.weui-desktop-dialog__close-btn',
        'button:has-text("我知道了")'
    ]:
        btns = page.locator(sel)
        for i in range(btns.count()):
            try:
                b = btns.nth(i)
                if b.is_visible():
                    b.click(timeout=1000)
                    page.wait_for_timeout(300)
            except Exception:
                pass

    page.evaluate("""() => {
        document.querySelectorAll('.education-dialog, .weui-desktop-dialog__wrp.education-dialog, .weui-desktop-mask').forEach(el => {
            el.remove();
        });
    }""")
    page.wait_for_timeout(300)

def build_multi_article_draft(account_key: str, articles: list[dict]) -> dict:
    accounts_config = json.loads((ROOT / "config" / "accounts.json").read_text(encoding="utf-8"))
    account = accounts_config["accounts"].get(account_key)
    if not account:
        raise ValueError(f"Account {account_key} not configured in accounts.json")

    profile_dir = ROOT / account["profile_dir"]
    if not profile_dir.exists():
        raise FileNotFoundError(f"Profile directory not found: {profile_dir}")

    print(f"\n[MultiDraft] Starting multi-article draft creation for 【{account['display_name']}】...")

    with sync_playwright() as pw:
        context = pw.chromium.launch_persistent_context(
            str(profile_dir),
            channel="msedge",
            headless=True,
            viewport={"width": 1440, "height": 960}
        )
        page = context.pages[0] if context.pages else context.new_page()

        # 1. Root redirect to retrieve current valid token
        page.goto("https://mp.weixin.qq.com/", wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(3000)

        m = re.search(r'token=(\d+)', page.url)
        if not m:
            context.close()
            raise RuntimeError(f"Failed to obtain token from {page.url}. Session may have expired.")
        token = m.group(1)
        print(f"[MultiDraft] Session verified. Token: {token}")

        # 2. Open fresh editor
        editor_url = f"https://mp.weixin.qq.com/cgi-bin/appmsg?t=media/appmsg_edit_v2&action=edit&isNew=1&type=77&lang=zh_CN&token={token}"
        page.goto(editor_url, wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(3000)

        dismiss_all_dialogs(page)

        # 3. Process each article slot sequentially
        for idx, art in enumerate(articles):
            slot_num = idx + 1
            print(f"\n--- [MultiDraft] Filling Slot {slot_num}/{len(articles)}: {art['title'][:25]} ---")

            if idx > 0:
                print(f"  Adding secondary card {idx}...")
                dismiss_all_dialogs(page)
                add_btn = page.locator('#js_add_appmsg').first
                add_btn.scroll_into_view_if_needed()
                add_btn.click(force=True)
                page.wait_for_timeout(2000)

            dismiss_all_dialogs(page)

            # Fill Title
            title_el = page.locator(".title-editor__input [contenteditable=true]").first
            if title_el.is_visible():
                title_el.click()
                title_el.fill(art["title"])
                page.wait_for_timeout(300)

            # Fill Author
            author_el = page.locator("#author").first
            if author_el.is_visible():
                author_el.click()
                author_el.fill(art.get("author", account["author"]))
                page.wait_for_timeout(300)

            # Fill Digest
            digest_el = page.locator("#js_description").first
            if digest_el.is_visible() and art.get("digest"):
                digest_el.click()
                digest_el.fill(art["digest"])
                page.wait_for_timeout(300)

            # Inject Clean HTML Body
            html_to_inject = art["html_body"]
            soup = BeautifulSoup(html_to_inject, "html.parser")
            body_sec = soup.find("section")
            clean_html = str(body_sec) if body_sec else html_to_inject

            res = page.evaluate("""(html) => {
                const editor = document.querySelector('.rich_media_content [contenteditable=true]');
                if (!editor) return {error: 'no editor'};
                editor.focus();
                document.execCommand('selectAll', false, null);
                document.execCommand('delete', false, null);
                const ok = document.execCommand('insertHTML', false, html);
                editor.dispatchEvent(new Event('input', {bubbles: true}));
                editor.dispatchEvent(new Event('change', {bubbles: true}));
                return {ok, len: editor.innerText.length};
            }""", clean_html)
            print(f"  Body injected. Chars: {res.get('len')}")

            # Bind Cover Image
            cover_file = art.get("cover_path")
            if cover_file and Path(cover_file).exists():
                print(f"  Uploading/Selecting cover: {cover_file}")
                cover_trigger = page.locator(".select-cover__btn").first
                cover_trigger.scroll_into_view_if_needed()
                cover_trigger.hover()
                page.wait_for_timeout(500)

                dialog_btn = page.locator("#js_cover_null .js_imagedialog").first
                if dialog_btn.is_visible():
                    dialog_btn.click(force=True)
                    page.wait_for_timeout(2000)

                    img_dialog = page.locator(".weui-desktop-dialog").filter(has_text="选择图片")
                    # Set file to input if exists
                    file_input = img_dialog.locator("input[type=file]").first
                    if file_input.count() > 0:
                        file_input.set_input_files(str(Path(cover_file).resolve()))
                        page.wait_for_timeout(4000)

                    cards = img_dialog.locator(".weui-desktop-img-picker__item")
                    if cards.count() > 0:
                        cards.first.click()
                        page.wait_for_timeout(500)

                    next_btn = img_dialog.locator('button:has-text("下一步")')
                    if next_btn.is_visible() and next_btn.is_enabled():
                        next_btn.click()
                        page.wait_for_timeout(2000)

                    confirm_btn = page.locator('.weui-desktop-dialog button:has-text("确认")')
                    if confirm_btn.is_visible() and confirm_btn.is_enabled():
                        confirm_btn.click()
                        page.wait_for_timeout(2000)

        # 4. Save multi-article draft
        print("\n[MultiDraft] All articles filled. Saving full bundle as draft...")
        dismiss_all_dialogs(page)
        save_btn = page.locator('button:has-text("保存为草稿")').first
        save_btn.scroll_into_view_if_needed()

        saved_data = {}
        try:
            with page.expect_response(
                lambda r: "operate_appmsg" in r.url and r.status == 200 and any(k in r.url for k in ["create", "update", "save"]),
                timeout=20000
            ) as resp_info:
                save_btn.click(force=True)
            saved_data = resp_info.value.json()
            print(f"[MultiDraft] Save network response: {saved_data}")
        except Exception as e:
            print(f"[MultiDraft] Warning on waiting response: {e}, clicking save again...")
            save_btn.click(force=True)
            page.wait_for_timeout(4000)

        page.wait_for_timeout(3000)

        # Navigate to draft list
        list_url = f"https://mp.weixin.qq.com/cgi-bin/appmsg?begin=0&count=10&type=77&action=list_card&token={token}&lang=zh_CN"
        page.goto(list_url, wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(4000)

        shot_dest = Path("C:/Users/Administrator/.gemini/antigravity/brain/f9c3db32-8c7f-4c6c-96af-c28d6ae391ed/guoke_multi_draft_list.png")
        page.screenshot(path=str(shot_dest))
        print(f"[MultiDraft] Multi-article draft card screenshot saved: {shot_dest}")

        # Check list cards
        draft_text = page.evaluate("() => document.body.innerText.slice(0, 1000)")
        print(f"[MultiDraft] Draft list excerpt:\n{draft_text[:300]}")

        context.close()
        return {
            "success": True,
            "articles_count": len(articles),
            "account": account["display_name"],
            "screenshot": str(shot_dest)
        }

if __name__ == "__main__":
    print("Multi-article draft builder loaded.")
