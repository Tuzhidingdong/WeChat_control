from __future__ import annotations

import io
import json
import tempfile
import unittest
from pathlib import Path

from scripts.opencode_model_catalog import ModelCatalogError, load_model_catalog
from scripts.opencode_model_router import rank_models


def make_model(model_id, input_rate, output_rate, cache_read=0, cache_write=0):
    return {
        "id": model_id,
        "name": model_id,
        "context_length": 128000,
        "top_provider": {"max_completion_tokens": 16000},
        "cost": {
            "text": {
                "input": {
                    "price": input_rate,
                    "cache": {"read": cache_read, "write": cache_write},
                },
                "output": {"price": output_rate},
            }
        },
    }


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()


class ModelCatalogTests(unittest.TestCase):
    def test_live_catalog_is_saved_losslessly_with_metadata(self):
        with tempfile.TemporaryDirectory() as temp:
            cache = Path(temp) / "go_models_cost.json"
            meta = Path(temp) / "go_models_cost.meta.json"
            payload = {
                "data": [{
                    "id": "free-model",
                    "name": "Free",
                    "context_length": 100000,
                    "cost": {"text": {"input": {"price": 0}, "output": {"price": 0}}},
                    "extra_price_rule": {"peak": 0.2, "off_peak": 0.1},
                }]
            }

            def opener(request, timeout):
                self.assertEqual(
                    request.full_url,
                    "https://opencode.ai/inference/go/v1/models",
                )
                self.assertEqual(timeout, 30)
                return FakeResponse(json.dumps(payload).encode("utf-8"))

            snapshot = load_model_catalog(cache, meta, opener=opener)
            self.assertEqual(snapshot.source, "live")
            self.assertEqual(json.loads(cache.read_text(encoding="utf-8")), payload["data"])
            metadata = json.loads(meta.read_text(encoding="utf-8"))
            self.assertEqual(metadata["model_count"], 1)
            self.assertEqual(metadata["snapshot_sha256"], snapshot.snapshot_sha256)

    def test_failed_query_reuses_last_valid_cache(self):
        with tempfile.TemporaryDirectory() as temp:
            cache = Path(temp) / "go_models_cost.json"
            meta = Path(temp) / "go_models_cost.meta.json"
            original = [make_model("cached-free", 0, 0)]
            cache.write_text(json.dumps(original), encoding="utf-8")
            meta.write_text(
                json.dumps({"fetched_at": "2026-11-01T00:00:00+00:00"}),
                encoding="utf-8",
            )

            def opener(request, timeout):
                raise TimeoutError("test timeout")

            snapshot = load_model_catalog(cache, meta, opener=opener)
            self.assertEqual(snapshot.source, "stale_cache")
            self.assertEqual(snapshot.models, original)
            self.assertIn("last valid cache", snapshot.warning)

    def test_invalid_live_response_does_not_replace_cache(self):
        with tempfile.TemporaryDirectory() as temp:
            cache = Path(temp) / "go_models_cost.json"
            meta = Path(temp) / "go_models_cost.meta.json"
            original = [make_model("cached-free", 0, 0)]
            cache.write_text(json.dumps(original), encoding="utf-8")

            def opener(request, timeout):
                return FakeResponse(b'{"data": []}')

            snapshot = load_model_catalog(cache, meta, opener=opener)
            self.assertEqual(snapshot.source, "stale_cache")
            self.assertEqual(json.loads(cache.read_text(encoding="utf-8")), original)

    def test_no_cache_and_failed_query_is_fatal(self):
        with tempfile.TemporaryDirectory() as temp:
            cache = Path(temp) / "missing.json"

            def opener(request, timeout):
                raise OSError("offline")

            with self.assertRaises(ModelCatalogError):
                load_model_catalog(cache, opener=opener)


class ModelRouterTests(unittest.TestCase):
    def test_free_models_first_then_paid_models_by_estimated_cost(self):
        models = [
            make_model("paid-expensive", 2.0, 4.0),
            make_model("free-z", 0, 0),
            make_model("paid-cheap", 0.1, 0.2),
            make_model("free-a", 0, 0),
        ]
        policy = {
            "paid_fallback_enabled": True,
            "roles": {
                "writer": {
                    "allow_paid_fallback": True,
                    "allowed_paid_model_ids": ["paid-expensive", "paid-cheap"],
                    "max_estimated_cost_usd": 1.0,
                    "estimated_tokens": {
                        "input": 100000,
                        "output": 10000,
                        "cache_read": 0,
                        "cache_write": 0,
                    },
                }
            },
        }
        ordered = rank_models(models, "writer", policy)
        self.assertEqual(
            [item["model_id"] for item in ordered],
            ["free-z", "free-a", "paid-cheap", "paid-expensive"],
        )

    def test_paid_models_are_not_used_without_explicit_policy(self):
        models = [make_model("free", 0, 0), make_model("paid", 0.1, 0.2)]
        ordered = rank_models(models, "writer", {"roles": {}})
        self.assertEqual([item["model_id"] for item in ordered], ["free"])

    def test_paid_model_requires_allowlist_and_cost_cap(self):
        models = [make_model("paid", 0.1, 0.2)]
        policy = {
            "paid_fallback_enabled": True,
            "roles": {
                "writer": {
                    "allow_paid_fallback": True,
                    "allowed_paid_model_ids": ["paid"],
                    "estimated_tokens": {
                        "input": 100000,
                        "output": 10000,
                        "cache_read": 0,
                        "cache_write": 0,
                    },
                }
            },
        }
        self.assertEqual(rank_models(models, "writer", policy), [])
        policy["roles"]["writer"]["max_estimated_cost_usd"] = 1.0
        self.assertEqual(len(rank_models(models, "writer", policy)), 1)

    def test_unknown_cache_price_is_not_mistaken_for_free(self):
        candidate = make_model("unknown-cache", 0, 0, cache_read=None, cache_write=0)
        self.assertEqual(rank_models([candidate], "writer", {"roles": {}}), [])


if __name__ == "__main__":
    unittest.main()
