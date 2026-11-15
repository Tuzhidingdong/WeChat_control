from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import multi_draft_builder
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


class DraftOverwriteProtectionTests(unittest.TestCase):
    def _sample_articles(self):
        return [
            {
                "slot": 1,
                "title": "主篇测试标题",
                "digest": "摘要",
                "html_body": (
                    "<p>正文</p>"
                    '<img src="https://mmbiz.qpic.cn/mmbiz_png/fig1/0">'
                    '<img src="https://mmbiz.qpic.cn/mmbiz_png/fig2/0">'
                ),
                "file_id": "1001",
                "cdn_url": "https://mmbiz.qpic.cn/mmbiz_png/cover1/0",
                "cover_name": "cover_head_guoke_test_20261114_v2.png",
                "pillar_id": "literature_manuscript",
            },
            {
                "slot": 2,
                "title": "次篇测试标题2",
                "digest": "摘要2",
                "html_body": "<p>正文2</p>",
                "file_id": "1002",
                "cdn_url": "https://mmbiz.qpic.cn/mmbiz_png/cover2/0",
                "cover_name": "cover_sub_guoke_s2_test_20261114.png",
                "pillar_id": "scientific_ml",
            },
            {
                "slot": 3,
                "title": "次篇测试标题3",
                "digest": "摘要3",
                "html_body": "<p>正文3</p>",
                "file_id": "1003",
                "cdn_url": "https://mmbiz.qpic.cn/mmbiz_png/cover3/0",
                "cover_name": "cover_sub_guoke_s3_test_20261114.png",
                "pillar_id": "computational_chemistry",
            },
            {
                "slot": 4,
                "title": "次篇测试标题4",
                "digest": "摘要4",
                "html_body": "<p>正文4</p>",
                "file_id": "1004",
                "cdn_url": "https://mmbiz.qpic.cn/mmbiz_png/cover4/0",
                "cover_name": "cover_sub_guoke_s4_test_20261114.png",
                "pillar_id": "scientific_agents",
            },
        ]

    def test_update_appmsgid_is_blocked_unless_explicitly_authorized(self):
        from scripts.delivery_safety import DeliverySafetyError

        with self.assertRaisesRegex(DeliverySafetyError, "sub=update"):
            multi_draft_builder.build_multi_article_draft(
                "guoke_lowcarbon",
                self._sample_articles(),
                update_appmsgid="100000461",
                skip_collections=True,
            )

    def test_normal_create_enforces_sub_create_isnew_1_and_blocks_duplicate_fingerprint(self):
        import sys
        import types
        from scripts.delivery_safety import DraftDeliveryLedger

        captured_payloads = []
        open_calls = []

        class FakeCreatePage:
            def evaluate(self, _script, payload):
                captured_payloads.append(payload)
                return {"base_resp": {"ret": 0}, "appMsgId": "999001"}

        class FakeCtx:
            def close(self):
                pass

        class Manager:
            def __enter__(self):
                return object()
            def __exit__(self, *_args):
                return False

        fake_sync = types.ModuleType("playwright.sync_api")
        fake_sync.sync_playwright = lambda: Manager()
        fake_pkg = types.ModuleType("playwright")
        fake_pkg.__path__ = []

        def fake_open(_pw, _profile, _key, _label):
            open_calls.append(_key)
            return FakeCtx(), FakeCreatePage(), "tok-123"

        articles = self._sample_articles()
        with tempfile.TemporaryDirectory() as temp:
            ledger_path = Path(temp) / "ledger.json"
            with patch.dict(sys.modules, {"playwright": fake_pkg, "playwright.sync_api": fake_sync}), \
                 patch("scripts.multi_draft_builder.DraftDeliveryLedger", side_effect=lambda: DraftDeliveryLedger(ledger_path)), \
                 patch("scripts.multi_draft_builder.check_duplicate", return_value=(False, "")), \
                 patch("scripts.multi_draft_builder.ensure_publication_footer", side_effect=lambda html, acc, pid: (html, {"pillar_id": pid})), \
                 patch("scripts.multi_draft_builder.record_draft_batch"), \
                 patch("scripts.multi_draft_builder._open_authenticated_context", side_effect=fake_open), \
                 patch("scripts.multi_draft_builder._readback_headless_draft", return_value={
                     "verified": True,
                     "appmsgid": "999001",
                     "matched_title_count": 4,
                     "expected_titles": [a["title"] for a in articles],
                     "backend_cards": ["card"],
                     "screenshot": "shot.png",
                 }):
                first = multi_draft_builder.build_multi_article_draft(
                    "guoke_lowcarbon", articles, skip_collections=True
                )
                second = multi_draft_builder.build_multi_article_draft(
                    "guoke_lowcarbon", articles, skip_collections=True
                )

            self.assertEqual(len(captured_payloads), 1)
            self.assertEqual(captured_payloads[0]["sub_act"], "create")
            self.assertEqual(captured_payloads[0]["is_new"], "1")
            self.assertEqual(captured_payloads[0]["update_id"], "")
            self.assertEqual(len(open_calls), 1)
            self.assertEqual(first["appmsgid"], "999001")
            self.assertTrue(second["reused_delivery_record"])
            self.assertTrue(second["duplicate_blocked"])
            self.assertEqual(second["appmsgid"], "999001")

    def test_network_error_records_outcome_unknown_and_blocks_retry(self):
        import sys
        import types
        from scripts.delivery_safety import DeliveryOutcomeUnknown, DraftDeliveryLedger

        class FailingPage:
            def evaluate(self, _script, _payload):
                raise RuntimeError("network reset")

        class FakeCtx:
            def close(self):
                pass

        class Manager:
            def __enter__(self):
                return object()
            def __exit__(self, *_args):
                return False

        fake_sync = types.ModuleType("playwright.sync_api")
        fake_sync.sync_playwright = lambda: Manager()
        fake_pkg = types.ModuleType("playwright")
        fake_pkg.__path__ = []

        articles = self._sample_articles()
        with tempfile.TemporaryDirectory() as temp:
            ledger_path = Path(temp) / "ledger.json"
            with patch.dict(sys.modules, {"playwright": fake_pkg, "playwright.sync_api": fake_sync}), \
                 patch("scripts.multi_draft_builder.DraftDeliveryLedger", side_effect=lambda: DraftDeliveryLedger(ledger_path)), \
                 patch("scripts.multi_draft_builder.check_duplicate", return_value=(False, "")), \
                 patch("scripts.multi_draft_builder.ensure_publication_footer", side_effect=lambda html, acc, pid: (html, {"pillar_id": pid})), \
                 patch("scripts.multi_draft_builder._open_authenticated_context", return_value=(FakeCtx(), FailingPage(), "tok-123")):
                with self.assertRaises(DeliveryOutcomeUnknown):
                    multi_draft_builder.build_multi_article_draft(
                        "guoke_lowcarbon", articles, skip_collections=True
                    )
                with self.assertRaises(DeliveryOutcomeUnknown):
                    multi_draft_builder.build_multi_article_draft(
                        "guoke_lowcarbon", articles, skip_collections=True
                    )
            saved = json.loads(ledger_path.read_text(encoding="utf-8"))
            entry = next(iter(saved["deliveries"].values()))
            self.assertEqual(entry["state"], "OUTCOME_UNKNOWN")

    def test_two_accounts_produce_distinct_fingerprints_and_isolated_profiles(self):
        from scripts.delivery_safety import build_delivery_fingerprint

        articles_a = self._sample_articles()
        articles_b = [
            {**item, "title": item["title"] + "（成核生长版）"}
            for item in self._sample_articles()
        ]
        fp_a = build_delivery_fingerprint("guoke_lowcarbon", articles_a)
        fp_b = build_delivery_fingerprint("research_subscription", articles_b)
        self.assertNotEqual(fp_a, fp_b)

        accounts_cfg = json.loads((Path(__file__).resolve().parents[1] / "config" / "accounts.json").read_text(encoding="utf-8"))
        accounts_dict = accounts_cfg.get("accounts", accounts_cfg)
        acc_a = accounts_dict["guoke_lowcarbon"]
        acc_b = accounts_dict["research_subscription"]
        prof_a = Path(acc_a.get("profile_dir") or "data/browser-profiles/guoke_lowcarbon").resolve()
        prof_b = Path(acc_b.get("profile_dir") or "data/browser-profiles/research_subscription").resolve()
        self.assertNotEqual(prof_a, prof_b)


if __name__ == "__main__":
    unittest.main()
