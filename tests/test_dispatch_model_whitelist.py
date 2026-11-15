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
    [
        "gpt-4o",
        "opencode-go/gpt-4o",
        "claude-3-5-sonnet",
        "openai/gpt-4o",
        "unknown-free-model",
        "iceman-contributor-paid",
        "",
    ],
)
def test_dispatch_rejects_non_whitelist_models_before_cli(tmp_path: Path, blocked_model: str):
    cli_runner = _make_runner(tmp_path)
    with (
        patch.object(runner, "resolve_cli", return_value="opencode"),
        patch.object(runner, "_validate_worker_agent", return_value="sha256"),
        patch.object(cli_runner, "_find_active_worker", return_value={"job_id": "existing"}) as mock_find,
        patch.object(runner.subprocess, "Popen") as mock_popen,
    ):
        with pytest.raises(ValueError):
            cli_runner.start_worker(
                raw_root=str(tmp_path),
                role="translator",
                task="translate chunk",
                model_id=blocked_model,
                worker_slot="chunk_1",
            )
    mock_popen.assert_not_called()
    mock_find.assert_not_called()


@pytest.mark.parametrize(
    "allowed_model,expected_cli",
    [
        ("iceman-contributor-free", "opencode-go/iceman-contributor-free"),
        ("beam-free", "opencode-go/beam-free"),
        ("longcat-2.5-free", "opencode-go/longcat-2.5-free"),
        ("opencode-go/iceman-contributor-free", "opencode-go/iceman-contributor-free"),
    ],
)
def test_dispatch_allows_whitelist_free_models(tmp_path: Path, allowed_model: str, expected_cli: str):
    cli_runner = _make_runner(tmp_path)
    mock_proc = MagicMock()
    mock_proc.pid = 12345
    mock_proc.poll.return_value = None
    with (
        patch.object(runner, "resolve_cli", return_value="opencode"),
        patch.object(runner, "_validate_worker_agent", return_value="sha256"),
        patch.object(cli_runner, "_find_active_worker", return_value=None),
        patch.object(runner.subprocess, "Popen", return_value=mock_proc) as mock_popen,
    ):
        result = cli_runner.start_worker(
            raw_root=str(tmp_path),
            role="translator",
            task="translate chunk",
            model_id=allowed_model,
            worker_slot="chunk_1",
        )
    assert mock_popen.call_count == 1
    cmd = mock_popen.call_args[0][0]
    assert expected_cli in cmd
    assert result["job_id"].startswith("cli-")
