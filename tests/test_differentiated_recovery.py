"""Mock regression tests for differentiated translation error recovery."""
from types import SimpleNamespace

from scripts.scientific_protection import protect_high_risk_identifiers
from scripts.translation_validator import validate_translation_chunk
from scripts.worker_orchestrator import (
    _apply_surgical_patches,
    _attempt_deterministic_local_repair,
    _decide_translation_recovery_action,
)


def test_deterministic_doi_repair_and_full_validation_pass():
    source = "See details at 10.1038/s41586-026-99999-0 for the catalyst synthesis."
    _, manifest = protect_high_risk_identifiers(source, chunk_id="c1", attempt_id="a1")
    corrupted = "详见 10.1038/s41586 026 99999 0 中的催化剂合成方法。"
    val = validate_translation_chunk(source, corrupted)
    assert not val.is_valid
    assert val.reason_code == "DOI_MISMATCH"

    repaired, applied = _attempt_deterministic_local_repair(source, corrupted, val, manifest)
    assert applied
    assert "10.1038/s41586-026-99999-0" in repaired
    recheck = validate_translation_chunk(source, repaired)
    assert recheck.is_valid


def test_ambiguous_doi_suffix_not_auto_modified():
    source = "Data available at 10.1038/s41586-026-99999-0."
    _, manifest = protect_high_risk_identifiers(source, chunk_id="c2", attempt_id="a2")
    # Candidate has a different suffix .1; must NOT be guessed or auto-stripped
    candidate = "数据位于 10.1038/s41586-026-99999-0.1。"
    val = SimpleNamespace(
        is_valid=False,
        reason_code="DOI_MISMATCH",
        doi_mismatches={"missing": ["10.1038/s41586-026-99999-0"], "extra": ["10.1038/s41586-026-99999-0.1"]},
    )
    repaired, applied = _attempt_deterministic_local_repair(source, candidate, val, manifest)
    assert not applied
    assert repaired == candidate


def test_doi_repaired_but_numeric_1h_remains_invalid():
    source = "1H chemical shift (ppm) at 10.1038/s41586-026-99999-0."
    _, manifest = protect_high_risk_identifiers(source, chunk_id="c3", attempt_id="a3")
    corrupted = "化学位移 (ppm) 见 10.1038/s41586 026 99999 0。"
    val = validate_translation_chunk(source, corrupted)
    repaired, applied = _attempt_deterministic_local_repair(source, corrupted, val, manifest)
    assert applied
    recheck = validate_translation_chunk(source, repaired)
    assert not recheck.is_valid
    assert recheck.reason_code == "NUMERIC_MISMATCH"
    decision = _decide_translation_recovery_action(
        validation=recheck,
        candidate_text=repaired + ("这是一段足够长的已翻译科学文本。" * 5),
        remote_state="completed",
    )
    assert decision == "TARGETED_PATCH_REPAIR"


def test_placeholder_whitespace_deterministic_recovery():
    from scripts.scientific_protection import restore_and_verify_placeholders
    from scripts.translation_validator import validate_translation_chunk_v2

    source = "Refer to 10.1038/s41586-026-99999-0."
    _, manifest = protect_high_risk_identifiers(source, chunk_id="c4", attempt_id="a4")
    corrupted = "请参见 ⟦ P01 ⟧。"
    val = SimpleNamespace(is_valid=False, reason_code="PLACEHOLDER_MISMATCH", doi_mismatches={})
    repaired, applied = _attempt_deterministic_local_repair(source, corrupted, val, manifest)
    assert applied
    assert "⟦P01⟧" in repaired
    assert "10.1038/s41586-026-99999-0" not in repaired
    recheck = validate_translation_chunk_v2(source, repaired, protection_manifest=manifest)
    assert recheck.is_valid
    restored, report = restore_and_verify_placeholders(repaired, manifest)
    assert report.ok
    assert "10.1038/s41586-026-99999-0" in restored


