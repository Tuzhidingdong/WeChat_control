from __future__ import annotations

import hashlib
import json
import os
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.request import Request, urlopen


API_URL = "https://opencode.ai/inference/go/v1/models"
USER_AGENT = "wechat-control-model-governance/1.0"


class ModelCatalogError(RuntimeError):
    """Raised when neither a valid live model catalog nor a usable cache is available."""


@dataclass(frozen=True)
class ModelCatalogSnapshot:
    models: list[dict[str, Any]]
    source: str
    fetched_at: str | None
    attempted_at: str
    snapshot_sha256: str
    warning: str | None = None


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _validate_models(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list) or not value:
        raise ValueError("Model catalog must contain a non-empty data array.")

    models: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, item in enumerate(value):
        if not isinstance(item, dict):
            raise ValueError(f"Model entry {index} is not an object.")
        model_id = item.get("id")
        if not isinstance(model_id, str) or not model_id.strip():
            raise ValueError(f"Model entry {index} has no valid id.")
        if model_id in seen:
            raise ValueError(f"Duplicate model id in catalog: {model_id}")
        seen.add(model_id)
        models.append(item)
    return models


def _canonical_sha256(models: list[dict[str, Any]]) -> str:
    encoded = json.dumps(
        models, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, path)
    except Exception:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def _read_cache(cache_path: Path, metadata_path: Path) -> tuple[list[dict[str, Any]], str | None]:
    with cache_path.open("r", encoding="utf-8") as stream:
        models = _validate_models(json.load(stream))

    fetched_at: str | None = None
    try:
        with metadata_path.open("r", encoding="utf-8") as stream:
            metadata = json.load(stream)
        if isinstance(metadata, dict):
            value = metadata.get("fetched_at")
            fetched_at = value if isinstance(value, str) else None
    except (OSError, json.JSONDecodeError):
        pass
    return models, fetched_at


def load_model_catalog(
    cache_path: str | Path,
    metadata_path: str | Path | None = None,
    api_url: str = API_URL,
    timeout_seconds: int = 30,
    opener: Callable[..., Any] | None = None,
) -> ModelCatalogSnapshot:
    """Refresh the Go model directory and reuse the last valid cache on failure."""
    cache_path = Path(cache_path)
    metadata_path = Path(metadata_path) if metadata_path else cache_path.with_name(
        "go_models_cost.meta.json"
    )
    attempted_at = _utc_now()
    request = Request(
        api_url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
        },
    )
    open_request = opener or urlopen

    try:
        with open_request(request, timeout=timeout_seconds) as response:
            payload = json.load(response)

        if not isinstance(payload, dict):
            raise ValueError("Model catalog response is not a JSON object.")
        models = _validate_models(payload.get("data"))
        fetched_at = _utc_now()
        snapshot_hash = _canonical_sha256(models)

        # Preserve complete model objects and only replace the cache after validation.
        _atomic_write_json(cache_path, models)
        metadata = {
            "schema_version": 1,
            "api_url": api_url,
            "fetched_at": fetched_at,
            "last_attempt_at": attempted_at,
            "model_count": len(models),
            "snapshot_sha256": snapshot_hash,
            "source": "live",
        }
        warning = None
        try:
            _atomic_write_json(metadata_path, metadata)
        except OSError as exc:
            warning = f"Catalog refreshed, but metadata sidecar could not be written: {exc}"

        return ModelCatalogSnapshot(
            models=models,
            source="live",
            fetched_at=fetched_at,
            attempted_at=attempted_at,
            snapshot_sha256=snapshot_hash,
            warning=warning,
        )
    except Exception as live_error:
        try:
            models, cached_fetched_at = _read_cache(cache_path, metadata_path)
        except Exception as cache_error:
            raise ModelCatalogError(
                "OpenCode Go model query failed and no valid cached catalog is available. "
                f"Live error: {live_error}; cache error: {cache_error}"
            ) from live_error

        return ModelCatalogSnapshot(
            models=models,
            source="stale_cache",
            fetched_at=cached_fetched_at,
            attempted_at=attempted_at,
            snapshot_sha256=_canonical_sha256(models),
            warning=f"Live model query failed; reused last valid cache: {live_error}",
        )
