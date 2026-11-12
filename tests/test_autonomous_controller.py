from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.run_autonomous import (
    ACTIVE_STATES,
    _find_incomplete_runs,
    _new_run_id,
    _safe_payload,
    _atomic_json,
)


class AutonomousControllerTests(unittest.TestCase):
    def test_run_id_is_unique_and_pipeline_compatible(self):
        import re
        self.assertRegex(_new_run_id(), r"^\\d{8}T\\d{6}-[0-9a-f]{8}$")

    def test_incomplete_run_discovery_is_explicit_and_status_scoped(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            running = root / "2026-11-12" / "run-a"
            complete = root / "2026-11-11" / "run-b"
            running.mkdir(parents=True)
            complete.mkdir(parents=True)
            _atomic_json(running / "controller_manifest.json", {"status": "RUNNING"})
            _atomic_json(complete / "controller_manifest.json", {"status": "COMPLETED"})
            self.assertEqual(_find_incomplete_runs(root), [running.resolve()])
            self.assertIn("RUNNING", ACTIVE_STATES)

    def test_safe_payload_redacts_sensitive_keys_and_inline_tokens(self):
        value = {
            "account": "ok",
            "app_secret": "should-not-appear",
            "url": "https://example.test/?access_token=abc123&x=1",
        }
        safe = _safe_payload(value)
        self.assertNotIn("app_secret", safe)
        self.assertNotIn("abc123", safe["url"])


if __name__ == "__main__":
    unittest.main()
