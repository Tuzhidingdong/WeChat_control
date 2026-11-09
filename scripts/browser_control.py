from __future__ import annotations
import argparse,json,sys,re
from pathlib import Path
try:
    from .common import ROOT
    from .wechat_api import load_account,WeChatError
except ImportError:
    from common import ROOT
    from wechat_api import load_account,WeChatError
AUTH_MARKERS=("请重新登录","扫码登录","微信扫码","验证码","安全验证","二维码","登录后继续")
KNOWN_SAFE_MODAL_MARKERS=("自动保存成功","草稿保存成功","已保存到草稿箱")
class CircuitBreaker:
    """At most two retries; third failure opens the circuit."""
    def __init__(self,max_retries:int=2):self.max_retries=max_retries;self.failures=0
    def failed(self,stage:str,detail:str)->None:
        self.failures+=1
        if self.failures>self.max_retries:raise RuntimeError(f"CIRCUIT_OPEN stage={stage} failures={self.failures}; {detail}")
def page_probe(page):
    # Single batched evaluate: compact DOM state, no per-element attribute round-trips.
    return page.evaluate("""() => ({url:location.href,title:document.title,readyState:document.readyState,
      bodyText:(document.body?.innerText||'').slice(0,1600),activeTag:document.activeElement?.tagName||null,
      activeType:document.activeElement?.getAttribute?.('contenteditable')||document.activeElement?.getAttribute?.('type')||null,
      visibleEditors:[...document.querySelectorAll('[contenteditable=true],textarea,input[type=text]')].filter(e=>!!(e.offsetWidth||e.offsetHeight||e.getClientRects().length)).length,
      fileInputs:[...document.querySelectorAll('input[type=file]')].length,
      dialogs:[...document.querySelectorAll('[role=dialog],[aria-modal=true],.weui-desktop-dialog')].filter(e=>!!(e.offsetWidth||e.offsetHeight||e.getClientRects().length)).map(e=>(e.innerText||'').slice(0,160)).slice(0,4)})""")
def needs_human(snapshot:dict)->bool:
    text=(snapshot.get("bodyText","")+" "+snapshot.get("url","")).lower()
    return any(marker.lower() in text for marker in AUTH_MARKERS) or "/cgi-bin/loginpage" in snapshot.get("url","")
def safe_modal_guard(page)->dict:
    # Batch-inspect; any dismissal goes through a trusted Playwright locator action.
    snapshot=page.evaluate("""() => [...document.querySelectorAll('[role=dialog],[aria-modal=true],.weui-desktop-dialog')]
      .map((e,index)=>({index,text:(e.innerText||'').slice(0,160),visible:!!(e.offsetWidth||e.offsetHeight||e.getClientRects().length)}))
      .filter(e=>e.visible).slice(0,8)""")
    results=[];dialogs=page.locator('[role="dialog"], [aria-modal="true"], .weui-desktop-dialog')
    for item in snapshot:
        text=item.get("text","");marker=next((m for m in KNOWN_SAFE_MODAL_MARKERS if m in text),None)
        if not marker:results.append({"action":"preserved_unknown","text":text});continue
        dialog=dialogs.nth(item.get("index",0))
        button=dialog.locator('button, [role="button"]').filter(has_text=re.compile('^(关闭|知道了|确定|完成)$')).first
        try:
            if button.count()==1 and button.is_visible() and button.is_enabled():
                button.click(timeout=1500);results.append({"action":"dismissed_known_notice","text":text})
            else:results.append({"action":"known_notice_no_safe_button","text":text})
        except Exception:results.append({"action":"known_notice_click_failed","text":text})
    return results
def _start_context(playwright,profile:Path,headless:bool):
    profile.mkdir(parents=True,exist_ok=True)
    return playwright.chromium.launch_persistent_context(str(profile),headless=headless,
      args=["--no-first-run","--disable-background-networking"],viewport={"width":1440,"height":1000})
def run_status(account_key:str,accounts_config:Path|None,force_headed:bool=False,no_interactive:bool=False)->int:
    try:account=load_account(account_key,accounts_config)
    except WeChatError as exc:print(str(exc),file=sys.stderr);return 2
    profile=Path(account.get("profile_dir") or f"data/browser-profiles/{account_key}")
    if not profile.is_absolute():profile=ROOT/profile
    try:from playwright.sync_api import sync_playwright
    except ImportError:
        print("Playwright is not installed. Install: python -m pip install -e \".[browser]\"",file=sys.stderr);return 2
    with sync_playwright() as pw:
        context=None
        try:
            context=_start_context(pw,profile,headless=not force_headed)
            page=context.pages[0] if context.pages else context.new_page()
            page.goto("https://mp.weixin.qq.com/",wait_until="domcontentloaded",timeout=45000);page.wait_for_timeout(1500);snapshot=page_probe(page)
            if needs_human(snapshot) and not force_headed:
                context.close();context=None
                if no_interactive or not sys.stdin.isatty():
                    print(json.dumps({"status":"human_verification_required","profile":str(profile),"headless":True,
                      "action":"rerun with an interactive terminal or --headed; no verification was bypassed","page":snapshot},ensure_ascii=False,indent=2));return 3
                print("Headless probe found an expired login or human-verification page. The headless context is closed.")
                print("A dedicated headed browser will open with the same isolated profile. Complete QR/2FA manually.")
                context=_start_context(pw,profile,headless=False);page=context.pages[0] if context.pages else context.new_page()
                page.goto("https://mp.weixin.qq.com/",wait_until="domcontentloaded",timeout=45000)
                input("After completing WeChat login/verification, press Enter here to re-check the page...")
                page.reload(wait_until="domcontentloaded",timeout=45000);page.wait_for_timeout(1200);snapshot=page_probe(page)
            if needs_human(snapshot):
                print(json.dumps({"status":"human_verification_required","profile":str(profile),"page":snapshot},ensure_ascii=False,indent=2));return 3
            modals=safe_modal_guard(page);snapshot=page_probe(page)
            print(json.dumps({"status":"session_ready","account":account_key,"profile":str(profile),"headless":not force_headed,
              "page":snapshot,"modal_guard":modals,"note":"Session probe only; no article edit or publication was performed."},ensure_ascii=False,indent=2));return 0
        except Exception as exc:
            print(json.dumps({"status":"browser_error","account":account_key,"profile":str(profile),"error":str(exc)[:500],
              "note":"Preserve the isolated profile for manual inspection; do not start repeated retries."},ensure_ascii=False,indent=2),file=sys.stderr);return 2
        finally:
            if context is not None:
                try:context.close()
                except Exception:pass
def main()->int:
    p=argparse.ArgumentParser(description="Headless-first isolated WeChat browser session probe");sub=p.add_subparsers(dest="cmd",required=True)
    s=sub.add_parser("status");s.add_argument("--account",required=True);s.add_argument("--accounts-config");s.add_argument("--headed",action="store_true");s.add_argument("--no-interactive",action="store_true")
    s.set_defaults(func=lambda a:run_status(a.account,Path(a.accounts_config) if a.accounts_config else None,a.headed,a.no_interactive))
    a=p.parse_args();return a.func(a)
if __name__=="__main__":raise SystemExit(main())
