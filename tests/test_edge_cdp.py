import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from scripts import edge_cdp
from scripts.browser_control import normalize_text


class FakeLocator:
    def __init__(self, count=1, visible=True, value="国科低碳视界", enabled=True):
        self._count = count
        self._visible = visible
        self._value = value
        self._enabled = enabled

    def count(self):
        return self._count

    def is_visible(self):
        return self._visible

    def is_enabled(self):
        return self._enabled

    def evaluate(self, _script):
        return self._value


class FakePage:
    def __init__(self, url, body_text="公众号首页", account_name="国科低碳视界", closed=False):
        self.url = url
        self._body = body_text
        self._account_name = account_name
        self._closed = closed
        self.goto_calls = []
        self.closed_explicitly = False

    def is_closed(self):
        return self._closed

    def close(self):
        self.closed_explicitly = True

    def evaluate(self, script, arg=None):
        if "document.body?.innerText" in script or "bodyText" in script:
            return {
                "url": self.url,
                "title": "WeChat",
                "readyState": "complete",
                "bodyText": self._body,
                "activeTag": "BODY",
                "activeType": None,
                "visibleEditors": 0,
                "fileInputs": 0,
                "dialogs": [],
            }
        if "('value' in el" in script:
            return self._account_name
        if "form_title" in script or "account_name" in script:
            return {
                "url": self.url, "title": "WeChat",
                "form_title": {"count": 0, "visible": 0, "value": "", "text": ""},
                "form_author": {"count": 0, "visible": 0, "value": "", "text": ""},
                "form_digest": {"count": 0, "visible": 0, "value": "", "text": ""},
                "body": {"count": 0, "visible": 0, "value": "", "text": ""},
                "dirty_visible": False, "dirty_selector_error": None,
                "dialogs": [], "account_name": {"count": 1, "visible": 1, "value": self._account_name, "text": self._account_name},
                "body_image_urls": [],
            }
        if "token" in script:
            return "123456"
        return ""

    def locator(self, selector):
        if "account" in selector or selector:
            return FakeLocator(value=self._account_name)
        return FakeLocator()

    def goto(self, url, **kwargs):
        self.goto_calls.append((url, kwargs))
        self.url = url

    def wait_for_timeout(self, *_args, **_kwargs):
        return None


class FakeContext:
    def __init__(self, pages):
        self.pages = pages
        self.closed = False

    def close(self):
        self.closed = True

    def new_page(self):
        p = FakePage("https://mp.weixin.qq.com/")
        self.pages.append(p)
        return p


class FakeBrowser:
    def __init__(self, contexts):
        self.contexts = contexts
        self.closed = False

    def close(self):
        self.closed = True


