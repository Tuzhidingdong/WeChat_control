import unittest
from datetime import datetime, timedelta, timezone

from scripts.scheduled_dispatch import (
    ApprovalError, canonical_payload, sign_payload, verify_envelope,
    _parse_aware_datetime, _validate_issue_window,
    check_schedule_enabled, validate_account_action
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
