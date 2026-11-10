import unittest

from scripts.collections import (
    CollectionConfigError,
    build_publication_footer,
    load_collection_config,
    resolve_collection,
)
from scripts.profile_card import extract_native_profile_card


class CollectionMappingTests(unittest.TestCase):
    def test_both_accounts_have_seven_account_owned_albums(self):
        config = load_collection_config()
        self.assertEqual(set(config["accounts"]), {"guoke_lowcarbon", "research_subscription"})
        expected = {
            "scientific_agents", "computational_chemistry", "multiscale_simulation",
            "scientific_ml", "research_data", "literature_manuscript", "industrial_rd",
        }
        for account_key, account in config["accounts"].items():
            self.assertEqual(set(account["collections"]), expected)
            for pillar_id in expected:
                _, resolved_account, collection = resolve_collection(account_key, pillar_id)
                self.assertEqual(resolved_account["biz_id"], account["biz_id"])
                self.assertIn("album_id=", collection["url"])
                self.assertNotIn("token=", collection["url"])

    def test_footer_uses_the_selected_account_album(self):
        footer, details = build_publication_footer("guoke_lowcarbon", "scientific_agents")
        self.assertIn("4776729754450182146", footer)
        self.assertNotIn("4776718770272681987", footer)
        self.assertEqual(details["account_key"], "guoke_lowcarbon")
        self.assertFalse(details["profile_card_present"])


    def test_renderer_appends_the_selected_accounts_album_only(self):
        from scripts.render_wechat import render
        output = render(
            "# Test article\n\nA short article body.",
            metadata={"account_key": "guoke_lowcarbon", "pillar_id": "scientific_agents"},
        )
        self.assertIn("4776729754450182146", output)
        self.assertNotIn("4776718770272681987", output)
        self.assertIn("科研智能体与 AI for Science", output)

    def test_renderer_rejects_unknown_account_pillar_pair(self):
        from scripts.render_wechat import render
        with self.assertRaises(CollectionConfigError):
            render(
                "# Test article",
                metadata={"account_key": "guoke_lowcarbon", "pillar_id": "not-a-pillar"},
            )

    def test_unknown_pillar_is_not_silently_routed(self):
        with self.assertRaises(CollectionConfigError):
            resolve_collection("research_subscription", "unmapped_pillar")

    def test_cross_account_album_is_rejected(self):
        config = load_collection_config()
        wrong = config["accounts"]["guoke_lowcarbon"]["collections"]["scientific_agents"]["url"]
        config["accounts"]["research_subscription"]["collections"]["scientific_agents"]["url"] = wrong
        import tempfile, json
        from pathlib import Path
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "collections.json"
            path.write_text(json.dumps(config), encoding="utf-8")
            with self.assertRaises(CollectionConfigError):
                resolve_collection("research_subscription", "scientific_agents", path)


class NativeProfileCardExtractionTests(unittest.TestCase):
    def test_extracts_exact_wrapper_and_nested_component(self):
        source = (
            '<div><p>Before</p>'
            '<section class="mp_profile_iframe_wrp" data-x="1">'
            '<mp-common-profile data-biz="example"></mp-common-profile>'
            '</section><p>After</p></div>'
        )
        extracted = extract_native_profile_card(source)
        self.assertIn('class="mp_profile_iframe_wrp"', extracted)
        self.assertIn("<mp-common-profile", extracted)
        self.assertTrue(extracted.endswith("</section>"))
        self.assertNotIn("Before", extracted)
        self.assertNotIn("After", extracted)

    def test_requires_exactly_one_complete_card(self):
        card = '<section class="mp_profile_iframe_wrp"><mp-common-profile></mp-common-profile></section>'
        with self.assertRaises(ValueError):
            extract_native_profile_card("<p>No profile card</p>")
        with self.assertRaises(ValueError):
            extract_native_profile_card(card + card)
        with self.assertRaises(ValueError):
            extract_native_profile_card('<section class="mp_profile_iframe_wrp"><mp-common-profile></section>')


if __name__ == "__main__":
    unittest.main()
