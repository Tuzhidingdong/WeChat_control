from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from scripts.run_autonomous import _resolve_resume_run_arg


class RunAutonomousResumeIdTests(unittest.TestCase):
    def test_short_run_id_resolves_to_unique_date_scoped_controller(self):
        run_id = "20261201T093908-523ab243"
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            run_dir = root / "2026-12-01" / run_id
            run_dir.mkdir(parents=True)
            (run_dir / "controller_manifest.json").write_text(
                json.dumps({"controller_run_id": run_id}),
                encoding="utf-8",
            )

            self.assertEqual(_resolve_resume_run_arg(run_id, root), run_dir.resolve())
            self.assertEqual(_resolve_resume_run_arg(str(run_dir), root), run_dir.resolve())

    def test_short_run_id_requires_exact_manifest_identity(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            run_dir = root / "2026-12-01" / "20261201T093908-523ab243"
            run_dir.mkdir(parents=True)
            (run_dir / "controller_manifest.json").write_text(
                json.dumps({"controller_run_id": "different-run"}),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(RuntimeError, "was not found"):
                _resolve_resume_run_arg("20261201T093908-523ab243", root)


if __name__ == "__main__":
    unittest.main()
