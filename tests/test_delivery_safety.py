from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from scripts.delivery_safety import (
    DeliveryOutcomeUnknown,
    DeliverySafetyError,
    record_pipeline_checkpoint,
    start_pipeline_run,
    DraftDeliveryLedger,
    build_delivery_fingerprint,
    extract_body_image_urls,
    validate_cover_is_not_in_body,
)


class DeliverySafetyTests(unittest.TestCase):
    def test_extracts_absolute_and_protocol_relative_body_images(self):
        body = '<p>x</p><img src="https://mmbiz.qpic.cn/a/b?sign=1"><img src="//mmbiz.qpic.cn/c/d">'
        self.assertEqual(
            extract_body_image_urls(body),
            {"https://mmbiz.qpic.cn/a/b", "https://mmbiz.qpic.cn/c/d"},
        )

    def test_cover_cannot_be_reused_in_body_even_with_rotated_query(self):
        with self.assertRaisesRegex(DeliverySafetyError, "Cover CDN asset"):
            validate_cover_is_not_in_body(
                cover_file_id="cover-123",
                cover_cdn_url="https://mmbiz.qpic.cn/a/cover?token=old",
                article_html='<img src="https://mmbiz.qpic.cn/a/cover?token=new">',
            )

    def test_cover_file_id_cannot_appear_in_body_image_attributes(self):
        with self.assertRaisesRegex(DeliverySafetyError, "file ID"):
            validate_cover_is_not_in_body(
                cover_file_id="cover-123",
                cover_cdn_url="https://mmbiz.qpic.cn/a/cover",
                article_html='<img src="https://mmbiz.qpic.cn/a/other" data-fileid="cover-123">',
            )

    def test_cover_and_body_assets_may_be_distinct(self):
        validate_cover_is_not_in_body(
            cover_file_id="cover-123",
            cover_cdn_url="https://mmbiz.qpic.cn/a/cover",
            article_html='<img src="https://mmbiz.qpic.cn/a/figure">',
        )

    def test_delivery_fingerprint_is_stable_and_account_scoped(self):
        articles = [{
            "slot": 1, "title": "Title", "html_body": "<p>Body</p>",
            "file_id": "f1", "cdn_url": "https://mmbiz.qpic.cn/a/c?x=1",
            "pillar_id": "p1", "doi": "10.1000/test",
        }]
        first = build_delivery_fingerprint("account-a", articles)
        second = build_delivery_fingerprint("account-a", articles)
        other_account = build_delivery_fingerprint("account-b", articles)
        self.assertEqual(first, second)
        self.assertNotEqual(first, other_account)

    def test_ambiguous_submission_blocks_duplicate_retry(self):
        with tempfile.TemporaryDirectory() as temp:
            ledger = DraftDeliveryLedger(Path(temp) / "ledger.json")
            started = ledger.begin("account-a", "abc")
            ledger.transition(started["key"], "OUTCOME_UNKNOWN")
            with self.assertRaises(DeliveryOutcomeUnknown):
                ledger.begin("account-a", "abc")

    def test_run_journal_records_stage_progress_and_interruption(self):
        with tempfile.TemporaryDirectory() as temp:
            run_dir = Path(temp)
            start_pipeline_run(run_dir, "account-a")
            record_pipeline_checkpoint(run_dir, "PDF_EXTRACTION", "RUNNING")
            record_pipeline_checkpoint(run_dir, "PDF_EXTRACTION", "COMPLETED", {"figures": 4})
            state = __import__("json").loads((run_dir / "run_state.json").read_text(encoding="utf-8"))
            self.assertEqual(state["status"], "RUNNING")
            self.assertEqual(state["stages"]["PDF_EXTRACTION"]["status"], "COMPLETED")
            record_pipeline_checkpoint(run_dir, "ASSET_UPLOAD", "RUNNING")
            start_pipeline_run(run_dir, "account-a")
            state = __import__("json").loads((run_dir / "run_state.json").read_text(encoding="utf-8"))
            self.assertEqual(state["stages"]["ASSET_UPLOAD"]["status"], "INTERRUPTED")
            events = (run_dir / "execution_events.jsonl").read_text(encoding="utf-8")
            self.assertIn('"status": "INTERRUPTED"', events)

    def test_confirmed_draft_is_reused_without_second_submission(self):
        with tempfile.TemporaryDirectory() as temp:
            ledger = DraftDeliveryLedger(Path(temp) / "ledger.json")
            started = ledger.begin("account-a", "abc")
            ledger.transition(started["key"], "DRAFT_CREATED", appmsgid="123")
            existing = ledger.begin("account-a", "abc")
            self.assertTrue(existing["existing"])
            self.assertEqual(existing["record"]["appmsgid"], "123")


if __name__ == "__main__":
    unittest.main()
