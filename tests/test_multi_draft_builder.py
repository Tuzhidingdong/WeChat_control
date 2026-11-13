from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from scripts import multi_draft_builder


class _FakePage:
    def __init__(self, url="https://mp.weixin.qq.com/cgi-bin/home?t=home/index&token=123456"):
        self.url = url

    def wait_for_timeout(self, _ms):
        return None

    def evaluate(self, _script):
        return "123456"


class _FakeSession:
    def __init__(self, page):
        self.page = page
        self.disconnected = False

    def disconnect(self):
        self.disconnected = True


class MultiDraftBrowserSessionTests(unittest.TestCase):
    def test_open_authenticated_edge_cdp_uses_existing_session_and_extracts_token(self):
        page = _FakePage()
        session = _FakeSession(page)
        with patch("scripts.edge_cdp.open_account_session", return_value=session) as open_session, \
             patch("scripts.edge_cdp.load_browser_config", return_value={"selectors": {"account_name": ".a"}}), \
             patch("scripts.edge_cdp.resolve_cdp_endpoint", return_value="http://127.0.0.1:9222"), \
             patch("playwright.sync_api.sync_playwright") as sync_pw:
            opened, actual_page, token = multi_draft_builder._open_authenticated_edge_cdp(
                "guoke_lowcarbon", "国科低碳视界"
            )
        self.assertIs(opened, session)
        self.assertIs(actual_page, page)
        self.assertEqual(token, "123456")
        open_session.assert_called_once()
        sync_pw.assert_not_called()

    def test_open_authenticated_edge_cdp_disconnects_when_token_unavailable(self):
        page = _FakePage(url="https://mp.weixin.qq.com/cgi-bin/home")
        page.evaluate = lambda _s: ""
        session = _FakeSession(page)
        with patch("scripts.edge_cdp.open_account_session", return_value=session), \
             patch("scripts.edge_cdp.load_browser_config", return_value={}), \
             patch("scripts.edge_cdp.resolve_cdp_endpoint", return_value="http://127.0.0.1:9222"):
            with self.assertRaisesRegex(RuntimeError, "No authenticated WeChat session token"):
                multi_draft_builder._open_authenticated_edge_cdp("guoke_lowcarbon", "国科低碳视界")
        self.assertTrue(session.disconnected)


if __name__ == "__main__":
    unittest.main()
