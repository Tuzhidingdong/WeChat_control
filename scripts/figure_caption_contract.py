"""Figure-ID keyed validation around the existing WeChat caption pipeline.

Translation remains owned by worker_orchestrator._translate_text_asset.
Grounding and deterministic Markdown repair remain owned by literature_typesetter.
This module only validates the Translator's structured caption package and adapts
that package to the existing grounding repair entry point.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any


_BLOCK_RE = re.compile(
    r"^FIGURE_ID:[ \t]*(\d+)[ \t]*\r?\n"
    r"ALLOWED_SUBPANELS:[ \t]*([^\r\n]*)\r?\n"
    r"ORIGINAL_CAPTION:[ \t]*\r?\n"
    r"(.*?)(?=^FIGURE_ID:[ \t]*\d+[ \t]*$|\Z)",
    re.MULTILINE | re.DOTALL,
)
_MATERIAL_ID_RE = re.compile(r"(?<![A-Za-z0-9])([A-Za-z][A-Za-z0-9]*-\d+(?:\.\d+)?)(?![A-Za-z0-9])")
# Generic unit negative exponents are numeric units, not sample/material identifiers.
_MATERIAL_ID_UNIT_PREFIXES = frozenset({
    "cm", "mm", "nm", "um", "μm", "pm", "km", "m", "s", "h", "hr", "hrs",
    "min", "day", "yr", "mol", "kg", "mg", "ug", "μg", "g", "l", "ml",
    "ul", "μl", "k", "v", "mv", "uv", "μv", "a", "ma", "ua", "μa", "w",
    "mw", "kw", "j", "kj", "ev", "kev", "mev", "pa", "kpa", "mpa", "gpa",
    "hz", "khz", "mhz", "ghz", "ppm", "ppb", "bar", "atm", "ohm",
})


def _material_identifier_counts(text: str) -> Counter[str]:
    return Counter(
        token for token in _MATERIAL_ID_RE.findall(text or "")
        if token.rsplit("-", 1)[0].casefold() not in _MATERIAL_ID_UNIT_PREFIXES
    )


def _non_si_figures(figures: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result = []
    for fig in figures:
        label = str(fig.get("label") or "").strip()
        caption = str(fig.get("full_caption") or fig.get("caption") or "").strip()
        if re.match(r"^(?:Figure|Fig\.)\s*S\d+\b", label, re.I):
            continue
        if re.match(r"^(?:Figure|Fig\.)\s*S\d+\b", caption, re.I):
            continue
        result.append(fig)
    return sorted(result, key=lambda item: int(item.get("fig_id", item.get("fig_num", 0))))


def _parse_blocks(text: str, *, source: bool) -> dict[int, dict[str, str]]:
    normalized = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    declared_ids = [
        int(match.group(1))
        for match in re.finditer(r"(?m)^FIGURE_ID:[ \t]*(\d+)[ \t]*$", normalized)
    ]
    records: dict[int, dict[str, str]] = {}
    for match in _BLOCK_RE.finditer(normalized):
        fid = int(match.group(1))
        allowed = [
            item.strip().lower()
            for item in re.split(r"[,，、\s]+", match.group(2).strip())
            if item.strip()
        ]
        caption = match.group(3).strip()
        caption = re.sub(
            r"(?s)\n?<<<UNCERTAIN_SEGMENTS_JSON>>>.*?<<<END_UNCERTAIN_SEGMENTS_JSON>>>\s*$",
            "",
            caption,
        ).strip()
        if fid in records:
            raise ValueError(
                f"FIGURE_ID {fid} occurs more than once in "
                f"{'source' if source else 'translated'} caption blocks."
            )
        records[fid] = {
            "allowed_subpanels": ",".join(allowed),
            "caption": caption,
        }
    if len(declared_ids) != len(records) or declared_ids != list(records):
        kind = "source" if source else "translated"
        raise ValueError(
            f"{kind.title()} caption block headers are malformed or incomplete: "
            f"declared FIGURE_IDs={declared_ids}, parsed FIGURE_IDs={list(records)}."
        )
    return records


def _cjk_count(text: str) -> int:
    return len(re.findall(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]", text or ""))


def validate_figure_caption_translation(
    captions_source: str,
    captions_zh: str,
    expected_figures: list[dict[str, Any]],
) -> dict[int, str]:
    """Return canonical translated caption bodies or raise on any ID/coverage defect."""
    figures = _non_si_figures(expected_figures)
    expected_ids = [int(fig.get("fig_id", fig.get("fig_num", 0))) for fig in figures]
    if any(fid <= 0 for fid in expected_ids):
        raise ValueError("The PDF bundle contains an invalid main-text FIGURE_ID.")

    src = _parse_blocks(captions_source, source=True)
    zh = _parse_blocks(captions_zh, source=False)
    if not expected_ids:
        if src or zh:
            raise ValueError("Caption records exist, but the PDF bundle has no main-text figures.")
        return {}

    errors: list[str] = []
    if list(src) != expected_ids:
        errors.append(f"Source FIGURE_ID order/inventory {list(src)} does not match PDF order {expected_ids}.")
    if list(zh) != expected_ids:
        errors.append(f"Translated FIGURE_ID order/inventory {list(zh)} does not match PDF order {expected_ids}.")

    from scripts.literature_typesetter import _extract_caption_subpanels

    translated: dict[int, str] = {}
    for fig in figures:
        fid = int(fig.get("fig_id", fig.get("fig_num", 0)))
        source_record = src.get(fid)
        translated_record = zh.get(fid)
        if not source_record or not source_record["caption"].strip():
            errors.append(f"FIGURE_ID {fid} has no complete source caption.")
            continue
        if not translated_record:
            errors.append(f"FIGURE_ID {fid} has no translated caption.")
            continue
        if translated_record["allowed_subpanels"] != source_record["allowed_subpanels"]:
            errors.append(f"FIGURE_ID {fid} changed the ALLOWED_SUBPANELS metadata.")
            continue

        caption = translated_record["caption"].strip()
        if not caption:
            errors.append(f"FIGURE_ID {fid} has an empty translated caption.")
            continue
        source_length = len(re.sub(r"\s+", "", source_record["caption"]))
        minimum_cjk = max(20, math.ceil(source_length * 0.16))
        actual_cjk = _cjk_count(caption)
        if actual_cjk < minimum_cjk:
            errors.append(
                f"FIGURE_ID {fid} caption is abbreviated/incomplete: {actual_cjk} Chinese characters; "
                f"minimum required by source length is {minimum_cjk}."
            )
            continue

        allowed = [item for item in source_record["allowed_subpanels"].split(",") if item]
        found = set(_extract_caption_subpanels(caption))
        missing_panels = [panel for panel in allowed if panel not in found]
        if missing_panels:
            errors.append(f"FIGURE_ID {fid} translated caption omits source subpanels {missing_panels}.")
            continue

        translated[fid] = re.sub(
            r"^(?:图\s*\d+|Fig(?:ure)?\.?\s*\d+)\s*(?:[｜|：:、，,。.]\s*)?",
            "",
            caption,
            flags=re.I,
        ).strip()

    if errors:
        raise ValueError("Figure-caption contract failed: " + " | ".join(errors))
    return translated


def validate_figure_caption_chunk_translation(
    source_text: str,
    translated_text: str,
    protection_manifest: Any = None,
):
    """Use the established translation validator after checking caption-specific structure.

    Material/sample names such as HAF-0.4 are identifiers, not signed numeric values.
    They are count-checked exactly, then masked only for the generic numeric validator.
    """
    from scripts.translation_validator import (
        TranslationValidationResult,
        validate_translation_chunk,
    )

    try:
        src_records = _parse_blocks(source_text, source=True)
        expected_figures = [
            {
                "fig_id": fid,
                "label": f"Fig. {fid}",
                "subpanels_detected": [
                    item for item in record["allowed_subpanels"].split(",") if item
                ],
                "full_caption": record["caption"],
            }
            for fid, record in src_records.items()
        ]
        validate_figure_caption_translation(source_text, translated_text, expected_figures)
    except (TypeError, ValueError) as exc:
        return TranslationValidationResult(
            is_valid=False,
            reason_code="FIGURE_CAPTION_CONTRACT",
            summary=str(exc),
            blocking_errors=[f"FIGURE_CAPTION_CONTRACT: {exc}"],
        )

    translated = translated_text or ""
    if protection_manifest is not None and getattr(protection_manifest, "items", None):
        from scripts.scientific_protection import restore_and_verify_placeholders

        restored, check = restore_and_verify_placeholders(translated, protection_manifest)
        if not check.ok:
            return TranslationValidationResult(
                is_valid=False,
                reason_code="PLACEHOLDER_MISMATCH",
                summary=f"L1 占位符校验失败: {'; '.join(check.errors)}",
                blocking_errors=list(check.errors),
            )
        translated = restored

    source_labels = _material_identifier_counts(source_text)
    translated_labels = _material_identifier_counts(translated)
    if source_labels != translated_labels:
        return TranslationValidationResult(
            is_valid=False,
            reason_code="IDENTIFIER_MISMATCH",
            summary=(
                "图注中的材料/样品编号未按原文保留: "
                f"missing={dict(source_labels - translated_labels)}, "
                f"extra={dict(translated_labels - source_labels)}"
            ),
            identifier_mismatches=[
                f"material labels: missing={dict(source_labels - translated_labels)}, "
                f"extra={dict(translated_labels - source_labels)}"
            ],
            blocking_errors=["IDENTIFIER_MISMATCH: material/sample labels changed."],
        )

    masked_source = source_text or ""
    masked_translation = translated
    for index, label in enumerate(sorted(source_labels)):
        number = index
        suffix = ""
        while True:
            suffix = chr(65 + (number % 26)) + suffix
            number = number // 26 - 1
            if number < 0:
                break
        token = f"MATERIALIDENTIFIER{suffix}"
        masked_source = masked_source.replace(label, token)
        masked_translation = masked_translation.replace(label, token)
    return validate_translation_chunk(masked_source, masked_translation)


def assemble_slot1_figure_captions(
    markdown: str,
    bundle: dict[str, Any],
    captions_source: str,
    captions_zh: str,
    figures_cdn_map: dict[int, str],
) -> str:
    """Adapt approved translations to the existing deterministic grounding/repair routine."""
    figures = _non_si_figures(list(bundle.get("figures") or []))
    caption_map = validate_figure_caption_translation(captions_source, captions_zh, figures)
    from scripts.literature_typesetter import auto_repair_and_verify_grounding

    return auto_repair_and_verify_grounding(
        {"figures": figures},
        markdown,
        figures_cdn_map,
        approved_captions=caption_map,
    )
