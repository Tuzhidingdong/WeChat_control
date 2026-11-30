from __future__ import annotations

import io
import json
import tempfile
import unittest
from pathlib import Path
from contextlib import redirect_stdout, redirect_stderr
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

from scripts.delivery_safety import DraftDeliveryLedger
from scripts.native_collection_assigner import (
    NativeCollectionAssignmentError,
    _targets_from_record,
    album_id_from_url,
    assign_native_collections_on_page,
    build_collection_targets,
    build_editor_url,
    _read_session_token,
    run_repair,
)


class NativeCollectionAssignerTests(unittest.TestCase):
    def test_album_id_is_read_from_valid_public_album_url(self):
        self.assertEqual(
            album_id_from_url(
                "https://mp.weixin.qq.com/mp/appmsgalbum?__biz=abc&action=getalbum&album_id=123"
            ),
            "123",
        )

    def test_album_url_with_wrong_host_or_missing_id_is_rejected(self):
        for value in (
            "https://example.com/mp/appmsgalbum?album_id=123",
            "https://mp.weixin.qq.com/mp/appmsgalbum?__biz=abc",
            "https://mp.weixin.qq.com/mp/appmsgalbum?__biz=abc&album_id=1&album_id=2",
        ):
            with self.subTest(value=value), self.assertRaises(NativeCollectionAssignmentError):
                album_id_from_url(value)

    def test_collection_repair_never_creates_a_missing_persistent_profile(self):
        class Ledger:
            def __init__(self):
                self.transitions = []
            def find_by_appmsgid(self, _account, _appmsgid):
                return {"key": "ledger-key", "record": {"state": "COLLECTION_PENDING"}}
            def transition(self, *args, **kwargs):
                self.transitions.append((args, kwargs))

        with tempfile.TemporaryDirectory() as temp:
            profile = Path(temp) / "missing-existing-profile"
            ledger = Ledger()
            output = io.StringIO()
            with patch("scripts.native_collection_assigner.DraftDeliveryLedger", return_value=ledger), \
                 patch("scripts.native_collection_assigner._targets_from_record", return_value=[{"slot": 1}]), \
                 patch("scripts.native_collection_assigner.load_account", return_value={
                     "profile_dir": str(profile), "display_name": "国科低碳视界"
                 }), redirect_stderr(output):
                result = run_repair("guoke_lowcarbon", "998877", ledger_path=Path(temp) / "ledger.json")
            self.assertEqual(result, 2)
            self.assertFalse(profile.exists())
            self.assertIn("will not create or replace a browser profile", output.getvalue())
            self.assertTrue(ledger.transitions)

    def test_collection_settings_follow_next_then_more_settings_then_picker(self):
        from scripts.native_collection_assigner import _open_collection_settings

        events = []
        class Locator:
            def __init__(self, name):
                self.name = name
            def count(self):
                return 1
            def is_visible(self):
                return True
            def is_enabled(self):
                return True
            def click(self, **_kwargs):
                events.append("click:" + self.name)
            def wait_for(self, **_kwargs):
                events.append("wait:" + self.name)

        class Page:
            def locator(self, selector):
                return Locator(selector)

        _open_collection_settings(Page(), {
            "collection_next_step": "next",
            "more_settings": "more",
            "collection_open": "collection",
        }, {"slot": 1})
        self.assertEqual(events, [
            "wait:next", "click:next", "wait:more", "click:more", "wait:collection"
        ])

    def test_confirmed_default_labels_are_used_when_local_selectors_are_blank(self):
        from scripts.native_collection_assigner import _open_collection_settings

        events = []
        class Locator:
            def __init__(self, selector):
                self.selector = selector
            def count(self):
                return 1
            def is_visible(self):
                return True
            def is_enabled(self):
                return True
            def click(self, **_kwargs):
                events.append(self.selector)
            def wait_for(self, **_kwargs):
                events.append("wait:" + self.selector)

        class Page:
            def locator(self, selector):
                return Locator(selector)

        _open_collection_settings(Page(), {
            "collection_next_step": "",
            "more_settings": "",
            "collection_open": "collection",
        }, {"slot": 1})
        self.assertEqual(events, [
            'wait::text-is("下一步")', ':text-is("下一步")',
            'wait::text-is("更多设置")', ':text-is("更多设置")',
            "wait:collection",
        ])

    def test_collection_settings_missing_selector_fails_closed(self):
        from scripts.native_collection_assigner import _open_collection_settings

        class Page:
            def locator(self, selector):
                raise AssertionError("must not inspect a missing selector")

        for selectors in (
            {"more_settings": "more", "collection_open": "collection"},
            {"collection_next_step": "next", "collection_open": "collection"},
        ):
            with self.subTest(selectors=selectors), self.assertRaises(NativeCollectionAssignmentError):
                _open_collection_settings(Page(), selectors, {"slot": 1})

    def test_dropdown_selects_only_the_exact_option_and_confirms_it(self):
        from scripts.native_collection_assigner import _select_one_collection

        events = []

        class Selected:
            value = "未添加"
            def count(self):
                return 1
            def is_visible(self):
                return True
            def is_enabled(self):
                return True
            def evaluate(self, _script):
                return self.value

        selected = Selected()

        class Candidate:
            def count(self):
                return 1
            def is_visible(self):
                return True
            def is_enabled(self):
                return True
            def evaluate(self, _script):
                return "科研数据"
            def wait_for(self, **_kwargs):
                pass
            def click(self, **_kwargs):
                events.append("choose:科研数据")
                selected.value = "科研数据"

        candidate = Candidate()

        class CandidateSet:
            first = candidate
            def filter(self, **_kwargs):
                return self
            def all(self):
                return [candidate]

        class Locator:
            def __init__(self, name):
                self.name = name
            def count(self):
                return 1
            def is_visible(self):
                return True
            def is_enabled(self):
                return True
            def evaluate(self, _script):
                return selected.value
            def click(self, **_kwargs):
                events.append("click:" + self.name)
            def fill(self, value, **_kwargs):
                events.append("search:" + value)
            def wait_for(self, **_kwargs):
                events.append("wait:" + self.name)
            @property
            def first(self):
                return candidate
            def all(self):
                return [candidate]
            def filter(self, **_kwargs):
                return CandidateSet()

        class Page:
            def locator(self, selector):
                if selector == "option":
                    return CandidateSet()
                return Locator(selector)
            def wait_for_function(self, _script, arg=None, **_kwargs):
                self.expected = arg["expected"]
                self.asserted = selected.value

        page = Page()
        _select_one_collection(
            page,
            {
                "collection_selected": "selected",
                "collection_open": "open",
                "collection_search": "search",
                "collection_option": "option",
                "collection_confirm": "confirm",
            },
            {"slot": 1, "collection_name": "科研数据"},
            "未添加",
        )
        self.assertEqual(page.expected, "科研数据")
        self.assertEqual(page.asserted, "科研数据")
        self.assertEqual(events, [
            "click:open", "wait:search", "search:科研数据",
            "choose:科研数据", "wait:confirm", "click:confirm",
        ])

    def test_slot_error_stops_before_navigating_to_later_articles(self):
        selectors = {
            "account_name": ".account", "title": ".title",
            "collection_article_item": ".article", "collection_open": ".open",
            "collection_search": ".search", "collection_option": ".option",
            "collection_confirm": ".confirm", "collection_selected": ".selected",
            "save_draft": ".save",
        }

        class FakeLocator:
            def count(self):
                return 0

        class FakePage:
            url = ""

            def goto(self, url, **_kwargs):
                self.url = url

            def wait_for_timeout(self, _milliseconds):
                pass

            def locator(self, _selector):
                return FakeLocator()

        with tempfile.TemporaryDirectory() as temp:
            config_path = Path(temp) / "browser.json"
            config_path.write_text(json.dumps({
                "selectors": selectors,
                "collection_unassigned_text": "未添加",
                "save_success_markers": ["已保存"],
            }), encoding="utf-8")
            page = FakePage()
            targets = [
                {"slot": 1, "title": "文章一", "collection_name": "合集一"},
                {"slot": 2, "title": "文章二", "collection_name": "合集二"},
            ]
            with patch(
                "scripts.native_collection_assigner.build_editor_url",
                return_value="https://mp.weixin.qq.com/cgi-bin/appmsg?action=edit&appmsgid=123",
            ), patch(
                "scripts.native_collection_assigner._verify_account"
            ), patch(
                "scripts.native_collection_assigner._current_article",
                side_effect=RuntimeError("picker dialog still open"),
            ) as current_article, patch(
                "scripts.native_collection_assigner._capture_collection_diagnostic",
                return_value=None,
            ):
                with self.assertRaisesRegex(NativeCollectionAssignmentError, "slot=1"):
                    assign_native_collections_on_page(
                        page,
                        account_key="guoke_lowcarbon",
                        account_display_name="国科低碳视界",
                        appmsgid="123",
                        token="123456",
                        targets=targets,
                        browser_config_path=config_path,
                    )

            self.assertEqual(current_article.call_count, 1)
            self.assertEqual(page.url.split("appmsgid=")[-1], "123")


    def test_already_correct_collection_is_idempotently_skipped(self):
        from scripts.native_collection_assigner import _select_one_collection

        class Locator:
            def __init__(self, value):
                self.value = value
                self.clicks = 0

            def count(self):
                return 1

            def is_visible(self):
                return True

            def is_enabled(self):
                return True

            def evaluate(self, _script):
                return self.value

            def click(self, **_kwargs):
                self.clicks += 1

        class Page:
            def __init__(self):
                self.selected = Locator("科研数据")
                self.lookups = []

            def locator(self, selector):
                self.lookups.append(selector)
                return self.selected

        page = Page()
        _select_one_collection(
            page,
            {"collection_selected": "[data-selected-collection]"},
            {"slot": 1, "collection_name": "科研数据"},
            "未添加",
        )
        self.assertEqual(page.lookups, ["[data-selected-collection]"])
        self.assertEqual(page.selected.clicks, 0)

    def test_different_existing_collection_is_not_silently_overwritten(self):
        from scripts.native_collection_assigner import _select_one_collection

        class Locator:
            def count(self):
                return 1

            def is_visible(self):
                return True

            def is_enabled(self):
                return True

            def evaluate(self, _script):
                return "计算化学"

        class Page:
            def __init__(self):
                self.lookups = []

            def locator(self, selector):
                self.lookups.append(selector)
                return Locator()

        page = Page()
        with self.assertRaisesRegex(NativeCollectionAssignmentError, "will not replace it"):
            _select_one_collection(
                page,
                {"collection_selected": "[data-selected-collection]"},
                {"slot": 2, "collection_name": "科研数据"},
                "未添加",
            )
        self.assertEqual(page.lookups, ["[data-selected-collection]"])

    def test_ledger_lookup_is_scoped_by_account_and_appmsgid(self):
        with tempfile.TemporaryDirectory() as temp:
            ledger = DraftDeliveryLedger(Path(temp) / "ledger.json")
            started = ledger.begin("account-a", "fingerprint-a", details={"titles": ["A"]})
            ledger.transition(started["key"], "COLLECTION_PENDING", appmsgid="12345")
            self.assertIsNone(ledger.find_by_appmsgid("account-b", "12345"))
            found = ledger.find_by_appmsgid("account-a", "12345")
            self.assertEqual(found["key"], started["key"])
            self.assertEqual(found["record"]["appmsgid"], "12345")

    def test_repair_blocks_unauthenticated_profile_without_modifying_it(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            profile = root / "profile"
            profile.mkdir()
            marker = profile / "keep.txt"
            marker.write_text("existing-profile-data", encoding="utf-8")
            browser_config = root / "browser.json"
            browser_config.write_text(json.dumps({
                "selectors": {
                    "account_name": ".a", "title": ".t", "collection_article_item": ".i",
                    "collection_open": ".o", "collection_search": ".s", "collection_option": ".opt",
                    "collection_confirm": ".c", "collection_selected": ".sel", "save_draft": ".save",
                },
                "collection_unassigned_text": "未添加",
                "save_success_markers": ["已保存"],
            }), encoding="utf-8")
            ledger_path = root / "ledger.json"
            ledger = DraftDeliveryLedger(ledger_path)
            started = ledger.begin("guoke_lowcarbon", "fp", details={"titles": ["t"], "pillar_ids": ["research_data"]})
            ledger.transition(started["key"], "COLLECTION_PENDING", appmsgid="100000433")
            output = io.StringIO()

            class FakePage:
                url = "https://mp.weixin.qq.com/"
                def goto(self, *_a, **_kw): pass
                def wait_for_timeout(self, *_a): pass

            class FakeContext:
                pages = [FakePage()]
                closed = False
                def close(self): self.closed = True

            fake_ctx = FakeContext()

            class FakeChromium:
                def launch_persistent_context(self, *_a, **_kw):
                    return fake_ctx

            class FakeManager:
                def __enter__(self):
                    return type("PW", (), {"chromium": FakeChromium()})()
                def __exit__(self, *_a):
                    return False

            with patch("scripts.native_collection_assigner._targets_from_record", return_value=[{
                "slot": 1, "title": "t", "pillar_id": "research_data",
                "collection_name": "科研数据", "collection_url": "https://mp.weixin.qq.com/mp/appmsgalbum?__biz=b&action=getalbum&album_id=1",
                "album_id": "1",
            }]), \
                 patch("scripts.native_collection_assigner.load_account", return_value={
                     "profile_dir": str(profile), "display_name": "国科低碳视界"
                 }), \
                 patch("playwright.sync_api.sync_playwright", return_value=FakeManager()), \
                 patch("scripts.browser_control.page_probe", return_value={"url": "https://mp.weixin.qq.com/", "bodyText": "微信扫一扫"}), \
                 patch("scripts.browser_control._read_configured_account_identity", return_value=(None, "account_name_selector_not_unique")), \
                 patch("scripts.browser_control.classify_auth_state", return_value=("login_required", "login_or_verification_marker")), \
                 redirect_stderr(output):
                result = run_repair(
                    "guoke_lowcarbon", "100000433",
                    browser_config=browser_config, ledger_path=ledger_path,
                )
            self.assertEqual(result, 2)
            self.assertTrue(fake_ctx.closed)
            self.assertEqual(marker.read_text(encoding="utf-8"), "existing-profile-data")
            self.assertIn("not positively authenticated", output.getvalue())


if __name__ == "__main__":
    unittest.main()
