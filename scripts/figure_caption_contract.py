"""Pure figure-identity adaptation and deterministic WeChat Slot 1 assembly.

Translation and its quality decision belong to the shared PR14 translation pipeline.
This module never dispatches a Translator or judges translation length/semantics. It
only binds a Translation-Reviewer-approved, hash-matched caption asset to figure IDs
and uploaded CDN URLs, then performs deterministic placement.
"""
from __future__ import annotations

import hashlib
import re
from typing import Any


_MARKER_RE = re.compile(r"^\s*<!--\s*FIGURE_CAPTION_SLOT:\s*(\d+)\s*-->\s*$")
_IMAGE_RE = re.compile(r"^\s*!\[(.*?)\]\((https?://[^)\s]+)\)\s*$")
_FIGURE_ALT_RE = re.compile(r"(?i)^\s*(?:图\s*|Fig(?:ure)?\.?\s*)(\d+)\b")
_FIGURE_ID_RE = re.compile(r"^[ \t]*FIGURE_ID:[ \t]*(\d+)[ \t]*$")
_ALLOWED_RE = re.compile(r"^[ \t]*ALLOWED_SUBPANELS:[ \t]*(.*?)[ \t]*$")
_ORIGINAL_RE = re.compile(r"^[ \t]*ORIGINAL_CAPTION:[ \t]*$")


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
    """Parse one FIGURE_ID record at a time; blank panel inventories never cross records."""
    records: dict[int, dict[str, str]] = {}
    current: dict[str, Any] | None = None
    phase = "outside"

    def finish() -> None:
        nonlocal current
        if current is None:
            return
        fid = int(current["figure_id"])
        if current.get("allowed_subpanels") is None or not current.get("has_original_header"):
            kind = "source" if source else "translated"
            raise ValueError(f"FIGURE_ID {fid} has an incomplete {kind} caption record.")
        caption = "\n".join(current["caption_lines"]).strip()
        caption = re.sub(
            r"(?s)\n?<<<UNCERTAIN_SEGMENTS_JSON>>>.*?<<<END_UNCERTAIN_SEGMENTS_JSON>>>\s*$",
            "",
            caption,
        ).strip()
        if fid in records:
            kind = "source" if source else "translated"
            raise ValueError(f"FIGURE_ID {fid} occurs more than once in {kind} caption records.")
        allowed = [
            part.strip().lower()
            for part in re.split(r"[,，、\s]+", str(current["allowed_subpanels"]).strip())
            if part.strip()
        ]
        records[fid] = {
            "allowed_subpanels": ",".join(allowed),
            "caption": caption,
        }
        current = None

    normalized = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    for line in normalized.split("\n"):
        id_match = _FIGURE_ID_RE.fullmatch(line)
        if id_match:
            finish()
            current = {
                "figure_id": int(id_match.group(1)),
                "allowed_subpanels": None,
                "has_original_header": False,
                "caption_lines": [],
            }
            phase = "allowed"
            continue

        if current is None:
            if line.strip():
                raise ValueError("Caption text appears outside a FIGURE_ID record.")
            continue

        if phase == "allowed":
            if not line.strip():
                continue
            allowed_match = _ALLOWED_RE.fullmatch(line)
            if not allowed_match:
                raise ValueError(
                    f"FIGURE_ID {current['figure_id']} is missing its ALLOWED_SUBPANELS line."
                )
            current["allowed_subpanels"] = allowed_match.group(1)
            phase = "original"
            continue

        if phase == "original":
            if not line.strip():
                continue
            if not _ORIGINAL_RE.fullmatch(line):
                raise ValueError(
                    f"FIGURE_ID {current['figure_id']} is missing its ORIGINAL_CAPTION line."
                )
            current["has_original_header"] = True
            phase = "caption"
            continue

        current["caption_lines"].append(line)

    finish()
    return records


def _strip_figure_prefix(caption: str, figure_id: int) -> str:
    return re.sub(
        rf"^\s*(?:图\s*{figure_id}|Fig(?:ure)?\.?\s*{figure_id})\s*(?:[｜|：:、，,。.]\s*)?",
        "",
        caption or "",
        flags=re.I,
    ).strip()


