import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "scripts"))

import browser_control as bc  # noqa: E402


def _make_mock_page(elements: list[tuple[bool, str]]):
    """Create a mock Page whose .locator(sel) returns `elements` as (is_visible, text)."""
    page = MagicMock()
    loc = MagicMock()
    loc.count.return_value = len(elements)

    def _nth(idx: int):
        item = MagicMock()
        vis, txt = elements[idx]
        item.is_visible.return_value = vis
        item.evaluate.return_value = txt
        return item

    loc.nth.side_effect = _nth
    page.locator.return_value = loc
    return page


class TestSessionPreflightSelector(unittest.TestCase):
    def test_1_multiple_dom_matches_one_visible_succeeds(self):
        page = _make_mock_page([
            (False, "隐藏模板账号"),
            (True, "国科低碳视界"),
        ])
        observed, err = bc._read_configured_account_identity(page, ".weui-desktop-account__info")
        self.assertIsNone(err)
        self.assertEqual(observed, "国科低碳视界")

    def test_2_multiple_visible_matches_blocks(self):
        page = _make_mock_page([
            (True, "国科低碳视界"),
            (True, "成核生长"),
        ])
        observed, err = bc._read_configured_account_identity(page, ".weui-desktop-account__info")
        self.assertIsNone(observed)
        self.assertEqual(err, "account_name_selector_not_unique")

    def test_3_missing_token_still_blocks(self):
        state, reason = bc.classify_auth_state(
            {"url": "https://mp.weixin.qq.com/", "token_present": False},
            expected_account="国科低碳视界",
            observed_account=None,
        )
        self.assertNotEqual(state, "authenticated")

    def test_4_valid_token_and_matching_identity_authenticates(self):
        state, reason = bc.classify_auth_state(
            {"url": "https://mp.weixin.qq.com/cgi-bin/home?t=home/index&token=123456", "token_present": True},
            expected_account="国科低碳视界",
            observed_account="国科低碳视界",
        )
        self.assertEqual(state, "authenticated")
        self.assertEqual(reason, "configured_account_identity_match")

    def test_5_cross_account_identity_mismatch_blocks(self):
        state, reason = bc.classify_auth_state(
            {"url": "https://mp.weixin.qq.com/cgi-bin/home?t=home/index&token=123456", "token_present": True},
            expected_account="国科低碳视界",
            observed_account="成核生长",
        )
        self.assertEqual(state, "unknown")
        self.assertEqual(reason, "account_identity_mismatch")

    def test_6_zero_visible_elements_blocks(self):
        page = _make_mock_page([
            (False, "国科低碳视界"),
        ])
        observed, err = bc._read_configured_account_identity(page, ".weui-desktop-account__info")
        self.assertIsNone(observed)
        self.assertEqual(err, "account_name_selector_not_visible")


if __name__ == "__main__":
    unittest.main()
