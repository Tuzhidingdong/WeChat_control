from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.render_wechat import STYLE, render


class WeChatRendererConsistencyTests(unittest.TestCase):
    def test_shared_body_style_is_identical_for_both_accounts(self):
        markdown = "# Shared title\n\nA paragraph with **bold** text.\n\n## Section\n\n![Figure](https://cdn.example/figure.png)"
        with (
            patch(
                "scripts.collections.build_collection_link_footer",
                side_effect=lambda account, pillar, config=None: (f'<a data-account="{account}">{pillar}</a>', {}),
            ),
            patch(
                "scripts.collections.load_native_profile_card",
                side_effect=lambda account, config=None: (f'<aside data-account="{account}"></aside>', Path(f"{account}.html")),
            ),
        ):
            first = render(markdown, metadata={"account_key": "guoke_lowcarbon", "pillar_id": "research_data"})
            second = render(markdown, metadata={"account_key": "research_subscription", "pillar_id": "research_data"})

        first_body = first.split('<a data-account="guoke_lowcarbon">', 1)[0]
        second_body = second.split('<a data-account="research_subscription">', 1)[0]
        self.assertEqual(first_body, second_body)
        self.assertIn(STYLE["body"], first_body)
        self.assertIn(STYLE["p"], first_body)
        self.assertNotEqual(first, second)


if __name__ == "__main__":
    unittest.main()