def build_approved_figure_caption_map(
    captions_source: str,
    captions_zh: str,
    expected_figures: list[dict[str, Any]],
    *,
    translation_manifest: dict[str, Any],
    captions_source_bytes: bytes,
    captions_zh_bytes: bytes,
    translation_review_text: str,
    translation_review_bytes: bytes,
    translation_review_job: dict[str, Any],
) -> dict[int, str]:
    """Adapt reviewed caption records to figure IDs without retranslation or quality scoring."""
    expected_ids = [
        int(fig.get("fig_id", fig.get("fig_num", 0)))
        for fig in _non_si_figures(expected_figures)
    ]
    if any(fid <= 0 for fid in expected_ids) or len(expected_ids) != len(set(expected_ids)):
        raise ValueError("The PDF bundle contains invalid or duplicate main-text figure IDs.")

    manifest = translation_manifest if isinstance(translation_manifest, dict) else {}
    if not (
        manifest.get("complete") is True
        and manifest.get("status") == "complete"
        and manifest.get("review_status") == "PASS"
    ):
        raise ValueError("Figure captions are not approved by the Translation Reviewer.")

    source_sha = hashlib.sha256(captions_source_bytes).hexdigest()
    translated_sha = hashlib.sha256(captions_zh_bytes).hexdigest()
    if source_sha != manifest.get("caption_source_sha256"):
        raise ValueError("The figure-caption source changed after translation/review.")
    if translated_sha != manifest.get("figure_captions_sha256"):
        raise ValueError("The translated figure-caption asset changed after Translation Reviewer PASS.")

    job = translation_review_job if isinstance(translation_review_job, dict) else {}
    if job.get("state") != "completed":
        raise ValueError("The Translation Reviewer job is not in a completed state.")
    review_sha = hashlib.sha256(translation_review_bytes).hexdigest()
    if review_sha != job.get("output_sha256"):
        raise ValueError("The Translation Reviewer report hash does not match its completed job.")
    verdicts = re.findall(
        r"(?im)^\s*TRANSLATION_STATUS:\s*(PASS|FAIL)\s*$",
        translation_review_text or "",
    )
    if verdicts != ["PASS"]:
        raise ValueError("The exact Translation Reviewer report is not a single PASS.")

    reviewed_shards = job.get("shard_sha256")
    if expected_ids and (
        not isinstance(reviewed_shards, dict)
        or not any(name.startswith("src_captions_") for name in reviewed_shards)
        or not any(name.startswith("zh_captions_") for name in reviewed_shards)
    ):
        raise ValueError("The completed Translation Reviewer job is not bound to both source and translated caption shards.")

    source_records = _parse_blocks(captions_source, source=True)
    translated_records = _parse_blocks(captions_zh, source=False)
    if list(source_records) != expected_ids:
        raise ValueError(
            f"Source FIGURE_ID inventory/order {list(source_records)} does not match PDF figures {expected_ids}."
        )
    if list(translated_records) != expected_ids:
        raise ValueError(
            f"Translated FIGURE_ID inventory/order {list(translated_records)} does not match PDF figures {expected_ids}."
        )

    caption_map: dict[int, str] = {}
    for fid in expected_ids:
        source_record = source_records[fid]
        translated_record = translated_records[fid]
        if not source_record["caption"].strip():
            raise ValueError(f"FIGURE_ID {fid} has no source caption to associate.")
        if source_record["allowed_subpanels"] != translated_record["allowed_subpanels"]:
            raise ValueError(f"FIGURE_ID {fid} has ambiguous subpanel metadata association.")
        caption = _strip_figure_prefix(translated_record["caption"], fid)
        if not caption:
            raise ValueError(f"FIGURE_ID {fid} has no Translation-Reviewer-approved translated caption.")
        caption_map[fid] = caption

    if list(caption_map) != expected_ids:
        raise ValueError("The approved figure-ID to translated-caption mapping is incomplete or out of order.")
    return caption_map


