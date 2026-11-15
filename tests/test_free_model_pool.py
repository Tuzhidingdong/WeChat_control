import sys
from pathlib import Path
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import free_model_pool as pool_mod
import opencode_cli_runner as runner


class FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def test_first_model_429_second_succeeds():
    clock = FakeClock()
    pool = pool_mod.FreeModelPool(clock=clock, sleeper=clock.sleep)
    called: list[str] = []

    def dispatch(model_id: str):
        called.append(model_id)
        if model_id == "iceman-contributor-free":
            raise RuntimeError("HTTP 429 Too Many Requests")
        return {"ok": True, "model": model_id}

    res = pool.run_with_pool(dispatch)
    assert res.status == "SUCCESS"
    assert res.model_id == "beam-free"
    assert called == ["iceman-contributor-free", "beam-free"]


def test_first_model_timeout_other_models_continue():
    clock = FakeClock()
    pool = pool_mod.FreeModelPool(clock=clock, sleeper=clock.sleep)
    called: list[str] = []

    def dispatch(model_id: str):
        called.append(model_id)
        if model_id == "iceman-contributor-free":
            raise TimeoutError("Network request timed out")
        return {"ok": True, "model": model_id}

    res = pool.run_with_pool(dispatch)
    assert res.status == "SUCCESS"
    assert res.model_id == "beam-free"
    assert called == ["iceman-contributor-free", "beam-free"]


def test_long_retry_after_on_longcat_does_not_block_others():
    clock = FakeClock()
    pool = pool_mod.FreeModelPool(
        models=("longcat-2.5-free", "iceman-contributor-free", "beam-free"),
        clock=clock,
        sleeper=clock.sleep,
    )
    called: list[str] = []

    def dispatch(model_id: str):
        called.append(model_id)
        if model_id == "longcat-2.5-free":
            raise RuntimeError("429 rate limit retryAfterMs=3600000")
        return {"ok": True, "model": model_id}

    res = pool.run_with_pool(dispatch)
    assert res.status == "SUCCESS"
    assert res.model_id == "iceman-contributor-free"
    assert clock.sleeps == []
    assert pool.states["longcat-2.5-free"].remaining_cooldown(clock()) > 3500.0


def test_recovers_after_multiple_rounds_within_15_min():
    clock = FakeClock()
    pool = pool_mod.FreeModelPool(min_wait_seconds=900.0, poll_interval_seconds=5.0, clock=clock, sleeper=clock.sleep)
    attempts_by_model: dict[str, int] = {}

    def dispatch(model_id: str):
        attempts_by_model[model_id] = attempts_by_model.get(model_id, 0) + 1
        if clock() < 1120.0:
            raise RuntimeError("429 rate limit")
        return {"recovered": model_id}

    res = pool.run_with_pool(dispatch)
    assert res.status == "SUCCESS"
    assert clock() >= 1120.0
    assert clock() < 1000.0 + 900.0


def test_returns_unavailable_only_after_full_15_min_window():
    clock = FakeClock()
    pool = pool_mod.FreeModelPool(min_wait_seconds=900.0, poll_interval_seconds=5.0, clock=clock, sleeper=clock.sleep)

    def dispatch(model_id: str):
        raise RuntimeError("429 rate limit")

    res = pool.run_with_pool(dispatch)
    assert res.status == "MODEL_POOL_UNAVAILABLE"
    assert res.elapsed_seconds >= 900.0
    assert set(res.model_states.keys()) == set(pool_mod.ALLOWED_FREE_MODELS)
    for st in res.model_states.values():
        assert st["last_error_category"] == pool_mod.PoolErrorCategory.RATE_LIMIT


def test_paid_or_unknown_model_rejected_before_cli():
    with pytest.raises(ValueError):
        pool_mod.FreeModelPool(models=("gpt-4o",))

    with patch.object(runner.subprocess, "Popen") as mock_popen:
        with pytest.raises(ValueError):
            runner.cli_model_id("gpt-4o")
    mock_popen.assert_not_called()


def test_single_model_permanent_error_isolates_only_that_model():
    clock = FakeClock()
    pool = pool_mod.FreeModelPool(clock=clock, sleeper=clock.sleep)
    called: list[str] = []

    def dispatch(model_id: str):
        called.append(model_id)
        if model_id == "iceman-contributor-free":
            raise RuntimeError("HTTP 401 unauthorized for this model")
        return {"ok": True, "model": model_id}

    res = pool.run_with_pool(dispatch)
    assert res.status == "SUCCESS"
    assert res.model_id == "beam-free"
    assert called == ["iceman-contributor-free", "beam-free"]


def test_global_config_error_stops_immediately():
    clock = FakeClock()
    pool = pool_mod.FreeModelPool(clock=clock, sleeper=clock.sleep)

    def dispatch(model_id: str):
        raise RuntimeError("OpenCode CLI was not found on PATH.")

    res = pool.run_with_pool(dispatch)
    assert res.status == "NON_RETRYABLE_ERROR"
    assert res.attempts == 1


def test_orchestrator_dispatch_entry_uses_free_model_pool():
    import scripts.worker_orchestrator as wo

    clock = FakeClock()
    called: list[str] = []

    def fake_start(model_id: str):
        called.append(model_id)
        if model_id == "iceman-contributor-free":
            raise RuntimeError("429 rate limit")
        return {"job_id": f"cli-{model_id}"}

    res = wo.dispatch_with_free_model_pool(fake_start, clock=clock, sleeper=clock.sleep)
    assert res.status == "SUCCESS"
    assert res.model_id == "beam-free"
    assert called == ["iceman-contributor-free", "beam-free"]
