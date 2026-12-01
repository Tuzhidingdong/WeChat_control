from __future__ import annotations

import json
import time
from pathlib import Path

from scripts.pdf_vision_fallback import (
    _model_supports_image_metadata,
    record_vision_outcome,
    select_vision_candidates,
)


def _model(
    provider_id: str,
    local_id: str,
    *,
    schema: str = "capabilities",
    input_value=None,
    context: int = 4096,
    output: int = 1024,
    input_price: float = 0.0,
    status: str = "active",
) -> dict:
    record = {
        "providerID": provider_id,
        "id": local_id,
        "type": "chat",
        "status": status,
        "limit": {"context": context, "output": output},
        "cost": [
            {
                "input": input_price,
                "output": 0.0,
                "cache": {"read": 0.0, "write": 0.0},
            }
        ],
    }
    if schema == "capabilities":
        record["capabilities"] = {
            "input": ["text", "image"] if input_value is None else input_value,
            "output": ["text"],
        }
    elif schema == "modalities":
        record["modalities"] = {
            "input": ["text", "image"] if input_value is None else input_value,
            "output": ["text"],
        }
    elif schema == "missing":
        pass
    else:
        raise ValueError(f"Unknown fixture schema: {schema}")
    return record


def _policy() -> dict:
    return {
        "paid_fallback_enabled": False,
        "roles": {
            "translator": {
                "allow_paid_fallback": False,
                "min_context_tokens": 1024,
                "min_output_tokens": 256,
            }
        },
    }


