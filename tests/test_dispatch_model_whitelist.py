import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import opencode_cli_runner as runner


def _make_runner(tmp_path: Path) -> runner.OpenCodeCLIClient:
    agent_dir = tmp_path / ".opencode" / "agents"
    agent_dir.mkdir(parents=True, exist_ok=True)
    agent_file = agent_dir / f"{runner.AGENT_ID}.md"
    agent_file.write_text("---\nname: test\n---\nRestricted worker.\n", encoding="utf-8")
    return runner.OpenCodeCLIClient()


@pytest.mark.parametrize(
    "blocked_model",
    ["gpt-4o", "openai/not-in-route", "anthropic/not-in-route",
     "opencode-go/beam-free", "unknown-provider/model-x", ""],
)
def test_dispatch_rejects_models_not_in_the_central_role_route_before_cli(tmp_path: Path, blocked_model: str):
    cli_runner = _make_runner(tmp_path)
    authorized = ("openai/gpt-vision", "anthropic/claude-haiku")
    routes = {"translator": [{"model_id": item} for item in authorized]}
    with (
        patch.object(runner, "load_runtime_model_routes", return_value=(None, {}, routes)),
        patch.object(runner, "resolve_cli", return_value="opencode"),
        patch.object(runner, "_validate_worker_agent", return_value="sha256"),
        patch.object(cli_runner, "_find_active_worker", return_value={"job_id": "existing"}) as mock_find,
        patch.object(runner.subprocess, "Popen") as mock_popen,
    ):
        with pytest.raises(ValueError):
            cli_runner.start_worker(
                raw_root=str(tmp_path), role="translator", task="translate chunk",
                model_id=blocked_model, worker_slot="chunk_1",
            )
    mock_popen.assert_not_called()
    mock_find.assert_not_called()


@pytest.mark.parametrize(
    "allowed_model",
    ["openai/gpt-vision", "anthropic/claude-haiku", "opencode-go/beam-free"],
)
def test_dispatch_passes_exact_authorized_provider_qualified_id_to_cli(tmp_path: Path, allowed_model: str):
    cli_runner = _make_runner(tmp_path)
    mock_proc = MagicMock()
    mock_proc.pid = 12345
    mock_proc.poll.return_value = None
    routes = {"translator": [{"model_id": allowed_model}]}
    with (
        patch.object(runner, "load_runtime_model_routes", return_value=(None, {}, routes)),
        patch.object(runner, "resolve_cli", return_value="opencode"),
        patch.object(runner, "_validate_worker_agent", return_value="sha256"),
        patch.object(cli_runner, "_find_active_worker", return_value=None),
        patch.object(runner.subprocess, "Popen", return_value=mock_proc) as mock_popen,
    ):
        result = cli_runner.start_worker(
            raw_root=str(tmp_path), role="translator", task="translate chunk",
            model_id=allowed_model, worker_slot="chunk_1",
        )
    assert mock_popen.call_count == 1
    assert allowed_model in mock_popen.call_args[0][0]
    assert result["job_id"].startswith("cli-")
