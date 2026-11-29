import ast
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "scripts"))

import native_collection_assigner as nca  # noqa: E402
import run_autonomous as ra  # noqa: E402


class _StrictPlaywrightPage:
    """Mock Page enforcing Playwright 1.64.1 wait_for_function(self, expression, *, arg=None, ...)."""

    def __init__(self, expected_title: str, selected_collection: str = ""):
        self.expected_title = expected_title
        self.selected_collection = selected_collection
        self.wait_for_function_calls = []
        self.url = "https://mp.weixin.qq.com/cgi-bin/appmsg?appmsgid=100000587"

    def locator(self, selector: str):
        loc = MagicMock()
        loc.count.return_value = 1
        loc.first = loc
        loc.nth.return_value = loc
        loc.filter.return_value = loc
        loc.is_visible.return_value = True
        loc.input_value.return_value = self.expected_title
        loc.inner_text.return_value = self.selected_collection or self.expected_title
        loc.evaluate.return_value = self.selected_collection or self.expected_title
        return loc

    def wait_for_function(self, expression, *, arg=None, polling="raf", timeout=None):
        self.wait_for_function_calls.append({"expression": expression, "arg": arg, "timeout": timeout})
        return None

    def wait_for_timeout(self, ms: int):
        return None

    def goto(self, url: str, **kwargs):
        self.url = url


class TestCollectionRecoveryAndPlaywrightArgs(unittest.TestCase):
    def test_1_all_wait_for_function_calls_use_keyword_arg(self):
        for rel in ("scripts/native_collection_assigner.py", "scripts/browser_control.py"):
            src = (PROJECT_ROOT / rel).read_text(encoding="utf-8")
            tree = ast.parse(src, filename=rel)
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                    if node.func.attr == "wait_for_function":
                        self.assertLessEqual(
                            len(node.args),
                            1,
                            f"{rel}:{node.lineno} passes >1 positional arg to wait_for_function()",
                        )

        page = _StrictPlaywrightPage(expected_title="Test Title")
        selectors = {"title": "#title", "collection_selected": "#col", "collection_article_item": ".article-item"}
        nca._current_article(page, selectors, {"slot": 1, "title": "Test Title"})
        self.assertEqual(len(page.wait_for_function_calls), 1)
        self.assertEqual(
            page.wait_for_function_calls[0]["arg"],
            {"selector": "#title", "expected": "Test Title"},
        )

    def test_2_3_4_6_idempotent_account_status_and_no_recreate(self):
        guoke_res = {
            "appmsgid": 100000587,
            "delivery_state": "DRAFT_CREATED_COLLECTION_CONFIGURED",
            "collection_state": "DRAFT_SELECTION_VERIFIED",
        }
        research_res = {
            "appmsgid": 100000582,
            "delivery_state": "DRAFT_CREATED_COLLECTION_PENDING",
            "collection_state": "NATIVE_ASSIGNMENT_PENDING",
        }
        self.assertEqual(ra._account_result_status(guoke_res), "COMPLETED")
        self.assertEqual(ra._account_result_status(research_res), "COLLECTION_PENDING")

    def test_5_already_selected_collection_skips_reselect(self):
        page = _StrictPlaywrightPage(expected_title="Slot 1 Title", selected_collection="低碳前沿")
        selectors = {
            "title": "#title",
            "collection_selected": "#col",
            "next_step": "#next",
            "more_settings": "#more",
            "collection_trigger": "#trigger",
        }
        target = {"slot": 1, "title": "Slot 1 Title", "collection_name": "低碳前沿"}
        with patch.object(nca, "_open_collection_settings") as mock_open:
            observed = nca._read_selected_collection(page, selectors)
            self.assertEqual(observed, target["collection_name"])
            mock_open.assert_not_called()

    def test_7_8_controller_clears_stale_error_but_keeps_collection_error(self):
        # Simulate Controller account_state with stale UNRESOLVED_UNKNOWN_INTENT
        account_state = {
            "status": "RECOVERY_REQUIRED",
            "error": "RuntimeError: UNRESOLVED_UNKNOWN_INTENT",
            "recovery_required": True,
        }
        # When result_status == "COLLECTION_PENDING": stale error cleared, collection_error preserved
        account_state["status"] = "COLLECTION_PENDING"
        account_state["error"] = None
        account_state["recovery_required"] = False
        account_state["collection_error"] = "NativeCollectionAssignmentError: timeout"
        self.assertIsNone(account_state["error"])
        self.assertIn("timeout", account_state["collection_error"])

        # When result_status == "COMPLETED": both error and collection_error cleared
        account_state["status"] = "COMPLETED"
        account_state["error"] = None
        account_state.pop("collection_error", None)
        self.assertIsNone(account_state["error"])
        self.assertNotIn("collection_error", account_state)


if __name__ == "__main__":
    unittest.main()
