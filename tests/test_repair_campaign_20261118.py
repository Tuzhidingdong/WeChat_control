from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import translation_validator as tv
from scripts import worker_orchestrator as wo
from scripts.scientific_protection import protect_high_risk_identifiers


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def test_doi_boundary_newline_and_numbered_reference() -> None:
    src = (
        "All data are available at https://doi.org/10.1038/s99999-026-00001-0.\n\n"
        "1.\n"
        "Doe, J. Example reference. Nature 1, 10–20 (2025).\n"
    )
    dois, _ = tv._extract_dois_with_wrap_variants(src)
    assert dict(dois) == {"10.1038/s99999-026-00001-0": 1}

    src_single_nl = (
        "Data at https://doi.org/10.1038/s99999-026-00001-0.\n"
        "1. Doe, J. Example reference.\n"
    )
    dois_single, _ = tv._extract_dois_with_wrap_variants(src_single_nl)
    assert dict(dois_single) == {"10.1038/s99999-026-00001-0": 1}

    wrapped = "See 10.1103/PhysRevLett.\n127.040503 for details."
    dois_wrapped, _ = tv._extract_dois_with_wrap_variants(wrapped)
    assert dict(dois_wrapped) == {"10.1103/physrevlett.127.040503": 1}

    numeric_suffix = "Published at 10.1016/j.cej.2024.150001 in 2024."
    dois_num, _ = tv._extract_dois_with_wrap_variants(numeric_suffix)
    assert dict(dois_num) == {"10.1016/j.cej.2024.150001": 1}


def test_cross_chunk_id_candidate_reuse_invariants(tmp_path: Path) -> None:
    out_dir = tmp_path / "sections"
    diag_root = tmp_path / "diagnostics"
    out_dir.mkdir(parents=True)
    diag_root.mkdir(parents=True)

    src_text = "Catalyst performance reached 95.2% selectivity at 298 K."
    zh_text = "催化剂在 298 K 下选择性达到 95.2%。\n"
    in_sha = _sha(src_text)
    out_sha = _sha(zh_text)
    old_cid = f"body_0001_{in_sha[:10]}"
    new_cid = f"body_0002_{in_sha[:10]}"

    cand_file = out_dir / f"{old_cid}.zh.md"
    cand_file.write_text(zh_text, encoding="utf-8")
    wr_file = out_dir / f"{old_cid}.zh.md.worker_result.json"
    wr_file.write_text(
        json.dumps(
            {
                "job_id": "cli-test-job-1",
                "session_id": "ses-test-1",
                "model_id": "free-model-a",
                "input_signature": in_sha,
                "output_sha256": out_sha,
                "output_path": str(cand_file),
                "remote_job_state": "completed",
            }
        ),
        encoding="utf-8",
    )

    by_sha = wo._collect_historical_candidates_by_sha(
        output_dir=out_dir,
        asset_name="body",
        previous_records=None,
        progress_records=[],
    )
    assert in_sha in by_sha

    _, manifest = protect_high_risk_identifiers(src_text, chunk_id=new_cid)
    prot_sha = _sha(src_text)
    consumed: set[tuple[str, str]] = set()

    # 1. Valid cross-chunk_id reuse
    hit = wo._find_reusable_historical_candidate(
        candidates=by_sha[in_sha],
        asset_name="body",
        chunk_id=new_cid,
        source_chunk=src_text,
        input_sha=in_sha,
        protected_chunk_sha=prot_sha,
        protection_manifest=manifest,
        diagnostics_root=diag_root,
        consumed_candidates=consumed,
    )
    assert hit is not None
    cand, text, path = hit
    assert cand["job_id"] == "cli-test-job-1"
    assert text == zh_text

    # 2. Single consumption invariant
    consumed.add((str(path.resolve()), out_sha))
    hit_second = wo._find_reusable_historical_candidate(
        candidates=by_sha[in_sha],
        asset_name="body",
        chunk_id=f"body_0003_{in_sha[:10]}",
        source_chunk=src_text,
        input_sha=in_sha,
        protected_chunk_sha=prot_sha,
        protection_manifest=manifest,
        diagnostics_root=diag_root,
        consumed_candidates=consumed,
    )
    assert hit_second is None

    # 3. Reject when source text changed
    consumed.clear()
    hit_changed_src = wo._find_reusable_historical_candidate(
        candidates=by_sha[in_sha],
        asset_name="body",
        chunk_id=new_cid,
        source_chunk="Catalyst performance reached 96.0% selectivity at 298 K.",
        input_sha=in_sha,
        protected_chunk_sha=prot_sha,
        protection_manifest=manifest,
        diagnostics_root=diag_root,
        consumed_candidates=consumed,
    )
    assert hit_changed_src is None

    # 4. Reject when prompt_version incompatible
    bad_prompt_cand = dict(by_sha[in_sha][0], prompt_version="v0-old")
    assert (
        wo._find_reusable_historical_candidate(
            candidates=[bad_prompt_cand],
            asset_name="body",
            chunk_id=new_cid,
            source_chunk=src_text,
            input_sha=in_sha,
            protected_chunk_sha=prot_sha,
            protection_manifest=manifest,
            diagnostics_root=diag_root,
            consumed_candidates=consumed,
        )
        is None
    )

    # 5. Reject OUTCOME_UNKNOWN / incomplete
    unknown_cand = dict(by_sha[in_sha][0], remote_job_state="outcome_unknown", state="outcome_unknown")
    assert (
        wo._find_reusable_historical_candidate(
            candidates=[unknown_cand],
            asset_name="body",
            chunk_id=new_cid,
            source_chunk=src_text,
            input_sha=in_sha,
            protected_chunk_sha=prot_sha,
            protection_manifest=manifest,
            diagnostics_root=diag_root,
            consumed_candidates=consumed,
        )
        is None
    )

    # 6. Reject SHA mismatch
    cand_file.write_text("tampered", encoding="utf-8")
    assert (
        wo._find_reusable_historical_candidate(
            candidates=by_sha[in_sha],
            asset_name="body",
            chunk_id=new_cid,
            source_chunk=src_text,
            input_sha=in_sha,
            protected_chunk_sha=prot_sha,
            protection_manifest=manifest,
            diagnostics_root=diag_root,
            consumed_candidates=consumed,
        )
        is None
    )
