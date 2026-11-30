from __future__ import annotations

import ast
import unittest
from pathlib import Path


def _load_extract_meta_from_markdown():
    """Load the pure helper without importing the side-effectful pipeline entry module."""
    project_root = Path(__file__).resolve().parents[1]
    source_path = project_root / "scripts" / "run_daily_draft.py"
    tree = ast.parse(source_path.read_text(encoding="utf-8"), filename=str(source_path))
    function = next(
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "extract_meta_from_markdown"
    )
    module = ast.Module(body=[function], type_ignores=[])
    namespace = {
        "truncate_wechat_title": lambda title, limit: title[:limit],
    }
    exec(compile(module, str(source_path), "exec"), namespace)
    return namespace["extract_meta_from_markdown"]


class ArticleMarkdownExtractionTests(unittest.TestCase):
    def test_first_blockquote_seeds_digest_without_being_removed_from_body(self):
        extract = _load_extract_meta_from_markdown()
        introduction = "这是一段完整的引言内容。" * 20
        markdown = (
            "# 测试标题\n"
            "<!-- COLLECTION_PILLAR_ID: literature_translation -->\n"
            f"> {introduction}\n"
            "\n"
            "## 正文\n"
            "后续正文必须保留。"
        )

        title, digest, body = extract(markdown, "备用标题")

        self.assertEqual(title, "测试标题")
        self.assertEqual(digest, introduction[:120])
        self.assertIn(f"> {introduction}", body)
        self.assertIn("后续正文必须保留。", body)


if __name__ == "__main__":
    unittest.main()
