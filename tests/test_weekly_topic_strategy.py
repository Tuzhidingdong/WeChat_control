import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import analytics_collector as ac
from scripts import collections as col
from scripts import native_collection_assigner as nca
from scripts import topic_rotator as tr
from scripts import weekly_topic_plan as wtp
from scripts.worker_orchestrator import build_custom_topic_prompt_block


class TestWeeklyTopicStrategy(unittest.TestCase):
    def test_1_no_fabricated_metrics_and_stable_update(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "topic_learning_state.json"
            rec1 = ac.ingest_performance_record(
                article_title="Test Paper",
                domain_tag="电催化",
                angle_tag="机制解析",
                headline_syntax="结论先行式",
                sentiment_archetype="理性深度",
                reads=1000,
                finish_rate=None,
                shares=10,
                new_followers=None,
                account_name="guoke_lowcarbon",
                taxonomy_pillar_id="global_tech_news",
                article_id="100000999",
                slot=2,
                state_path=state_path,
            )
            self.assertIsNone(rec1["metrics"]["finish_rate"])
            self.assertIsNone(rec1["metrics"]["new_followers"])
            self.assertEqual(rec1["used_metrics"], ["reads", "shares"])
            self.assertEqual(rec1["missing_metrics"], ["finish_rate", "new_followers"])
            self.assertTrue(rec1["ucb_updated"])

            # Second scrape with updated reads updates snapshot without double-counting UCB
            rec2 = ac.ingest_performance_record(
                article_title="Test Paper",
                domain_tag="电催化",
                angle_tag="机制解析",
                headline_syntax="结论先行式",
                sentiment_archetype="理性深度",
                reads=1500,
                finish_rate=None,
                shares=15,
                new_followers=None,
                account_name="guoke_lowcarbon",
                taxonomy_pillar_id="global_tech_news",
                article_id="100000999",
                slot=2,
                state_path=state_path,
            )
            self.assertEqual(rec2["snapshot_type"], "update")
            self.assertFalse(rec2["ucb_updated"])

            # Missing reads skips UCB update
            rec3 = ac.ingest_performance_record(
                article_title="No Reads Paper",
                domain_tag="电催化",
                angle_tag="机制解析",
                headline_syntax="结论先行式",
                sentiment_archetype="理性深度",
                reads=None,
                finish_rate=None,
                shares=None,
                new_followers=None,
                account_name="guoke_lowcarbon",
                taxonomy_pillar_id="global_tech_news",
                article_id="100000998",
                slot=3,
                state_path=state_path,
            )
            self.assertIsNone(rec3["composite_reward"])
            self.assertFalse(rec3["ucb_updated"])

    def test_2_atomic_update_preserves_manual_and_rejects_corrupt(self):
        with tempfile.TemporaryDirectory() as tmp:
            plan_path = Path(tmp) / "weekly_topic_plan.json"
            initial = wtp.empty_plan_template()
            initial["accounts"]["guoke_lowcarbon"]["manual"]["topic_weight_multipliers"]["global_tech_news"] = 1.8
            initial["custom_topics"].append({
                "topic_id": "custom:ai-electrochemistry",
                "name": "AI驱动的电化学与能源材料发现",
                "description": "利用AI发现电化学材料",
                "account_ids": ["guoke_lowcarbon"],
                "allowed_slots": [2, 3],
                "keywords": ["AI", "电化学"],
                "generation_guidance": "围绕真实研究进展展开",
                "enabled": True,
            })
            plan_path.write_text(json.dumps(initial, ensure_ascii=False, indent=2), encoding="utf-8")

            res = wtp.update_weekly_topic_plan_automatic(
                {"guoke_lowcarbon": {"slots": {"2": [{"topic_id": "global_tech_news", "score": 0.9, "rank": 1, "sample_count": 5, "evidence_status": "valid"}], "3": [], "4": []}}},
                plan_path=plan_path,
            )
            self.assertEqual(res["status"], "SUCCESS")
            self.assertTrue(res["manual_preserved"])
            self.assertEqual(res["manual_fingerprint_before"], res["manual_fingerprint_after"])

            # Corrupt file must not be overwritten
            plan_path.write_text("{corrupt json", encoding="utf-8")
            res_bad = wtp.update_weekly_topic_plan_automatic({"guoke_lowcarbon": {"slots": {}}}, plan_path=plan_path)
            self.assertEqual(res_bad["status"], "PLAN_WRITE_FAILED")
            self.assertEqual(plan_path.read_text(encoding="utf-8"), "{corrupt json")

    def test_3_fail_open_and_manual_custom_topic_selection(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing_path = Path(tmp) / "missing.json"
            corrupt_path = Path(tmp) / "corrupt.json"
            corrupt_path.write_text("{bad", encoding="utf-8")

            base = tr.select_daily_bundle(k_sub=3, account_key="guoke_lowcarbon", strategy_plan_path=None)
            from_missing = tr.select_daily_bundle(k_sub=3, account_key="guoke_lowcarbon", strategy_plan_path=missing_path)
            from_corrupt = tr.select_daily_bundle(k_sub=3, account_key="guoke_lowcarbon", strategy_plan_path=corrupt_path)
            self.assertEqual([s["pillar_id"] for s in base], [s["pillar_id"] for s in from_missing])
            self.assertEqual([s["pillar_id"] for s in base], [s["pillar_id"] for s in from_corrupt])

            # Custom topic + exclusion + Slot 1 locked
            plan_path = Path(tmp) / "weekly_topic_plan.json"
            plan = wtp.empty_plan_template()
            # Expired automatic plan should not disable manual/custom
            past = (datetime.now(timezone(timedelta(hours=8))) - timedelta(days=2)).isoformat(timespec="seconds")
            plan["accounts"]["guoke_lowcarbon"]["automatic"]["valid_until"] = past
            plan["accounts"]["guoke_lowcarbon"]["manual"]["slot_weight_multipliers"]["2"]["custom:ai-electrochemistry"] = 3.0
            plan["custom_topics"].append({
                "topic_id": "custom:ai-electrochemistry",
                "name": "AI驱动的电化学与能源材料发现",
                "description": "利用AI发现电化学材料",
                "account_ids": ["guoke_lowcarbon"],
                "allowed_slots": [2],
                "keywords": ["AI", "电化学"],
                "generation_guidance": "围绕真实研究进展展开",
                "enabled": True,
                "collections": {
                    "guoke_lowcarbon": {
                        "collection_name": "AI驱动的电化学与能源材料发现",
                        "album_id": "999001",
                        "collection_url": "https://mp.weixin.qq.com/mp/appmsgalbum?__biz=Mzg5NjE4NzQ4OQ==&action=getalbum&album_id=999001#wechat_redirect",
                        "footer_enabled": True,
                        "footer_text": "查看「AI驱动的电化学与能源材料发现」合集 →",
                        "native_assign_enabled": True,
                    }
                },
            })
            plan_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")

            bundle = tr.select_daily_bundle(k_sub=3, account_key="guoke_lowcarbon", strategy_plan_path=plan_path)
            self.assertEqual(bundle[0]["pillar_id"], base[0]["pillar_id"])  # Slot 1 locked
            self.assertEqual(bundle[1]["pillar_id"], "custom:ai-electrochemistry")
            self.assertTrue(bundle[1].get("is_custom"))
            self.assertEqual(bundle[1].get("generation_guidance"), "围绕真实研究进展展开")

            # Other account must not receive guoke_lowcarbon's custom topic
            other_bundle = tr.select_daily_bundle(k_sub=3, account_key="research_subscription", strategy_plan_path=plan_path)
            self.assertNotIn("custom:ai-electrochemistry", [s["pillar_id"] for s in other_bundle])
            self.assertEqual(build_custom_topic_prompt_block(other_bundle[1]), "")

            # End-to-end custom topic -> Writer prompt block
            prompt_block = build_custom_topic_prompt_block(bundle[1])
            self.assertIn("custom:ai-electrochemistry", prompt_block)
            self.assertIn("AI驱动的电化学与能源材料发现", prompt_block)
            self.assertIn("利用AI发现电化学材料", prompt_block)
            self.assertIn("AI, 电化学", prompt_block)
            self.assertIn("围绕真实研究进展展开", prompt_block)
            self.assertIn("guoke_lowcarbon", prompt_block)
            self.assertIn("Target Slot: 2", prompt_block)

    def test_4_single_account_and_invalid_custom_topic_isolation(self):
        with tempfile.TemporaryDirectory() as tmp:
            plan_path = Path(tmp) / "weekly_topic_plan.json"
            plan = wtp.empty_plan_template()
            plan["accounts"]["guoke_lowcarbon"] = "CORRUPTED_ACCOUNT_ENTRY"
            plan["accounts"]["research_subscription"]["manual"]["topic_weight_multipliers"]["scientific_agents"] = 2.5
            plan["custom_topics"] = [
                {"topic_id": "", "name": "bad"},
                {
                    "topic_id": "custom:valid-rs",
                    "name": "有效自定义方向",
                    "description": "仅用于research_subscription",
                    "account_ids": ["research_subscription"],
                    "allowed_slots": [3],
                    "keywords": ["原位表征"],
                    "generation_guidance": "严谨分析",
                    "enabled": True,
                    "collections": {
                        "research_subscription": {
                            "collection_name": "有效自定义方向",
                            "album_id": "999002",
                            "collection_url": "https://mp.weixin.qq.com/mp/appmsgalbum?__biz=MzA5ODU4OTM1NQ==&action=getalbum&album_id=999002#wechat_redirect",
                            "footer_enabled": True,
                            "native_assign_enabled": True,
                        }
                    },
                },
            ]
            plan_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")

            # Corrupted guoke_lowcarbon falls back cleanly; research_subscription still works
            rs_bundle = tr.select_daily_bundle(k_sub=3, account_key="research_subscription", strategy_plan_path=plan_path)
            self.assertEqual(len(rs_bundle), 4)
            gk_bundle = tr.select_daily_bundle(k_sub=3, account_key="guoke_lowcarbon", strategy_plan_path=plan_path)
            self.assertEqual(len(gk_bundle), 4)

    def test_5_custom_topic_collection_integration(self):
        cfg = col.load_collection_config()
        gk_biz = cfg["accounts"]["guoke_lowcarbon"]["biz_id"]
        rs_biz = cfg["accounts"]["research_subscription"]["biz_id"]
        with tempfile.TemporaryDirectory() as tmp:
            plan_path = Path(tmp) / "weekly_topic_plan.json"
            plan = wtp.empty_plan_template()
            plan["custom_topics"].append({
                "topic_id": "custom:ai-electrochemistry",
                "name": "AI 电化学",
                "description": "AI and machine learning in electrochemistry",
                "account_ids": ["guoke_lowcarbon", "research_subscription"],
                "allowed_slots": [2, 3],
                "keywords": ["machine learning", "electrochemical interfaces"],
                "generation_guidance": "Focus on experimentally supported applications.",
                "enabled": True,
                "collections": {
                    "guoke_lowcarbon": {
                        "collection_name": "AI驱动的电化学与能源材料发现",
                        "album_id": "888001",
                        "collection_url": f"https://mp.weixin.qq.com/mp/appmsgalbum?__biz={gk_biz}&action=getalbum&album_id=888001#wechat_redirect",
                        "footer_enabled": True,
                        "footer_text": "查看「AI驱动的电化学与能源材料发现」合集 →",
                        "native_assign_enabled": True,
                    },
                    "research_subscription": {
                        "collection_name": "AI 与电化学研究",
                        "album_id": "888002",
                        "collection_url": f"https://mp.weixin.qq.com/mp/appmsgalbum?__biz={rs_biz}&action=getalbum&album_id=888002#wechat_redirect",
                        "footer_enabled": False,
                        "footer_text": "",
                        "native_assign_enabled": True,
                    },
                },
            })
            plan_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")

            # A. Old topic compatibility
            _, _, old_col = col.resolve_collection("guoke_lowcarbon", "scientific_agents", strategy_plan_path=plan_path)
            self.assertIn("album_id=", old_col["url"])

            # B. Custom topic resolves independently per account
            _, _, gk_col = col.resolve_collection("guoke_lowcarbon", "custom:ai-electrochemistry", strategy_plan_path=plan_path)
            self.assertEqual(gk_col["name"], "AI驱动的电化学与能源材料发现")
            footer_html, _ = col.build_collection_link_footer("guoke_lowcarbon", "custom:ai-electrochemistry", strategy_plan_path=plan_path)
            self.assertIn("888001", footer_html)
            self.assertIn("查看「AI驱动的电化学与能源材料发现」合集 →", footer_html)

            # footer_enabled=false & native_assign_enabled=false
            rs_footer, rs_meta = col.build_collection_link_footer("research_subscription", "custom:ai-electrochemistry", strategy_plan_path=plan_path)
            self.assertEqual(rs_footer, "")
            self.assertFalse(rs_meta["footer_enabled"])

            orig_path = wtp.WEEKLY_TOPIC_PLAN_PATH
            try:
                wtp.WEEKLY_TOPIC_PLAN_PATH = plan_path
                targets_gk = nca.build_collection_targets("guoke_lowcarbon", [{"title": "T1", "pillar_id": "custom:ai-electrochemistry"}])
                self.assertEqual(len(targets_gk), 1)
                self.assertEqual(targets_gk[0]["collection_name"], "AI驱动的电化学与能源材料发现")
                targets_rs = nca.build_collection_targets("research_subscription", [{"title": "T2", "pillar_id": "custom:ai-electrochemistry"}])
                self.assertEqual(len(targets_rs), 1)
                self.assertEqual(targets_rs[0]["collection_name"], "AI 与电化学研究")
            finally:
                wtp.WEEKLY_TOPIC_PLAN_PATH = orig_path

    def test_empty_automatic_slots_rejected_and_previous_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            plan_path = Path(tmp) / "weekly_topic_plan.json"
            valid_slots = {
                "2": [{"topic_id": "policy_interpretation", "score": 0.9, "rank": 1, "sample_count": 3, "evidence_status": "valid"}],
                "3": [{"topic_id": "domestic_science_news", "score": 0.8, "rank": 1, "sample_count": 2, "evidence_status": "valid"}],
                "4": [{"topic_id": "academic_gossip_trends", "score": 0.7, "rank": 1, "sample_count": 1, "evidence_status": "valid"}],
            }
            res_ok = wtp.update_weekly_topic_plan_automatic(
                {"guoke_lowcarbon": {"slots": valid_slots}},
                plan_path=plan_path,
            )
            self.assertEqual(res_ok["status"], "SUCCESS")

            res_bad = wtp.update_weekly_topic_plan_automatic(
                {"guoke_lowcarbon": {"slots": {}}, "research_subscription": {"slots": {}}},
                plan_path=plan_path,
            )
            self.assertEqual(res_bad["status"], "PLAN_WRITE_FAILED")
            self.assertEqual(res_bad["reason"], "no_valid_automatic_slots")
            eff = wtp.load_effective_strategy("guoke_lowcarbon", plan_path=plan_path)
            self.assertTrue(eff["automatic_valid"])
            self.assertEqual(eff["automatic_slots"]["2"][0]["topic_id"], "policy_interpretation")

    def test_sync_all_accounts_maps_slots_2_to_4_even_on_no_valid_new_data(self):
        from scripts import analytics_collector as ac
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            plan_path = Path(tmp) / "weekly_topic_plan.json"
            report_dir = Path(tmp) / "analytics"
            report_dir.mkdir(parents=True, exist_ok=True)

            def fake_plan(account_key: str):
                return {
                    "account_key": account_key,
                    "slots": [
                        {"slot": 1, "pillar_id": "literature_translation"},
                        {"slot": 2, "pillar_id": "policy_interpretation", "ucb_score": None, "sample_count": None},
                        {"slot": 3, "pillar_id": "domestic_science_news", "ucb_score": 0.85, "sample_count": 4},
                        {"slot": 4, "pillar_id": "academic_gossip_trends", "ucb_score": 0.72, "sample_count": 2},
                    ],
                }

            orig_update = wtp.update_weekly_topic_plan_automatic
            with (
                mock.patch.object(ac, "sync_wechat_backend_analytics", return_value=[{"status": "already_ingested", "title": "T1", "article_key": "k1"}]),
                mock.patch.object(ac, "generate_daily_editorial_plan", side_effect=fake_plan),
                mock.patch("scripts.weekly_topic_plan.update_weekly_topic_plan_automatic", side_effect=lambda u: orig_update(u, plan_path=plan_path)),
                mock.patch.object(ac, "ANALYTICS_DIR", report_dir),
            ):
                summary = ac.sync_all_accounts(lookback_days=14)

            self.assertEqual(summary["plan_write"]["status"], "SUCCESS", summary.get("plan_write"))
            self.assertEqual(summary["status"], "NO_VALID_NEW_DATA")
            self.assertEqual(set(summary["plan_write"]["updated_accounts"]), {"guoke_lowcarbon", "research_subscription"})
            eff_gk = wtp.load_effective_strategy("guoke_lowcarbon", plan_path=plan_path)
            self.assertTrue(eff_gk["automatic_valid"])
            self.assertEqual(eff_gk["automatic_slots"]["2"][0]["topic_id"], "policy_interpretation")
            self.assertEqual(eff_gk["automatic_slots"]["3"][0]["topic_id"], "domestic_science_news")
            self.assertEqual(eff_gk["automatic_slots"]["4"][0]["topic_id"], "academic_gossip_trends")


if __name__ == "__main__":
    unittest.main()
