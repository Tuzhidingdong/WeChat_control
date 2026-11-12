from __future__ import annotations

import unittest

from scripts.literature_typesetter import _extract_caption_subpanels


class CaptionSubpanelExtractionTests(unittest.TestCase):
    def test_preserves_clause_and_range_behavior(self):
        caption = "图 1 ｜ XRD 与 SEM。a–c，XRD 图谱；d，SEM 图像；g-k, 元素分布。"
        self.assertEqual(_extract_caption_subpanels(caption), ["a", "b", "c", "d", "g", "h", "i", "j", "k"])

    def test_accepts_full_width_and_ascii_parenthesized_groups(self):
        self.assertEqual(
            _extract_caption_subpanels("图 2 ｜ 形貌。 （a，b）为初始样品；(c,d) 为循环后样品。"),
            ["a", "b", "c", "d"],
        )

    def test_splits_chinese_connectors_before_parenthesized_panels(self):
        caption = "图 3 ｜ 结构。a，XRD 图谱；b，拉曼光谱，以及（c）SEM 图像及 (d) TEM 图像。"
        self.assertEqual(_extract_caption_subpanels(caption), ["a", "b", "c", "d"])

    def test_connector_split_is_case_insensitive_for_panel_letters(self):
        self.assertEqual(
            _extract_caption_subpanels("图 4 ｜ 测试。A，数据一；以及（B）数据二。"),
            ["a", "b"],
        )

    def test_does_not_extract_panel_letters_from_non_leading_prose(self):
        self.assertEqual(
            _extract_caption_subpanels("图 5 ｜ 测试。结果与（a）不同，但未说明子图编号。"),
            [],
        )


if __name__ == "__main__":
    unittest.main()
