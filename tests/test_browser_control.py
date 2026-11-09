import tempfile
import unittest
from pathlib import Path

from scripts.browser_control import (
    BrowserStageError, CircuitBreaker, normalize_text, validate_article_html, validate_editor_url, verify_account_identity
)


class BrowserControlTests(unittest.TestCase):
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
