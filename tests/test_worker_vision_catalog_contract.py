from __future__ import annotations

import ast
import hashlib
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from scripts import pdf_vision_fallback as pvf
from scripts import worker_orchestrator as wo


def _policy_with_catalog() -> dict[str, Any]:
    return {
        "catalog": {
            "cache_path": "vision-cache/models.json",
            "metadata_path": "vision-cache/models.meta.json",
            "timeout_seconds": 17,
        }
    }


def _strict_catalog_loader(root: Path, calls: list[dict[str, Any]]):
    # The keyword-only signature intentionally rejects the retired api_url argument.
    def load_model_catalog(
        *,
        cache_path: str | Path,
        metadata_path: str | Path,
        project_root: str | Path,
        timeout_seconds: int,
    ) -> SimpleNamespace:
        observed_root = Path(project_root).resolve()
        assert observed_root == root.resolve()
        calls.append(
            {
                "cache_path": Path(cache_path),
                "metadata_path": Path(metadata_path),
                "project_root": observed_root,
                "timeout_seconds": timeout_seconds,
            }
        )
        return SimpleNamespace(
            models=[{"providerID": "test-provider", "id": "vision-model"}],
            source="live",
        )

    return load_model_catalog


def test_pdf_vision_recovery_uses_project_root_and_reaches_vision(
    tmp_path: Path, monkeypatch
) -> None:
    pdf_path = tmp_path / "paper.pdf"
    pdf_path.write_bytes(b"%PDF-1.4\\nfake\\n")
    calls: list[dict[str, Any]] = []
    vision_calls: list[dict[str, Any]] = []

    monkeypatch.setattr(wo, "load_model_policy", lambda *_a, **_kw: _policy_with_catalog())
    monkeypatch.setattr(wo, "load_model_catalog", _strict_catalog_loader(tmp_path, calls))

    def fake_recover(**kwargs: Any) -> dict[str, Any]:
        vision_calls.append(kwargs)
        return {
            "visual_translation_zh": "视觉模型给出的中文译文。",
            "visual_source_transcription": "The source sentence from the PDF.",
            "page_numbers": [1],
            "pdf_sha256": hashlib.sha256(pdf_path.read_bytes()).hexdigest(),
            "model_id": "test-provider/vision-model",
            "called_at": "2026-12-01T00:00:00Z",
        }

    monkeypatch.setattr(pvf, "recover_subchunk_via_pdf_vision", fake_recover)
    output_path = tmp_path / "sections" / "chunk.md"
    evidence_dir = tmp_path / "diagnostics" / "vision"
    failure: dict[str, Any] = {}

    record, translated, visual_source = wo._attempt_chunk_pdf_vision_recovery(
        project_root=tmp_path,
        pdf_path=pdf_path,
        target_id="chunk-001",
        source_text="The source sentence from the PDF.",
        input_sha=hashlib.sha256(b"input").hexdigest(),
        out_path=output_path,
        evidence_dir=evidence_dir,
        failure_out=failure,
    )

    assert record is not None
    assert translated == "视觉模型给出的中文译文。"
    assert visual_source == "The source sentence from the PDF."
    assert failure == {}
    assert len(calls) == 1
    assert calls[0] == {
        "cache_path": tmp_path / "vision-cache" / "models.json",
        "metadata_path": tmp_path / "vision-cache" / "models.meta.json",
        "project_root": tmp_path.resolve(),
        "timeout_seconds": 17,
    }
    assert len(vision_calls) == 1
    assert vision_calls[0]["project_root"] == tmp_path
    assert vision_calls[0]["models"] == [{"providerID": "test-provider", "id": "vision-model"}]
    assert record["post_recovery_validation"]["reason_code"] == "SKIPPED_BY_USER_REQUEST"
    assert record["vision_translation_unvalidated"] is True


def test_pdf_page_vision_uses_project_root_catalog_contract(
    tmp_path: Path, monkeypatch
) -> None:
    pdf_path = tmp_path / "paper.pdf"
    pdf_path.write_bytes(b"%PDF-1.4\\nfake\\n")
    calls: list[dict[str, Any]] = []
    adjudication_calls: list[dict[str, Any]] = []

    monkeypatch.setattr(
        wo,
        "_detect_suspected_pdf_tail_spans",
        lambda _text: [{"span_id": "span-1", "page_number": 1, "text": "footer"}],
    )
    monkeypatch.setattr(wo, "load_model_policy", lambda *_a, **_kw: _policy_with_catalog())
    monkeypatch.setattr(wo, "load_model_catalog", _strict_catalog_loader(tmp_path, calls))

    def fake_adjudicate(**kwargs: Any) -> dict[str, Any]:
        adjudication_calls.append(kwargs)
        return {
            "status": "COMPLETED",
            "judgments": [{"span_id": "span-1", "decision": "KEEP"}],
        }

    monkeypatch.setattr(pvf, "adjudicate_pdf_page_suspected_spans", fake_adjudicate)
    text, result = wo._adjudicate_and_filter_pdf_tail_pollution(
        source_text="Body text with footer.",
        pdf_path=pdf_path,
        translation_dir=tmp_path / "translation",
        project_root=str(tmp_path),
    )

    assert text == "Body text with footer."
    assert result["status"] == "COMPLETED"
    assert len(calls) == 1
    assert calls[0]["project_root"] == tmp_path.resolve()
    assert calls[0]["timeout_seconds"] == 17
    assert len(adjudication_calls) == 1
    assert adjudication_calls[0]["project_root"] == tmp_path
    assert adjudication_calls[0]["models"] == [{"providerID": "test-provider", "id": "vision-model"}]


def test_all_worker_vision_catalog_calls_follow_the_new_interface() -> None:
    source = Path(wo.__file__).read_text(encoding="utf-8")
    module = ast.parse(source)
    expected_owners = {
        "_attempt_chunk_pdf_vision_recovery",
        "_run_chunk_provenance_gate",
        "_adjudicate_and_filter_pdf_tail_pollution",
    }
    found: dict[str, ast.Call] = {}

    class CatalogCallVisitor(ast.NodeVisitor):
        def __init__(self) -> None:
            self.function_stack: list[str] = []

        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            self.function_stack.append(node.name)
            self.generic_visit(node)
            self.function_stack.pop()

        def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
            self.function_stack.append(node.name)
            self.generic_visit(node)
            self.function_stack.pop()

        def visit_Call(self, node: ast.Call) -> None:
            if isinstance(node.func, ast.Name) and node.func.id == "load_model_catalog":
                owner = next(
                    (name for name in reversed(self.function_stack) if name in expected_owners),
                    None,
                )
                assert owner is not None, "Found an unexpected load_model_catalog call site."
                assert owner not in found, f"Duplicate catalog call in {owner}."
                found[owner] = node
            self.generic_visit(node)

    CatalogCallVisitor().visit(module)

    assert set(found) == expected_owners
    for owner, call in found.items():
        keywords = {item.arg: item.value for item in call.keywords if item.arg}
        assert "api_url" not in keywords, owner
        assert isinstance(keywords.get("project_root"), ast.Name), owner
        assert keywords["project_root"].id == "root", owner
        assert {"cache_path", "metadata_path", "timeout_seconds"} <= set(keywords), owner
