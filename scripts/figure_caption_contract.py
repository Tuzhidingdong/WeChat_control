"""Deterministic, figure-ID keyed caption validation and Slot 1 assembly.

The Translator owns semantic translation. The Python pipeline owns figure identity,
caption placement, CDN binding, ordering, and duplicate elimination.
"""
from __future__ import annotations

import math
import re
from typing import Any


_BLOCK_RE = re.compile(
    r"(?m)^FIGURE_ID:[ \\t]*(\\d+)[ \\t]*\\n"
    r"ALLOWED_SUBPANELS:[ \\t]*([^\\r\\n]*)\\r?\\n"
    r"ORIGINAL_CAPTION:[ \\t]*\\r?\\n"
    r"(.*?)(?=^FIGURE_ID:[ \\t]*\\d+[ \\t]*$|\\Z)",
    re.MULTILINE | re.DOTALL,
)
_MARKER_RE = re.compile(r"^\s*<!--\s*FIGURE_CAPTION_SLOT:\s*(\d+)\s*-->\s*$")
_IMAGE_RE = re.compile(r"^\s*!\[(.*?)\]\((https?://[^)\s]+)\)\s*$")
_FIGURE_ALT_RE = re.compile(r"(?i)^\s*(?:图\s*|Fig(?:ure)?\.?\s*)(\d+)\b")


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
    records: dict[int, dict[str, str]] = {}
    normalized = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    for match in _BLOCK_RE.finditer(normalized):
        fid = int(match.group(1))
        allowed = [x.strip().lower() for x in re.split(r"[,，、\s]+", match.group(2).strip()) if x.strip()]
        caption = match.group(3).strip()
        caption = re.sub(r"(?s)\n?<<<UNCERTAIN_SEGMENTS_JSON>>>.*?<<<END_UNCERTAIN_SEGMENTS_JSON>>>\s*$", "", caption).strip()
        if fid in records:
            raise ValueError(f"FIGURE_ID {fid} occurs more than once in {'source' if source else 'translated'} caption blocks.")
        records[fid] = {
            "allowed_subpanels": ",".join(allowed),
            "caption": caption,
        }
    return records


