"""Offline verification for production safety guards (publication disabled, paid fallback disabled)."""
from __future__ import annotations

import json
from pathlib import Path

from scripts import run_autonomous as ra


def test_publication_and_paid_fallback_disabled_in_configs_and_source() -> None:
    """Verify publication_enabled=False and paid_fallback_enabled=False remain enforced."""
    root = Path(__file__).resolve().parent.parent

    policy = json.loads((root / "config" / "opencode_models_policy.json").read_text(encoding="utf-8"))
    assert policy.get("paid_fallback_enabled") is False
    assert policy.get("allow_over_limit") is False

    schedule = json.loads((root / "config" / "schedule.json").read_text(encoding="utf-8"))
    assert schedule.get("enabled") is False

    ra_src = Path(ra.__file__).read_text(encoding="utf-8")
    assert '"publication_enabled": False' in ra_src
    assert '"paid_fallback_enabled": False' in ra_src
