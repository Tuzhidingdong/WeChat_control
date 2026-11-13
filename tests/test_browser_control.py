import tempfile
import unittest
from pathlib import Path

from scripts.browser_control import (
    BrowserStageError, CircuitBreaker, normalize_text, validate_article_html, validate_editor_url, verify_account_identity, editor_has_unsaved_content, assert_editor_empty, assert_text_readback, assert_exact_readback, present_save_markers, browser_draft_attempt_path, ensure_browser_draft_not_attempted, write_browser_draft_attempt, needs_human, classify_auth_state, safe_auth_snapshot, _read_configured_account_identity, _redact_auth_text
)


class BrowserControlTests(unittest.TestCase):
    def test_login_page_text_overrides_home_path_and_token(self):
        snapshots = [
            {
                "url": "https://mp.weixin.qq.com/cgi-bin/home?t=home/index&token=123456",
                "bodyText": "使用账号登录\n登录\n微信扫一扫，选择公众号平台账号登录",
            },
            {
                "url": "https://mp.weixin.qq.com/cgi-bin/home?token=abcdef",
                "bodyText": "微信扫码登录",
            },
        ]
        for snapshot in snapshots:
            with self.subTest(url=snapshot["url"]):
                state, _reason = classify_auth_state(
                    snapshot, "国科低碳视界", "国科低碳视界"
                )
                self.assertEqual(state, "login_required")
                self.assertTrue(needs_human(snapshot))

    def test_token_or_home_path_without_identity_is_unknown(self):
        snapshot = {
            "url": "https://mp.weixin.qq.com/cgi-bin/home?t=home/index&token=123456",
            "bodyText": "公众号首页",
        }
        self.assertFalse(needs_human(snapshot))
        self.assertEqual(
            classify_auth_state(snapshot, "国科低碳视界"),
            ("unknown", "account_identity_not_visible"),
        )

    def test_authenticated_home_requires_exact_configured_account_identity(self):
        snapshot = {
            "url": "https://mp.weixin.qq.com/cgi-bin/home?t=home/index&token=123456",
            "bodyText": "公众号首页",
        }
        self.assertEqual(
            classify_auth_state(snapshot, "国科低碳视界", "国科低碳视界"),
            ("authenticated", "configured_account_identity_match"),
        )

    def test_wrong_account_identity_is_unknown(self):
        snapshot = {
            "url": "https://mp.weixin.qq.com/cgi-bin/home?t=home/index&token=123456",
            "bodyText": "公众号首页",
        }
        self.assertEqual(
            classify_auth_state(snapshot, "国科低碳视界", "成核生长"),
            ("unknown", "account_identity_mismatch"),
        )

    def test_generic_qr_code_word_does_not_mean_login_required(self):
        snapshot = {
            "url": "https://mp.weixin.qq.com/cgi-bin/home",
            "bodyText": "公众号首页\n二维码素材管理",
        }
        self.assertFalse(needs_human(snapshot))
        self.assertEqual(
            classify_auth_state(snapshot, "国科低碳视界"),
            ("unknown", "account_identity_not_visible"),
        )

    def test_generic_verification_word_alone_does_not_mean_login_required(self):
        snapshot = {
            "url": "https://mp.weixin.qq.com/cgi-bin/home",
            "bodyText": "公众号首页\n素材说明中包含验证码一词",
        }
        self.assertFalse(needs_human(snapshot))
        self.assertEqual(
            classify_auth_state(snapshot, "国科低碳视界"),
            ("unknown", "account_identity_not_visible"),
        )

    def test_cdp_status_never_launches_persistent_profile_or_login_window(self):
        from unittest.mock import patch
        from scripts import browser_control

        account = {"display_name": "??????", "key": "guoke_lowcarbon"}
        with patch("scripts.browser_control.load_account", return_value=account), \
             patch("scripts.browser_control._load_browser_config", return_value={"selectors": {"account_name": ".a"}}), \
             patch("scripts.edge_cdp.resolve_cdp_endpoint", return_value="http://127.0.0.1:9222"), \
             patch("scripts.edge_cdp.check_cdp_endpoint", return_value={"available": False, "error_type": "OSError", "error": "refused", "user_action": "enable cdp"}), \
             patch("playwright.sync_api.sync_playwright") as sync_pw:
            code = browser_control.run_status("guoke_lowcarbon", None, False, False, None)
        self.assertNotEqual(code, 0)
        sync_pw.assert_not_called()


    def test_account_identity_reader_requires_unique_visible_selector(self):
        class Locator:
            def __init__(self, count=1, visible=True, value="国科低碳视界"):
                self._count = count
                self._visible = visible
                self._value = value

            def count(self):
                return self._count

            def is_visible(self):
                return self._visible

            def evaluate(self, _script):
                return self._value

        class Page:
            def __init__(self, locator):
                self._locator = locator

            def locator(self, _selector):
                return self._locator

        self.assertEqual(
            _read_configured_account_identity(
                Page(Locator()), ".account-name"
            ),
            ("国科低碳视界", None),
        )
        self.assertEqual(
            _read_configured_account_identity(
                Page(Locator(count=2)), ".account-name"
            ),
            (None, "account_name_selector_not_unique"),
        )
        self.assertEqual(
            _read_configured_account_identity(
                Page(Locator(visible=False)), ".account-name"
            ),
            (None, "account_name_selector_not_visible"),
        )
        self.assertEqual(
            _read_configured_account_identity(Page(Locator()), ""),
            (None, "account_name_selector_not_configured"),
        )

    def test_auth_diagnostic_redaction_covers_query_delimiters_and_exceptions(self):
        value = "https://mp.weixin.qq.com/?token=secret&lang=zh_CN access_token:another-secret"
        redacted = _redact_auth_text(value, 500)
        self.assertNotIn("secret", redacted)
        self.assertNotIn("another-secret", redacted)
        self.assertIn("[REDACTED]", redacted)

    def test_safe_auth_snapshot_removes_url_query_and_token_like_text(self):
        snapshot = {
            "url": "https://mp.weixin.qq.com/cgi-bin/home?token=secret-value&lang=zh_CN",
            "title": "公众号首页",
            "bodyText": "当前 token=body-secret-value",
            "dialogs": ["access_token:dialog-secret-value"],
        }
        safe = safe_auth_snapshot(snapshot)
        self.assertEqual(safe["url"], "https://mp.weixin.qq.com/cgi-bin/home")
        self.assertNotIn("secret-value", safe["url"])
        self.assertNotIn("body-secret-value", safe["bodyText"])
        self.assertNotIn("dialog-secret-value", safe["dialogs"][0])
        self.assertIn("[REDACTED]", safe["bodyText"])
        self.assertIn("[REDACTED]", safe["dialogs"][0])

    def test_circuit_breaker_allows_two_retries_then_opens(self):
        breaker = CircuitBreaker(max_retries=2)
        calls = []
        def fail():
            calls.append(1)
            raise RuntimeError("selector timeout")
        with self.assertRaises(BrowserStageError) as caught:
            breaker.run("fill_title", "#title", fail)
        self.assertEqual(len(calls), 3)
        self.assertEqual(caught.exception.attempts, 3)
        self.assertEqual(caught.exception.stage, "fill_title")

    def test_non_retryable_action_is_attempted_once(self):
        breaker = CircuitBreaker(max_retries=2)
        calls = []
        def fail():
            calls.append(1)
            raise RuntimeError("upload timeout")
        with self.assertRaises(BrowserStageError):
            breaker.run("upload", "input[type=file]", fail, retryable=False)
        self.assertEqual(len(calls), 1)

    def test_editor_url_must_be_official_wechat_origin(self):
        self.assertEqual(validate_editor_url("https://mp.weixin.qq.com/cgi-bin/appmsg"), "https://mp.weixin.qq.com/cgi-bin/appmsg")
        with self.assertRaises(ValueError):
            validate_editor_url("https://example.org/editor")
        with self.assertRaises(ValueError):
            validate_editor_url("http://mp.weixin.qq.com/editor")
        with self.assertRaises(ValueError):
            validate_editor_url("https://mp.weixin.qq.com:8443/editor")

    def test_account_identity_must_match_local_account_config(self):
        verify_account_identity("My Research Account", "My Research Account")
        with self.assertRaises(RuntimeError):
            verify_account_identity("My Research Account", "Other Account")
        with self.assertRaises(ValueError):
            verify_account_identity("Replace with your account name", "My Research Account")

    def test_editor_dirty_guard_detects_title_body_and_dirty_marker(self):
        self.assertFalse(editor_has_unsaved_content({"form_title":{"value":""},"body":{"text":""}}))
        self.assertTrue(editor_has_unsaved_content({"form_title":{"value":"unsaved"},"body":{"text":""}}))
        self.assertTrue(editor_has_unsaved_content({"form_title":{"value":""},"body":{"text":"draft"}}))
        self.assertTrue(editor_has_unsaved_content({"dirty_visible":True}))

    def test_assert_editor_empty_blocks_unsaved_content(self):
        assert_editor_empty({"form_title":{"value":""},"body":{"text":""}})
        with self.assertRaises(RuntimeError):
            assert_editor_empty({"form_title":{"value":"changed"},"body":{"text":""}})

    def test_readback_gate_and_stale_save_marker_detection(self):
        assert_text_readback("A long paragraph", "A long paragraph", "body")
        with self.assertRaises(RuntimeError):
            assert_text_readback("expected content", "different content", "body")
        self.assertEqual(present_save_markers("old saved toast", ["saved", "done"]), ["saved"])
        self.assertEqual(present_save_markers("nothing yet", ["saved", "done"]), [])

    def test_exact_readback_rejects_extra_metadata_characters(self):
        assert_exact_readback("Research Lab", "Research Lab", "author")
        with self.assertRaises(RuntimeError):
            assert_exact_readback("Research Lab", "Research Lab X", "author")

    def test_browser_draft_ledger_blocks_duplicate_and_unknown_outcomes(self):
        with tempfile.TemporaryDirectory() as temp:
            from unittest.mock import patch
            base = browser_draft_attempt_path("account-a", "Title", "<p>Body</p>")
            path = Path(temp) / base.name
            ensure_browser_draft_not_attempted(path)
            write_browser_draft_attempt(path, "editing_started", "account-a", "Title", "<p>Body</p>")
            with self.assertRaises(RuntimeError):
                ensure_browser_draft_not_attempted(path)
            write_browser_draft_attempt(path, "editing_interrupted", "account-a", "Title", "<p>Body</p>")
            with self.assertRaises(RuntimeError):
                ensure_browser_draft_not_attempted(path)
            write_browser_draft_attempt(path, "submitting", "account-a", "Title", "<p>Body</p>")
            with self.assertRaises(RuntimeError):
                ensure_browser_draft_not_attempted(path)
            write_browser_draft_attempt(path, "outcome_unknown", "account-a", "Title", "<p>Body</p>")
            with self.assertRaises(RuntimeError):
                ensure_browser_draft_not_attempted(path)
            write_browser_draft_attempt(path, "draft_saved_ui_confirmed", "account-a", "Title", "<p>Body</p>")
            with self.assertRaises(RuntimeError):
                ensure_browser_draft_not_attempted(path)

    def test_browser_draft_ledger_key_includes_account_and_article_content(self):
        one = browser_draft_attempt_path("account-a", "Title", "<p>A</p>")
        self.assertNotEqual(one, browser_draft_attempt_path("account-b", "Title", "<p>A</p>"))
        self.assertNotEqual(one, browser_draft_attempt_path("account-a", "Title", "<p>B</p>"))

    def test_normalize_text_collapses_layout_whitespace(self):
        self.assertEqual(normalize_text("A\n  B\tC"), "A B C")

    def test_rejects_active_html_and_untrusted_remote_images(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(ValueError):
                validate_article_html("<script>alert(1)</script>", Path(temp))
            with self.assertRaises(ValueError):
                validate_article_html('<img src="https://example.org/a.png">', Path(temp))

    def test_valid_local_image_is_returned_for_direct_upload(self):
        with tempfile.TemporaryDirectory() as temp:
            image = Path(temp) / "plot.png"
            image.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 16)
            html = '<p>Figure</p><img alt="plot" src="" data-local-path="plot.png">'
            self.assertEqual(validate_article_html(html, Path(temp)), [image.resolve()])

    def test_rejects_image_at_or_above_one_mib(self):
        with tempfile.TemporaryDirectory() as temp:
            image = Path(temp) / "plot.png"
            image.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * (1024 * 1024))
            html = '<img alt="plot" src="" data-local-path="plot.png">'
            with self.assertRaises(ValueError):
                validate_article_html(html, Path(temp))


if __name__ == "__main__":
    unittest.main()