def _canonical_image_line(fid: int, caption: str, cdn_url: str) -> str:
    safe_caption = caption.replace("]", "&#93;").replace("\n", " ").strip()
    return f"![图 {fid} ｜ {safe_caption}]({cdn_url})"


def assemble_slot1_figure_captions(
    markdown: str,
    bundle: dict[str, Any],
    approved_captions: dict[int, str],
    figures_cdn_map: dict[int, str],
) -> str:
    """Place only already-approved captions; this function never translates or edits caption text."""
    figures = _non_si_figures(list(bundle.get("figures") or []))
    expected_ids = [int(f.get("fig_id", f.get("fig_num", 0))) for f in figures]
    if any(fid <= 0 for fid in expected_ids) or len(expected_ids) != len(set(expected_ids)):
        raise ValueError("The PDF bundle contains invalid or duplicate main-text figure IDs.")
    caption_map: dict[int, str] = {}
    for raw_fid, raw_caption in (approved_captions or {}).items():
        fid = int(raw_fid)
        if fid in caption_map:
            raise ValueError(f"Approved figure caption mapping contains duplicate FIGURE_ID {fid}.")
        caption_map[fid] = str(raw_caption).strip()
    if list(caption_map) != expected_ids or any(not caption for caption in caption_map.values()):
        raise ValueError("Approved figure-ID to caption mapping is incomplete, duplicated, or out of order.")

    cdn_map: dict[int, str] = {}
    for raw_fid, raw_url in (figures_cdn_map or {}).items():
        fid = int(raw_fid)
        if fid in cdn_map:
            raise ValueError(f"Uploaded CDN mapping contains duplicate FIGURE_ID {fid}.")
        cdn_map[fid] = str(raw_url).strip()
    if set(cdn_map) != set(expected_ids):
        raise ValueError("Uploaded WeChat CDN mapping does not exactly cover the expected figure IDs.")
    if any(not re.match(r"^https?://[^\s)]+$", url) for url in cdn_map.values()):
        raise ValueError("Every figure must have a valid, uploaded WeChat CDN URL.")
    if len(set(cdn_map.values())) != len(cdn_map):
        raise ValueError("Two or more figure IDs are bound to the same CDN URL.")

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
        marker_idxs = marker_lines[fid]
        image_idxs = figure_lines[fid]
        candidates = sorted(set(marker_idxs + image_idxs))
        if candidates:
            keep = candidates[0]
            replacements[keep] = _canonical_image_line(fid, caption_map[fid], cdn_map[fid])
            removals.update(candidates[1:])
        else:
            heading_pat = re.compile(
                rf"^\s{{0,3}}#{{1,6}}\s+.*(?:图\s*{fid}\b|Fig(?:ure)?\.?\s*{fid}\b)",
                re.I,
            )
            heading_idx = next((i for i, line in enumerate(lines) if heading_pat.search(line)), None)
            if heading_idx is None:
                mention_pat = re.compile(rf"(?i)(?:图\s*{fid}\b|Fig(?:ure)?\.?\s*{fid}\b)")
                mention_idx = next(
                    (i for i, line in enumerate(lines) if mention_pat.search(line) and not _IMAGE_RE.match(line)),
                    None,
                )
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
            if insert_at in insertions:
                raise ValueError("Multiple figure captions resolve to the same Writer insertion point.")
            insertions[insert_at] = _canonical_image_line(fid, caption_map[fid], cdn_map[fid])

    assembled: list[str] = []
    for index, line in enumerate(lines):
        if index in insertions:
            assembled.extend((insertions[index], ""))
        if index in removals:
            continue
        if index in replacements:
            assembled.append(replacements[index])
        elif not _MARKER_RE.match(line):
            assembled.append(line)
    if len(lines) in insertions:
        assembled.extend((insertions[len(lines)], ""))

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
        if actual_urls[fid] != [cdn_map[fid]]:
            raise ValueError(f"FIGURE_ID {fid} does not have exactly one image bound to its expected CDN URL.")

    from scripts.literature_typesetter import verify_grounding_assertions
    verify_grounding_assertions({"figures": figures}, output)
    return output