def test_recovery_decision_routing_and_invalid_patch_rejection():
    long_text = "这是一段足够长的已翻译科学文本。" * 10
    assert (
        _decide_translation_recovery_action(
            validation=SimpleNamespace(reason_code="DOI_MISMATCH", quality_status="TRANSLATION_ERROR"),
            candidate_text=long_text,
            remote_state="completed",
        )
        == "TARGETED_PATCH_REPAIR"
    )
    assert (
        _decide_translation_recovery_action(
            validation=SimpleNamespace(reason_code="UNTRANSLATED_SPAN", quality_status="TRANSLATION_ERROR"),
            candidate_text=long_text,
            remote_state="completed",
        )
        == "FULL_CHUNK_RETRANSLATION"
    )
    assert (
        _decide_translation_recovery_action(
            validation=SimpleNamespace(reason_code="NUMERIC_MISMATCH", quality_status="SOURCE_UNCERTAIN"),
            candidate_text=long_text,
            remote_state="completed",
        )
        == "NEEDS_REVIEW"
    )

    base = "保留原始合格译文内容。"
    patched, count = _apply_surgical_patches(base, "没有PATCH标记的无效全文输出")
    assert count == 0
    assert patched == base
    patched2, count2 = _apply_surgical_patches(
        base, "<<<PATCH_START>>>\n<<<FIND>>>\n不存在的片段\n<<<REPLACE>>>\n新片段\n<<<PATCH_END>>>"
    )
    assert count2 == 0
    assert patched2 == base


def test_placeholder_whitespace_normalization_generic_multi_ids():
    from scripts.scientific_protection import ProtectedItem, ProtectionManifest, restore_and_verify_placeholders
    from scripts.translation_validator import validate_translation_chunk_v2

    source = (
        "See 10.1038/s41586-026-10001-1, 10.1038/s41586-026-10002-2, "
        "and https://example.org/data/17 for details."
    )
    manifest = ProtectionManifest(
        schema_version="1.0",
        chunk_id="c_multi",
        attempt_id="a_multi",
        items=[
            ProtectedItem(
                placeholder_id="⟦P01⟧",
                original_text="10.1038/s41586-026-10001-1",
                entity_type="doi",
                chunk_id="c_multi",
                start_offset=4,
                content_sha256="h1",
                attempt_id="a_multi",
            ),
            ProtectedItem(
                placeholder_id="⟦P02⟧",
                original_text="10.1038/s41586-026-10002-2",
                entity_type="doi",
                chunk_id="c_multi",
                start_offset=32,
                content_sha256="h2",
                attempt_id="a_multi",
            ),
            ProtectedItem(
                placeholder_id="⟦P17⟧",
                original_text="https://example.org/data/17",
                entity_type="url",
                chunk_id="c_multi",
                start_offset=64,
                content_sha256="h17",
                attempt_id="a_multi",
            ),
        ],
    )
    corrupted = "详情请参见 ⟦ P01 ⟧、⟦P02 ⟧ 以及 ⟦ P17⟧。"
    val = SimpleNamespace(is_valid=False, reason_code="PLACEHOLDER_MISMATCH", doi_mismatches={})
    repaired, applied = _attempt_deterministic_local_repair(source, corrupted, val, manifest)
    assert len(applied) == 3
    assert "⟦P01⟧" in repaired and "⟦P02⟧" in repaired and "⟦P17⟧" in repaired
    assert "10.1038/s41586-026-10001-1" not in repaired
    recheck = validate_translation_chunk_v2(source, repaired, protection_manifest=manifest)
    assert recheck.is_valid
    restored, report = restore_and_verify_placeholders(repaired, manifest)
    assert report.ok
    assert "10.1038/s41586-026-10001-1" in restored
    assert "10.1038/s41586-026-10002-2" in restored
    assert "https://example.org/data/17" in restored
