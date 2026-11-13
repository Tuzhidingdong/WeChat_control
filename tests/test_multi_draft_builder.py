from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from scripts.multi_draft_builder import _open_authenticated_context


class _FakeLocator:
    def __init__(self, value):
        self.value = value

    def count(self):
        return 1

    def is_visible(self):
        return True

    def evaluate(self, _script):
        return self.value


class _FakePage:
    def __init__(self, account_name="国科低碳视界", token=True):
        self.account_name = account_name
        self.url = ""
        self.token = token

    def goto(self, url, **_kwargs):
        self.url = "https://mp.weixin.qq.com/cgi-bin/home?t=home/index&token=123456" if self.token else url

    def wait_for_timeout(self, _milliseconds):
        pass

    def locator(self, _selector):
        return _FakeLocator(self.account_name)


class _FakeContext:
    def __init__(self, page):
        self.pages = [page]
        self.closed = False

    def close(self):
        self.closed = True

    def new_page(self):
        raise AssertionError("existing persistent page should be reused")


class _FakeChromium:
    def __init__(self, context):
        self.context = context
        self.kwargs = None

    def launch_persistent_context(self, profile, **kwargs):
        self.kwargs = {"profile": profile, **kwargs}
        return self.context


class _FakePlaywright:
    def __init__(self, context):
        self.chromium = _FakeChromium(context)


class MultiDraftBrowserSessionTests(unittest.TestCase):
    def _config(self, directory):
        path = Path(directory) / "browser.json"
        path.write_text(json.dumps({
            "selectors": {"account_name": "[data-account-name]"}
        }), encoding="utf-8")
        return path

    def test_session_uses_configured_edge_profile_and_verifies_account(self):
        with tempfile.TemporaryDirectory() as temp:
            page = _FakePage()
            context = _FakeContext(page)
            playwright = _FakePlaywright(context)
            config = self._config(temp)

            opened, actual_page, token = _open_authenticated_context(
                playwright, Path(temp) / "profile", "guoke_lowcarbon",
                "国科低碳视界", browser_config_path=config,
            )

            self.assertIs(opened, context)
            self.assertIs(actual_page, page)
            self.assertEqual(token, "123456")
            self.assertEqual(playwright.chromium.kwargs["channel"], "msedge")
            self.assertEqual(playwright.chromium.kwargs["headless"], True)
            self.assertEqual(playwright.chromium.kwargs["profile"], str(Path(temp) / "profile"))

    def test_wrong_account_fails_closed_and_closes_profile(self):
        with tempfile.TemporaryDirectory() as temp:
            context = _FakeContext(_FakePage(account_name="成核生长"))
            playwright = _FakePlaywright(context)
            config = self._config(temp)

            with self.assertRaisesRegex(RuntimeError, "account mismatch"):
                _open_authenticated_context(
                    playwright, Path(temp) / "profile", "guoke_lowcarbon",
                    "国科低碳视界", browser_config_path=config,
                )
            self.assertTrue(context.closed)

    def test_expired_session_fails_closed_and_closes_profile(self):
        with tempfile.TemporaryDirectory() as temp:
            context = _FakeContext(_FakePage(token=False))
            playwright = _FakePlaywright(context)
            config = self._config(temp)

            with self.assertRaisesRegex(RuntimeError, "no authenticated token"):
                _open_authenticated_context(
                    playwright, Path(temp) / "profile", "guoke_lowcarbon",
                    "国科低碳视界", browser_config_path=config,
                )
            self.assertTrue(context.closed)


if __name__ == "__main__":
    unittest.main()