class EdgeCDPTests(unittest.TestCase):
    def test_endpoint_check_available(self):
        payload = json.dumps({"Browser": "Edg/1.0", "Protocol-Version": "1.3", "webSocketDebuggerUrl": "ws://x"}).encode()
        class Resp:
            def read(self, *_a): return payload
            def __enter__(self): return self
            def __exit__(self, *a): return False
        with patch("urllib.request.urlopen", return_value=Resp()):
            result = edge_cdp.check_cdp_endpoint("http://127.0.0.1:9222")
        self.assertTrue(result["available"])
        self.assertIn("127.0.0.1:9222", result["endpoint"])

    def test_endpoint_check_unavailable_returns_action(self):
        with patch("urllib.request.urlopen", side_effect=OSError("refused")):
            result = edge_cdp.check_cdp_endpoint("http://127.0.0.1:9222")
        self.assertFalse(result["available"])
        self.assertIn("edge://inspect", result["user_action"])

    def test_connect_existing_edge_uses_connect_over_cdp_not_launch(self):
        fake_browser = FakeBrowser([])
        fake_pw = MagicMock()
        fake_pw.chromium.connect_over_cdp.return_value = fake_browser
        fake_sync = MagicMock()
        fake_sync.start.return_value = fake_pw
        with patch("scripts.edge_cdp.check_cdp_endpoint", return_value={"available": True, "endpoint": "http://127.0.0.1:9222"}), \
             patch("playwright.sync_api.sync_playwright", return_value=fake_sync):
            session = edge_cdp.connect_existing_edge("http://127.0.0.1:9222")
        fake_pw.chromium.connect_over_cdp.assert_called_once()
        self.assertFalse(hasattr(fake_pw.chromium, "launch_persistent_context") and fake_pw.chromium.launch_persistent_context.called)
        self.assertIs(session.browser, fake_browser)
        session.disconnect()

    def test_disconnect_does_not_close_user_contexts_or_pages(self):
        page = FakePage("https://mp.weixin.qq.com/")
        ctx = FakeContext([page])
        browser = FakeBrowser([ctx])
        pw = MagicMock()
        session = edge_cdp.EdgeCDPSession(playwright=pw, browser=browser, endpoint="http://127.0.0.1:9222", page=page, context=ctx)
        session.disconnect()
        self.assertFalse(ctx.closed, "user context must not be closed")
        self.assertFalse(page.closed_explicitly, "user page/tab must not be closed")
        self.assertTrue(browser.closed, "CDP browser handle should be disconnected")

    def test_find_authenticated_account_page_reuses_existing_tab(self):
        page = FakePage("https://mp.weixin.qq.com/cgi-bin/home?token=1", account_name="国科低碳视界")
        ctx = FakeContext([page])
        browser = FakeBrowser([ctx])
        found_ctx, found_page, identity = edge_cdp.find_authenticated_account_page(
            browser,
            account_key="guoke_lowcarbon",
            account_display_name="国科低碳视界",
            account_selector=".account",
        )
        self.assertIs(found_page, page)
        self.assertEqual(identity["auth_state"], "authenticated")

    def test_find_account_page_fails_closed_on_identity_mismatch(self):
        page = FakePage("https://mp.weixin.qq.com/cgi-bin/home?token=1", account_name="成核生长")
        ctx = FakeContext([page])
        browser = FakeBrowser([ctx])
        with self.assertRaises(edge_cdp.EdgeCDPAccountIdentityUnverified):
            edge_cdp.find_authenticated_account_page(
                browser,
                account_key="guoke_lowcarbon",
                account_display_name="国科低碳视界",
                account_selector=".account",
            )

    def test_find_account_page_fails_when_no_matching_tab(self):
        page = FakePage("https://example.com/", account_name="国科低碳视界")
        ctx = FakeContext([page])
        browser = FakeBrowser([ctx])
        with self.assertRaises(edge_cdp.EdgeCDPAccountTabNotFound):
            edge_cdp.find_authenticated_account_page(
                browser,
                account_key="guoke_lowcarbon",
                account_display_name="国科低碳视界",
                account_selector=".account",
            )

    def test_two_accounts_can_be_identified_on_distinct_tabs(self):
        p1 = FakePage("https://mp.weixin.qq.com/cgi-bin/home?token=1", account_name="国科低碳视界")
        p2 = FakePage("https://mp.weixin.qq.com/cgi-bin/home?token=2", account_name="成核生长")
        browser = FakeBrowser([FakeContext([p1, p2])])
        _, found1, _ = edge_cdp.find_authenticated_account_page(browser, account_key="guoke_lowcarbon", account_display_name="国科低碳视界", account_selector=".a")
        _, found2, _ = edge_cdp.find_authenticated_account_page(browser, account_key="research_subscription", account_display_name="成核生长", account_selector=".a")
        self.assertIs(found1, p1)
        self.assertIs(found2, p2)

    def test_unsaved_content_blocks_navigation(self):
        class DirtyPage(FakePage):
            def evaluate(self, script, arg=None):
                if "form_title" in script or "dirty_visible" in script:
                    return {
                        "url": self.url, "title": "WeChat",
                        "form_title": {"count": 1, "visible": 1, "value": "unsaved title", "text": "unsaved title"},
                        "form_author": {"count": 0, "visible": 0, "value": "", "text": ""},
                        "form_digest": {"count": 0, "visible": 0, "value": "", "text": ""},
                        "body": {"count": 1, "visible": 1, "value": "", "text": "draft"},
                        "dirty_visible": True, "dirty_selector_error": None,
                        "dialogs": [], "account_name": {"count": 1, "visible": 1, "value": "国科低碳视界", "text": "国科低碳视界"},
                        "body_image_urls": [],
                    }
                return super().evaluate(script, arg)
        page = DirtyPage("https://mp.weixin.qq.com/cgi-bin/home")
        with self.assertRaises(edge_cdp.EdgeCDPUnsavedContent):
            edge_cdp.ensure_page_safe_for_navigation(page, {"title": "#title", "body": "#body", "dirty_marker": ".dirty"})

    def test_endpoint_resolution_default(self):
        self.assertEqual(edge_cdp.resolve_cdp_endpoint({}), edge_cdp.DEFAULT_CDP_ENDPOINT)

    def test_open_account_session_acquires_and_releases_lock(self):
        page = FakePage("https://mp.weixin.qq.com/cgi-bin/home?token=1", account_name="国科低碳视界")
        ctx = FakeContext([page])
        browser = FakeBrowser([ctx])
        fake_session = edge_cdp.EdgeCDPSession(playwright=MagicMock(), browser=browser, endpoint="http://127.0.0.1:9222")
        account = {"display_name": "国科低碳视界", "key": "guoke_lowcarbon"}
        with tempfile.TemporaryDirectory() as temp:
            with patch("scripts.edge_cdp.ROOT", Path(temp)), \
                 patch("scripts.edge_cdp.load_account", return_value=account), \
                 patch("scripts.edge_cdp.load_browser_config", return_value={"selectors": {"account_name": ".a"}}), \
                 patch("scripts.edge_cdp.connect_existing_edge", return_value=fake_session), \
                 patch("scripts.edge_cdp.find_authenticated_account_page", return_value=(ctx, page, {"auth_state": "authenticated"})):
                session = edge_cdp.open_account_session("guoke_lowcarbon", require_unique_lock=True)
                lock = session._lock_path
                self.assertTrue(lock and lock.exists())
                session.disconnect()
                self.assertFalse(lock.exists())


if __name__ == "__main__":
    unittest.main()
