import unittest
from datetime import datetime, timedelta, timezone

from scripts.scheduled_dispatch import (
    ApprovalError, canonical_payload, sign_payload, verify_envelope,
    _parse_aware_datetime, _validate_issue_window,
    check_schedule_enabled, validate_account_action, signing_key,
    sha256_file, _verify_draft_record, ensure_no_active_approval, approval_execution_lock, media_approval_issue_lock
)


class ScheduledDispatchTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 9, 10, 0, tzinfo=timezone.utc)
        self.key = b"0123456789abcdef0123456789abcdef"

    def test_signed_approval_envelope_verifies(self):
        payload = {"version": 1, "approval_id": "abc", "action": "publish"}
        envelope = {**payload, "signature": sign_payload(payload, self.key)}
        self.assertEqual(verify_envelope(envelope, self.key), payload)

    def test_tampered_approval_is_rejected(self):
        payload = {"version": 1, "approval_id": "abc", "action": "publish"}
        envelope = {**payload, "signature": sign_payload(payload, self.key)}
        envelope["media_id"] = "changed"
        with self.assertRaises(ApprovalError):
            verify_envelope(envelope, self.key)

    def test_unsupported_version_is_rejected(self):
        payload = {"version": 99, "approval_id": "abc"}
        envelope = {**payload, "signature": sign_payload(payload, self.key)}
        with self.assertRaises(ApprovalError):
            verify_envelope(envelope, self.key)

    def test_timestamps_require_explicit_timezone(self):
        parsed = _parse_aware_datetime("2026-11-09T20:00:00+08:00", "execute_at")
        self.assertEqual(parsed, datetime(2026, 11, 9, 12, 0, tzinfo=timezone.utc))
        with self.assertRaises(ApprovalError):
            _parse_aware_datetime("2026-11-09T20:00:00", "execute_at")

    def test_issue_window_accepts_bounded_future_window(self):
        execute_at = self.now + timedelta(hours=2)
        expires_at = execute_at + timedelta(hours=2)
        _validate_issue_window(execute_at, expires_at, self.now, {
            "approval_max_delay_days": 30, "approval_max_window_hours": 24
        })

    def test_issue_window_rejects_past_and_overlong_approvals(self):
        with self.assertRaises(ApprovalError):
            _validate_issue_window(self.now, self.now + timedelta(hours=1), self.now, {})
        with self.assertRaises(ApprovalError):
            _validate_issue_window(self.now + timedelta(hours=1), self.now + timedelta(hours=26),
                                   self.now, {"approval_max_window_hours": 24})

    def test_signing_key_requires_at_least_32_bytes(self):
        import os
        from unittest.mock import patch
        with patch.dict(os.environ, {"WECHAT_SCHEDULE_APPROVAL_KEY": "short"}):
            with self.assertRaises(ApprovalError):
                signing_key({"approval_secret_env": "WECHAT_SCHEDULE_APPROVAL_KEY"})
        with patch.dict(os.environ, {"WECHAT_SCHEDULE_APPROVAL_KEY": "x" * 32}):
            self.assertEqual(len(signing_key({})), 32)

    def test_draft_ledger_binds_original_html_and_images(self):
        import hashlib
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from scripts.common import write_json
        with tempfile.TemporaryDirectory() as temp:
            article = Path(temp) / "article.html"
            image = Path(temp) / "figure.png"
            cover = Path(temp) / "cover.png"
            metadata = Path(temp) / "metadata.json"
            ledger_path = Path(temp) / "draft-ledger.json"
            article.write_text("<p>Approved article</p>", encoding="utf-8")
            image.write_bytes(b"figure-bytes")
            cover.write_bytes(b"cover-bytes")
            write_json(metadata, {"title": "Title", "cover_image": "cover.png"})
            write_json(ledger_path, {
                "account": "acct", "media_id": "media-1", "title": "Title",
                "status": "draft_created", "article_html": str(article.resolve()),
                "article_sha256": sha256_file(article),
                "body_images": [{"path": str(image), "sha256": hashlib.sha256(image.read_bytes()).hexdigest()}],
                "metadata_path": str(metadata.resolve()), "metadata_sha256": sha256_file(metadata),
                "cover_image_path": str(cover.resolve()), "cover_image_sha256": sha256_file(cover)
            })
            with patch("scripts.scheduled_dispatch.record_path", return_value=ledger_path):
                _verify_draft_record("acct", "media-1", "Title", article.resolve(), metadata.resolve())
                image.write_bytes(b"changed")
                with self.assertRaises(ApprovalError):
                    _verify_draft_record("acct", "media-1", "Title", article.resolve(), metadata.resolve())
                image.write_bytes(b"figure-bytes")
                cover.write_bytes(b"changed")
                with self.assertRaises(ApprovalError):
                    _verify_draft_record("acct", "media-1", "Title", article.resolve(), metadata.resolve())

    def test_existing_active_approval_blocks_second_issue_for_same_media(self):
        import tempfile
        from pathlib import Path
        from scripts.common import write_json
        with tempfile.TemporaryDirectory() as temp:
            ledger_dir = Path(temp)
            write_json(ledger_dir / "issued.json", {
                "account": "acct", "media_id": "media-1", "status": "issued",
                "expires_at": (self.now + timedelta(hours=1)).isoformat()
            })
            with self.assertRaises(ApprovalError):
                ensure_no_active_approval("acct", "media-1", now=self.now, ledger_dir=ledger_dir)
            ensure_no_active_approval("acct", "media-2", now=self.now, ledger_dir=ledger_dir)

    def test_expired_unconsumed_approval_is_marked_expired(self):
        import tempfile
        from pathlib import Path
        from scripts.common import write_json, read_json
        with tempfile.TemporaryDirectory() as temp:
            ledger_dir = Path(temp)
            path = ledger_dir / "issued.json"
            write_json(path, {
                "account": "acct", "media_id": "media-1", "status": "issued",
                "expires_at": (self.now - timedelta(minutes=1)).isoformat()
            })
            ensure_no_active_approval("acct", "media-1", now=self.now, ledger_dir=ledger_dir)
            self.assertEqual(read_json(path)["status"], "expired")

    def test_approval_execution_lock_blocks_concurrent_execution(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as temp:
            ledger = Path(temp) / "approval.json"
            with patch("scripts.scheduled_dispatch.approval_ledger_path", return_value=ledger):
                with approval_execution_lock("a" * 32):
                    with self.assertRaises(ApprovalError):
                        with approval_execution_lock("a" * 32):
                            pass
                with approval_execution_lock("a" * 32):
                    pass

    def test_issue_lock_prevents_two_approvals_for_same_account_media(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as temp:
            with media_approval_issue_lock("acct", "media-1", ledger_dir=Path(temp)):
                with self.assertRaises(ApprovalError):
                    with media_approval_issue_lock("acct", "media-1", ledger_dir=Path(temp)):
                        pass
            with media_approval_issue_lock("acct", "media-1", ledger_dir=Path(temp)):
                pass

    def test_schedule_disabled_by_default(self):
        with self.assertRaises(ApprovalError):
            check_schedule_enabled({"enabled": False, "mode": "publish"}, "publish")

    def test_schedule_action_must_match_configured_mode(self):
        with self.assertRaises(ApprovalError):
            check_schedule_enabled({"enabled": True, "mode": "prepare_and_draft"}, "mass_send")
        check_schedule_enabled({"enabled": True, "mode": "mass_send"}, "mass_send")

    def test_scheduled_action_requires_mode_and_both_permissions(self):
        account = {
            "display_name": "Research Account",
            "app_id": "test-app-id",
            "app_secret": "test-app-secret",
            "publish_mode": "mass_send",
            "allow_api_mass_send": True,
            "allow_scheduled_mass_send": True,
        }
        validate_account_action(account, "mass_send")
        account["allow_scheduled_mass_send"] = False
        with self.assertRaises(ApprovalError):
            validate_account_action(account, "mass_send")
        account["publish_mode"] = "publish"
        account["allow_scheduled_mass_send"] = True
        with self.assertRaises(ApprovalError):
            validate_account_action(account, "mass_send")


if __name__ == "__main__":
    unittest.main()
