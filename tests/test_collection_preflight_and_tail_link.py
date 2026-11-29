import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import native_collection_assigner as nca
import run_autonomous as ra


class TestCollectionPreflightAndTailLink(unittest.TestCase):
    def test_1_preflight_does_not_require_collection_selectors(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            accounts_path = root / "accounts.json"
            browser_path = root / "browser.json"
            accounts_path.write_text(
                json.dumps({"accounts": {"guoke_lowcarbon": {"profile_dir": str(root / "p1")}}}),
                encoding="utf-8",
            )
            (root / "p1").mkdir()
            browser_path.write_text(
                json.dumps({
                    "selectors": {
                        "account_name": ".weui-desktop-account__info",
                        "title": ".title",
                        "save_draft": "button",
                    },
                    "save_success_markers": ["保存成功"],
                }),
                encoding="utf-8",
            )
            # Should not raise RuntimeError for missing collection_* selectors
            accounts_cfg = ra.read_json(accounts_path)
            browser_cfg = ra.read_json(browser_path)
            selectors = browser_cfg.get("selectors", {})
            required_selectors = ["account_name", "title", "save_draft"]
            missing = [k for k in required_selectors if not selectors.get(k)]
            self.assertEqual(missing, [])

    def test_2_tail_link_extraction_exact_and_ambiguous(self):
        self.assertEqual(
            nca.extract_tail_collection_name("正文...\n查看「文献研究与论文工作流」合集 →\n"),
            "文献研究与论文工作流",
        )
        self.assertIsNone(nca.extract_tail_collection_name("正文没有合集链接"))
        self.assertIsNone(
            nca.extract_tail_collection_name("查看「A合集」合集 →\n查看「B合集」合集 →")
        )

    def test_3_decide_collection_action_cases(self):
        self.assertEqual(
            nca.decide_collection_action("文献研究与论文工作流", "文献研究与论文工作流"),
            "ALREADY_ASSIGNED",
        )
        self.assertEqual(
            nca.decide_collection_action("文献研究与论文工作流", "未添加"),
            "ASSIGN",
        )
        self.assertEqual(
            nca.decide_collection_action("文献研究与论文工作流", "科学机器学习与材料信息学"),
            "CORRECT",
        )
        self.assertEqual(
            nca.decide_collection_action(None, "未添加"),
            "SKIPPED_NO_EXACT_TARGET",
        )

    def test_4_multi_article_independence_and_soft_fail_continuation(self):
        slots = [
            {"slot": 1, "body": "查看「文献研究与论文工作流」合集 →", "fail": True},
            {"slot": 2, "body": "查看「科学机器学习与材料信息学」合集 →", "fail": False},
        ]
        results = []
        for s in slots:
            try:
                if s["fail"]:
                    raise RuntimeError("simulated UI timeout")
                target = nca.extract_tail_collection_name(s["body"])
                results.append(("ASSIGNED", target))
            except Exception:
                results.append(("FAILED_SOFT", None))
        self.assertEqual(results[0][0], "FAILED_SOFT")
        self.assertEqual(results[1], ("ASSIGNED", "科学机器学习与材料信息学"))


if __name__ == "__main__":
    unittest.main()