def _read_registry(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_current_capabilities_input_image_metadata_is_selected(tmp_path: Path):
    model = _model("provider-a", "model-alpha")
    path = tmp_path / "registry.json"

    candidates = select_vision_candidates(
        models=[model],
        policy=_policy(),
        registry_path=path,
    )

    assert [item["model_id"] for item in candidates] == ["provider-a/model-alpha"]
    assert candidates[0]["metadata_image"] is True
    registry = _read_registry(path)["models"]
    assert "provider-a/model-alpha" in registry
    assert registry["provider-a/model-alpha"]["provider"] == "provider-a"
    assert "model-alpha" not in registry


def test_legacy_modalities_input_remains_supported(tmp_path: Path):
    model = _model(
        "provider-b",
        "model-beta",
        schema="modalities",
        input_value=["text", "image/jpeg"],
    )

    candidates = select_vision_candidates(
        models=[model],
        policy=_policy(),
        registry_path=tmp_path / "registry.json",
    )

    assert [item["model_id"] for item in candidates] == ["provider-b/model-beta"]


def test_missing_or_malformed_image_capability_metadata_fails_closed(tmp_path: Path):
    models = [
        _model("provider-a", "missing-input", schema="missing"),
        _model("provider-b", "string-input", input_value="image"),
        _model("provider-c", "mixed-input", input_value=["text", "image", 7]),
    ]
    malformed_legacy = _model(
        "provider-d",
        "malformed-legacy",
        schema="modalities",
        input_value={"input": ["image"]},
    )
    models.append(malformed_legacy)

    assert all(not _model_supports_image_metadata(model) for model in models)
    candidates = select_vision_candidates(
        models=models,
        policy=_policy(),
        registry_path=tmp_path / "registry.json",
    )
    assert candidates == []


def test_historical_bare_id_migrates_only_to_recorded_provider(tmp_path: Path):
    local_id = "shared-model"
    models = [
        _model("provider-a", local_id),
        _model("provider-b", local_id),
    ]
    path = tmp_path / "registry.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "models": {
                    local_id: {
                        "provider": "provider-a",
                        "model_id": local_id,
                        "actual_image_support": True,
                        "success_count": 1,
                        "call_count": 9,
                        "consecutive_failures": 0,
                        "cooldown_until": time.time() + 600,
                        "avg_elapsed_s": 4.0,
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    candidates = select_vision_candidates(
        models=models,
        policy=_policy(),
        registry_path=path,
    )

    # The history belongs only to provider-a, so provider-b has no inherited cooldown.
    assert [item["model_id"] for item in candidates] == [
        f"provider-b/{local_id}",
        f"provider-a/{local_id}",
    ]
    assert candidates[1]["vision_registry"]["call_count"] == 9
    registry = _read_registry(path)["models"]
    assert local_id not in registry
    assert registry[f"provider-a/{local_id}"]["provider"] == "provider-a"
    assert registry[f"provider-b/{local_id}"].get("call_count") is None
    assert registry[f"provider-b/{local_id}"].get("actual_image_support") is None


def test_providerless_legacy_record_is_not_guessed_even_when_name_is_unique(tmp_path: Path):
    local_id = "unattributed-model"
    path = tmp_path / "registry.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "models": {
                    local_id: {
                        "model_id": local_id,
                        "actual_image_support": False,
                        "success_count": 0,
                        "call_count": 12,
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    candidates = select_vision_candidates(
        models=[_model("provider-a", local_id)],
        policy=_policy(),
        registry_path=path,
    )

    assert len(candidates) == 1
    assert candidates[0]["vision_registry"].get("actual_image_support") is None
    assert candidates[0]["vision_registry"].get("call_count") is None
    assert local_id in _read_registry(path)["models"]


def test_vision_filter_keeps_existing_policy_and_rotation_order(tmp_path: Path):
    model_ids = [
        "verified-low-usage",
        "verified-high-usage",
        "unknown-history",
        "cooling-model",
        "paid-model",
        "small-context",
        "small-output",
        "disabled-model",
        "text-only-model",
    ]
    models = [
        _model(
            "provider-a",
            local_id,
            input_price=0.01 if local_id == "paid-model" else 0.0,
            context=512 if local_id == "small-context" else 4096,
            output=128 if local_id == "small-output" else 1024,
            status="disabled" if local_id == "disabled-model" else "active",
            input_value=["text"] if local_id == "text-only-model" else ["text", "image"],
        )
        for local_id in model_ids
    ]
    path = tmp_path / "registry.json"
    now = time.time()
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "models": {
                    "provider-a/verified-low-usage": {
                        "provider": "provider-a",
                        "actual_image_support": True,
                        "success_count": 1,
                        "call_count": 2,
                    },
                    "provider-a/verified-high-usage": {
                        "provider": "provider-a",
                        "actual_image_support": True,
                        "success_count": 1,
                        "call_count": 10,
                    },
                    "provider-a/cooling-model": {
                        "provider": "provider-a",
                        "actual_image_support": True,
                        "success_count": 1,
                        "call_count": 0,
                        "cooldown_until": now + 600,
                    },
                },
            }
        ),
        encoding="utf-8",
    )

    candidates = select_vision_candidates(
        models=models,
        policy=_policy(),
        registry_path=path,
    )

    assert [item["model_local_id"] for item in candidates] == [
        "verified-low-usage",
        "verified-high-usage",
        "unknown-history",
        "cooling-model",
    ]


def test_model_directory_changes_are_filtered_dynamically(tmp_path: Path):
    for generation, size in enumerate((1, 4, 2), start=1):
        models = [
            _model(
                f"provider-{generation}-{index}",
                f"model-{generation}-{index}",
            )
            for index in range(size)
        ]
        candidates = select_vision_candidates(
            models=models,
            policy=_policy(),
            registry_path=tmp_path / f"registry-{generation}.json",
        )
        expected = {
            f"provider-{generation}-{index}/model-{generation}-{index}"
            for index in range(size)
        }
        assert {item["model_id"] for item in candidates} == expected
        assert len(candidates) == len(models)


def test_recorded_outcome_uses_exact_provider_qualified_identity(tmp_path: Path):
    path = tmp_path / "registry.json"
    record_vision_outcome(
        model_id="provider-a/nested/model-id",
        provider_id="provider-a",
        success=True,
        actual_image_support=True,
        elapsed_s=3.5,
        registry_path=path,
    )

    entry = _read_registry(path)["models"]["provider-a/nested/model-id"]
    assert entry["provider"] == "provider-a"
    assert entry["provider_id"] == "provider-a"
    assert entry["model_id"] == "nested/model-id"
    assert entry["qualified_model_id"] == "provider-a/nested/model-id"
    assert entry["success_count"] == 1
