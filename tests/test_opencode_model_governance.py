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

    def test_dynamic_model_names_and_availability_are_taken_from_live_catalogue(self):
        listed = make_model("model-current-id", 0, 0)
        listed["name"] = "Name supplied by today's catalogue"
        listed["status"] = "active"
        retired = make_model("model-retired", 0, 0)
        retired["name"] = "Old name"
        retired["status"] = "deprecated"
        disabled = make_model("model-disabled", 0, 0)
        disabled["enabled"] = False

        candidates = rank_models(
            [listed, retired, disabled],
            "classification",
            {"roles": {}},
        )

        self.assertEqual([item["model_id"] for item in candidates], ["model-current-id"])
        self.assertEqual(candidates[0]["name"], "Name supplied by today's catalogue")
        self.assertEqual(candidates[0]["model_status"], "active")
        self.assertEqual(candidates[0]["availability"], "available")

    def test_runtime_dispatch_routes_reject_stale_catalogue_fallback(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from scripts import worker_orchestrator

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config_dir = root / "config"
            config_dir.mkdir()
            (config_dir / "opencode_models_policy.example.json").write_text(
                json.dumps({"roles": {}}),
                encoding="utf-8",
            )
            cache_key = str(root.resolve())
            worker_orchestrator._MODEL_ROUTE_CACHE.pop(cache_key, None)
            snapshot = SimpleNamespace(
                source="stale_cache",
                fetched_at="2026-11-01T00:00:00+00:00",
                snapshot_sha256="old-snapshot",
                models=[make_model("old-free-model", 0, 0)],
            )
            try:
                with patch.object(worker_orchestrator, "load_model_catalog", return_value=snapshot):
                    with self.assertRaisesRegex(ModelCatalogError, "stale cached catalogue"):
                        worker_orchestrator._load_runtime_model_routes(str(root))
            finally:
                worker_orchestrator._MODEL_ROUTE_CACHE.pop(cache_key, None)

    def test_model_attempt_ledger_records_name_status_and_catalogue_provenance(self):
        from unittest.mock import patch
        from scripts import worker_orchestrator

        candidate = {
            "model_id": "live-model-id",
            "name": "Current display name",
            "model_status": "active",
            "pricing_class": "free",
            "prices_per_million_tokens": {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0},
            "estimated_cost_usd": 0.0,
            "catalog_source": "live",
            "catalog_fetched_at": "2026-11-13T12:00:00+00:00",
            "catalog_snapshot_sha256": "fresh-snapshot-sha",
        }
        with patch.object(worker_orchestrator, "append_usage_record") as append:
            worker_orchestrator._record_model_attempt(
                project_root="project",
                role="classification",
                model_id="live-model-id",
                job_id="job-1",
                state="completed",
                started_at=0.0,
                catalog_source="live",
                candidate=candidate,
                usage={"input_tokens": 12, "output_tokens": 3},
            )
        payload = append.call_args.args[1]
        self.assertEqual(payload["model_name"], "Current display name")
        self.assertEqual(payload["model_status"], "active")
        self.assertEqual(payload["catalog_source"], "live")
        self.assertEqual(payload["catalog_fetched_at"], "2026-11-13T12:00:00+00:00")
        self.assertEqual(payload["catalog_snapshot_sha256"], "fresh-snapshot-sha")


class FakeTranslationWorkerClient:
    def __init__(self, translation_status="PASS"):
        self.calls = []
        self.translation_status = translation_status

    def start_worker(
        self,
        raw_root,
        role,
        task,
        model_id,
        worker_slot,
        session_strategy,
        allow_over_limit,
        artifact_path=None,
        input_signature=None,
    ):
        self.calls.append(
            {"role": role, "model_id": model_id, "worker_slot": worker_slot}
        )
        if role == "translator":
            import re
            from scripts.worker_artifacts import prepare_worker_artifact

            source_match = re.search(
                r"SOURCE CHUNK BEGIN\n(.*?)\nSOURCE CHUNK END",
                task,
                re.DOTALL,
            )
            if not source_match or not artifact_path or not input_signature:
                raise AssertionError(
                    "Translator dispatch is missing its source or Controller artifact identity."
                )
            # The real Worker returns final text only. The Controller-side
            # adapter persists that response using the shared artifact protocol.
            prepare_worker_artifact(
                artifact_path,
                content="中文译文：\n" + source_match.group(1),
                role="translator",
                model_id=model_id,
                input_signature=input_signature,
            )
        elif role == "reviewer":
            import re

            target_match = re.search(
                r"(?m)^Write the report directly to:\n(.+)$",
                task,
            )
            if not target_match:
                raise AssertionError("Translation Reviewer prompt is missing its report path.")
            target = Path(target_match.group(1))
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(
                f"TRANSLATION_STATUS: {self.translation_status}\n\nMocked translation review.\n",
                encoding="utf-8",
            )
        return {"job_id": f"test-job-{len(self.calls)}"}

    def wait_result(self, job_id, raw_root, timeout_seconds, poll_interval):
        return {"state": "completed"}

    def job_result(self, job_id, raw_root):
        return {
            "state": "completed",
            "usage_so_far": {"input_tokens": 100, "output_tokens": 80},
        }

    def cancel_worker(self, job_id, raw_root):
        return {"success": True}


class TranslationWorkerTests(unittest.TestCase):
    def test_chunk_split_preserves_long_paragraph_characters(self):
        from scripts import worker_orchestrator

        paragraph = "A scientific paragraph with values 1.25 mS cm-1 and 25 degrees. " * 3
        chunks = worker_orchestrator._split_translation_chunks(
            paragraph,
            max_chars=40,
        )
        self.assertGreater(len(chunks), 1)
        self.assertEqual("".join(chunks), paragraph)
        self.assertTrue(all(chunk[-1] in ".?!。？！;； \t" for chunk in chunks[:-1]))

    def test_translation_numeric_guard_detects_missing_values(self):
        from scripts import worker_orchestrator

        source = "Conductivity reached 1.25 mS cm-1 at 25 °C with n=3."
        preserved = "电导率达到 1.25 mS cm-1，温度为 25 °C，n=3。"
        missing = "电导率达到 1.2 mS cm-1，温度为 25 °C，n=3。"
        self.assertTrue(
            worker_orchestrator._translation_chunk_is_valid(source, preserved)
        )
        self.assertFalse(
            worker_orchestrator._translation_chunk_is_valid(source, missing)
        )

    def test_full_translation_is_reviewed_and_reused_by_hash(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        from scripts import worker_orchestrator

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            paper_dir = root / "run" / "paper"
            paper_dir.mkdir(parents=True)
            source_path = paper_dir / "full_text_extracted.md"
            source_path.write_text(
                "# Results\n\nThe capacity reached 245 mAh g-1 at 25 °C.\n\n"
                "The ionic conductivity was 1.25 mS cm-1.\n",
                encoding="utf-8",
            )
            bundle_path = paper_dir / "full_paper_bundle.json"
            bundle_path.write_text(
                json.dumps(
                    {
                        "meta": {"title": "Test paper"},
                        "figures": [
                            {
                                "fig_id": 1,
                                "subpanels_detected": ["a", "b"],
                                "full_caption": "Figure 1. (a) Capacity 245; (b) conductivity 1.25.",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            client = FakeTranslationWorkerClient()
            candidate = {
                "model_id": "test-free-translator",
                "pricing_class": "free",
                "estimated_cost_usd": 0.0,
            }

            with (
                patch.object(
                    worker_orchestrator,
                    "core",
                    SimpleNamespace(CLIENT=client),
                    create=True,
                ),
                patch.object(worker_orchestrator, "HAS_OPENCODE", True),
                patch.object(worker_orchestrator, "_record_model_attempt"),
            ):
                first = worker_orchestrator.run_full_translation_worker(
                    project_root=str(root),
                    paper_bundle_path=bundle_path,
                    translator_candidates=[candidate],
                    reviewer_candidates=[{**candidate, "model_id": "test-reviewer"}],
                    catalog_source="test",
                )
                self.assertTrue(first["success"], first)
                self.assertEqual(
                    client.calls[-1]["role"],
                    "reviewer",
                )
                self.assertEqual(
                    worker_orchestrator._translation_chunk_is_valid(
                        source_path.read_text(encoding="utf-8"),
                        Path(first["full_translation_path"]).read_text(encoding="utf-8"),
                    ),
                    True,
                )
                call_count = len(client.calls)

                second = worker_orchestrator.run_full_translation_worker(
                    project_root=str(root),
                    paper_bundle_path=bundle_path,
                    translator_candidates=[candidate],
                    reviewer_candidates=[{**candidate, "model_id": "test-reviewer"}],
                    catalog_source="test-cache",
                )
                self.assertTrue(second["success"], second)
                self.assertTrue(second["reused_cache"])
                self.assertEqual(len(client.calls), call_count)

                manifest = json.loads(
                    Path(first["manifest_path"]).read_text(encoding="utf-8")
                )
                self.assertTrue(manifest["complete"])
                self.assertEqual(manifest["review_status"], "PASS")
                self.assertEqual(
                    manifest["source_sha256"],
                    worker_orchestrator._sha256_bytes(
                        source_path.read_bytes()
                    ),
                )


    def test_translation_reviewer_fail_blocks_complete_package(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        from scripts import worker_orchestrator

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            paper_dir = root / "run" / "paper"
            paper_dir.mkdir(parents=True)
            source_path = paper_dir / "full_text_extracted.md"
            source_path.write_text(
                "The capacity was 245 mAh g-1 at 25 °C.\n",
                encoding="utf-8",
            )
            bundle_path = paper_dir / "full_paper_bundle.json"
            bundle_path.write_text(
                json.dumps({"meta": {}, "figures": []}),
                encoding="utf-8",
            )
            client = FakeTranslationWorkerClient(translation_status="FAIL")
            candidate = {
                "model_id": "test-model",
                "pricing_class": "free",
                "estimated_cost_usd": 0.0,
            }
            with (
                patch.object(
                    worker_orchestrator,
                    "core",
                    SimpleNamespace(CLIENT=client),
                    create=True,
                ),
                patch.object(worker_orchestrator, "HAS_OPENCODE", True),
                patch.object(worker_orchestrator, "_record_model_attempt"),
            ):
                result = worker_orchestrator.run_full_translation_worker(
                    project_root=str(root),
                    paper_bundle_path=bundle_path,
                    translator_candidates=[candidate],
                    reviewer_candidates=[{**candidate, "model_id": "test-reviewer"}],
                    catalog_source="test",
                )
            self.assertFalse(result["success"])
            manifest = json.loads(
                Path(result["manifest_path"]).read_text(encoding="utf-8")
            )
            self.assertFalse(manifest["complete"])
            self.assertEqual(manifest["review_status"], "FAIL")


if __name__ == "__main__":
    unittest.main()