def _cjk_count(text: str) -> int:
    return len(re.findall(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]", text or ""))


def _has_panel_label(text: str, panel: str) -> bool:
    p = re.escape(panel.lower())
    return bool(re.search(
        rf"(?<![A-Za-z0-9])(?:\(\s*{p}\s*\)|（\s*{p}\s*）|{p}(?=\s*[，,、:：;；\s]))",
        text or "",
        flags=re.I,
    ))


def validate_figure_caption_translation(
    captions_source: str,
    captions_zh: str,
    expected_figures: list[dict[str, Any]],
) -> dict[int, str]:
    """Return canonical translated caption bodies or raise on any ID/coverage defect."""
    figures = _non_si_figures(expected_figures)
    expected_ids = [int(f.get("fig_id", f.get("fig_num", 0))) for f in figures]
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
        allowed = [x for x in source_record["allowed_subpanels"].split(",") if x]
        missing_panels = [panel for panel in allowed if not _has_panel_label(caption, panel)]
        if missing_panels:
            errors.append(f"FIGURE_ID {fid} translated caption omits source subpanels {missing_panels}.")
            continue
        translated[fid] = re.sub(r"^(?:图\s*\d+|Fig(?:ure)?\.?\s*\d+)\s*(?:[｜|：:、，,。.]\s*)?", "", caption, flags=re.I).strip()

    if errors:
        raise ValueError("Figure-caption contract failed: " + " | ".join(errors))
    return translated


def _canonical_image_line(fid: int, caption: str, cdn_url: str) -> str:
    safe_caption = caption.replace("]", "&#93;").replace("\n", " ").strip()
    return f"![图 {fid} ｜ {safe_caption}]({cdn_url})"


def assemble_slot1_figure_captions(
    markdown: str,
    bundle: dict[str, Any],
    captions_source: str,
    captions_zh: str,
    figures_cdn_map: dict[int, str],
) -> str:
    """Inject one full approved caption per FIGURE_ID at the Writer's figure position."""
    figures = _non_si_figures(list(bundle.get("figures") or []))
    caption_map = validate_figure_caption_translation(
        captions_source, captions_zh, figures
    )
    expected_ids = [int(f.get("fig_id", f.get("fig_num", 0))) for f in figures]
    lines = (markdown or "").splitlines()
    figure_lines: dict[int, list[int]] = {fid: [] for fid in expected_ids}
    marker_lines: dict[int, list[int]] = {fid: [] for fid in expected_ids}

    for index, line in enumerate(lines):
        marker = _MARKER_RE.match(line)
        if marker:
            fid = int(marker.group(1))
            if fid in marker_lines:
                marker_lines[fid].append(index)
            continue
        image = _IMAGE_RE.match(line)
        if image:
            id_match = _FIGURE_ALT_RE.match(image.group(1))
            if id_match:
                fid = int(id_match.group(1))
                if fid in figure_lines:
                    figure_lines[fid].append(index)

    insertions: dict[int, str] = {}
    removals: set[int] = set()
    replacements: dict[int, str] = {}
    for fid in expected_ids:
        cdn_url = str((figures_cdn_map or {}).get(fid) or "").strip()
        if not re.match(r"^https?://[^\s)]+$", cdn_url):
            raise ValueError(f"FIGURE_ID {fid} has no valid, uploaded WeChat CDN URL.")
        marker_idxs = marker_lines[fid]
        image_idxs = figure_lines[fid]
        candidates = sorted(set(marker_idxs + image_idxs))
        if candidates:
            keep = candidates[0]
            replacements[keep] = _canonical_image_line(fid, caption_map[fid], cdn_url)
            removals.update(candidates[1:])
        else:
            heading_pat = re.compile(
                rf"^\s{{0,3}}#{{1,6}}\s+.*(?:图\s*{fid}\b|Fig(?:ure)?\.?\s*{fid}\b)",
                re.I,
            )
            heading_idx = next((i for i, line in enumerate(lines) if heading_pat.search(line)), None)
            if heading_idx is None:
                mention_pat = re.compile(rf"(?i)(?:图\s*{fid}\b|Fig(?:ure)?\.?\s*{fid}\b)")
                mention_idx = next((i for i, line in enumerate(lines) if mention_pat.search(line) and not _IMAGE_RE.match(line)), None)
                if mention_idx is None:
                    raise ValueError(
                        f"FIGURE_ID {fid} has neither a Writer caption slot/image nor a matching figure reference; "
                        "refusing to append the caption at an unrelated position."
                    )
                heading_idx = mention_idx
                while heading_idx + 1 < len(lines) and lines[heading_idx + 1].strip():
                    heading_idx += 1
            insert_at = heading_idx + 1
            while insert_at < len(lines) and not lines[insert_at].strip():
                insert_at += 1
            insertions[insert_at] = _canonical_image_line(fid, caption_map[fid], cdn_url)

    assembled: list[str] = []
    for index, line in enumerate(lines):
        if index in insertions:
            assembled.append(insertions[index])
            assembled.append("")
        if index in removals:
            continue
        if index in replacements:
            assembled.append(replacements[index])
        elif not _MARKER_RE.match(line):
            assembled.append(line)
    if len(lines) in insertions:
        assembled.append(insertions[len(lines)])

    output = "\n".join(assembled).strip() + "\n"
    actual_ids: list[int] = []
    actual_urls: dict[int, list[str]] = {fid: [] for fid in expected_ids}
    for line in output.splitlines():
        image = _IMAGE_RE.match(line)
        if not image:
            if _MARKER_RE.match(line):
                raise ValueError("Unresolved FIGURE_CAPTION_SLOT marker remains after assembly.")
            continue
        id_match = _FIGURE_ALT_RE.match(image.group(1))
        if not id_match:
            continue
        fid = int(id_match.group(1))
        if fid not in actual_urls:
            raise ValueError(f"Unexpected figure image row: {line[:100]}")
        actual_ids.append(fid)
        actual_urls[fid].append(image.group(2))
    if actual_ids != expected_ids:
        raise ValueError(f"Assembled figure order/coverage {actual_ids} does not equal PDF order {expected_ids}.")
    for fid in expected_ids:
        if actual_urls[fid] != [str(figures_cdn_map[fid]).strip()]:
            raise ValueError(f"FIGURE_ID {fid} does not have exactly one image bound to its expected CDN URL.")

    from scripts.literature_typesetter import verify_grounding_assertions
    verify_grounding_assertions({"figures": figures}, output)
    return output
