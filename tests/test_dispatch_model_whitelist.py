from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import opencode_cli_runner as runner


class DispatchModelWhitelistTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        agent_dir = self.root / ".opencode" / "agents"
        agent_dir.mkdir(parents=True, exist_ok=True)
        agent_file = agent_dir / f"{runner.AGENT_ID}.md"
        agent_file.write_text("---\nname: test\n---\nRestricted worker.\n", encoding="utf-8")
        self.cli_runner = runner.OpenCodeCLIClient()

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_dispatch_rejects_ids_outside_central_role_route_before_cli(self):
        blocked_models = (
            "gpt-4o",
            "openai/not-in-route",
            "anthropic/not-in-route",
            "opencode-go/beam-free",
            "unknown-provider/model-x",
            "",
        )
        authorized = ("openai/gpt-vision", "anthropic/claude-haiku")
        routes = {"translator": [{"model_id": item} for item in authorized]}
        for model_id in blocked_models:
            with self.subTest(model_id=model_id):
                with (
                    patch.object(runner, "load_runtime_model_routes", return_value=(None, {}, routes)),
                    patch.object(runner, "resolve_cli", return_value="opencode"),
                    patch.object(runner, "_validate_worker_agent", return_value="sha256"),
                    patch.object(self.cli_runner, "_find_active_worker", return_value={"job_id": "existing"}) as mock_find,
                    patch.object(runner.subprocess, "Popen") as mock_popen,
                ):
                    with self.assertRaises(ValueError):
                        self.cli_runner.start_worker(
                            raw_root=str(self.root),
                            role="translator",
                            task="translate chunk",
                            model_id=model_id,
                            worker_slot="chunk_1",
                        )
                    mock_popen.assert_not_called()
                    mock_find.assert_not_called()

    def test_dispatch_passes_exact_authorized_provider_qualified_id_to_cli(self):
        allowed_models = (
            "openai/gpt-vision",
            "anthropic/claude-haiku",
            "opencode-go/beam-free",
        )
        for model_id in allowed_models:
            with self.subTest(model_id=model_id):
                mock_proc = MagicMock()
                mock_proc.pid = 12345
                mock_proc.poll.return_value = None
                routes = {"translator": [{"model_id": model_id}]}
                with (
                    patch.object(runner, "load_runtime_model_routes", return_value=(None, {}, routes)),
                    patch.object(runner, "resolve_cli", return_value="opencode"),
                    patch.object(runner, "_validate_worker_agent", return_value="sha256"),
                    patch.object(self.cli_runner, "_find_active_worker", return_value=None),
                    patch.object(runner.subprocess, "Popen", return_value=mock_proc) as mock_popen,
                ):
                    result = self.cli_runner.start_worker(
                        raw_root=str(self.root),
                        role="translator",
                        task="translate chunk",
                        model_id=model_id,
                        worker_slot="chunk_1",
                    )
                self.assertEqual(mock_popen.call_count, 1)
                self.assertIn(model_id, mock_popen.call_args[0][0])
                self.assertTrue(result["job_id"].startswith("cli-"))


if __name__ == "__main__":
    unittest.main()
