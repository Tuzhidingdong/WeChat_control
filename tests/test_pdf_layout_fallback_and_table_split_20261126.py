"""Regression tests for page-level PDF native fallback and table-aware semantic splitting."""
from __future__ import annotations

import hashlib
from pathlib import Path

import pymupdf
import pytest

from scripts.literature_pdf_extractor import LiteraturePdfExtractor
from scripts.worker_orchestrator import _split_chunk_semantically

PAPER_PDF = Path(r"E:\Agent\WeChat\data\literature_cache\10_1002_adfm_79178\paper.pdf")
EXISTING_FULL_MD = Path(
    r"E:\Agent\WeChat\data\literature_cache\10_1002_adfm_79178\pdf_extracted_v2.2.0\full_text_extracted.md"
)


def _extract_single_page_texts(page: pymupdf.Page, ext: LiteraturePdfExtractor) -> tuple[str, str, bool]:
    """Run both original block path and fallback-guarded path on a single PDF page."""
    ordered = ext._extract_page_reading_order(page)
    orig_items = []
    for b in ordered:
        b_rect = pymupdf.Rect(b[:4])
        raw = ext._extract_block_text_with_geometry(page, b_rect + (-2, -2, 2, 2), b[4].strip())
        if raw.strip():
            norm = ext._normalize_extracted_text(raw)
            if norm:
                orig_items.append(norm)
    orig_joined = "\n".join(orig_items)
    native_joined = ext._normalize_extracted_text(page.get_text("text"))
    triggered = ext._should_use_native_page_fallback(ordered, orig_joined, native_joined)
    if triggered:
        paras = ext._extract_page_native_fallback(page)
        final_joined = "\n\n".join(paras)
    else:
        final_joined = "\n\n".join(orig_items)
    return orig_joined, final_joined, triggered


@pytest.mark.skipif(not PAPER_PDF.is_file(), reason="Local regression paper.pdf not found")
def test_page_44_table9_native_fallback_clean_and_complete(tmp_path: Path):
    """Page 44 (5-column Table 9) must trigger native fallback, remove fragments/duplication, preserve all rows & numbers, and split cleanly."""
    doc = pymupdf.open(str(PAPER_PDF))
    ext = LiteraturePdfExtractor()
    orig_text, fixed_text, triggered = _extract_single_page_texts(doc[43], ext)

    assert triggered is True
    # Corrupted fragments from padded overlapping clip must disappear
    for bad in ("c ed ope at", "O2 to C2 + c t od", "a d pa e", "ffi i"):
        assert bad in orig_text or "c ed ope at" in orig_text
        assert bad not in fixed_text

    # Running footer / vertical Wiley sidebar must stay excluded
    assert "44 of 61" not in fixed_text
    assert "Downloaded from" not in fixed_text

    # All 5 rows must appear strictly once and in authentic top-to-bottom order
    row_markers = [
        "Integrated AOR-MEA [ 20 ]",
        "BPM C2 + benchmark [ 202 ]",
        "Stable BPM benchmark [ 264 ]",
        "High-current AOR evidence [ 224 ]",
        "Acidic paired evidence [ 268 ]",
    ]
    positions = [fixed_text.index(m) for m in row_markers]
    assert positions == sorted(positions)
    for m in row_markers:
        assert fixed_text.count(m) == 1

    # Key numbers, units, percentages, and chemical symbols must remain intact without duplication
    for token in ("100 mA cm− 2", "1.90 V", "32%", "80 h", "48%", "23%", "78%", "35%", "10 h"):
        assert fixed_text.count(token) == 1, f"Token {token!r} count={fixed_text.count(token)}"

    # Table-aware splitting must never exceed max_chars and never cut inside a Table 9 row
    subchunks = _split_chunk_semantically(fixed_text, max_chars=1800)
    assert len(subchunks) >= 3
    for sc in subchunks:
        assert len(sc) <= 1800
    for m in row_markers:
        assert sum(1 for sc in subchunks if m in sc) == 1


@pytest.mark.skipif(not PAPER_PDF.is_file(), reason="Local regression paper.pdf not found")
def test_normal_two_column_and_formula_pages_unchanged(tmp_path: Path):
    """Normal two-column body pages (Page 5), Page 33 (body page), and formula/unit page (Page 27) must NOT trigger fallback."""
    doc = pymupdf.open(str(PAPER_PDF))
    ext = LiteraturePdfExtractor()

    for page_num in (5, 27, 33):
        page = doc[page_num - 1]
        ordered = ext._extract_page_reading_order(page)
        orig_items = []
        for b in ordered:
            b_rect = pymupdf.Rect(b[:4])
            raw = ext._extract_block_text_with_geometry(page, b_rect + (-2, -2, 2, 2), b[4].strip())
            if raw.strip():
                norm = ext._normalize_extracted_text(raw)
                if norm:
                    orig_items.append(norm)
        orig_joined = "\n".join(orig_items)
        native_joined = ext._normalize_extracted_text(page.get_text("text"))
        assert ext._should_use_native_page_fallback(ordered, orig_joined, native_joined) is False, f"Page {page_num} unexpectedly triggered fallback"

    # Page 27 chemical formulas/units/numbers must remain intact
    _, page27_fixed, trig27 = _extract_single_page_texts(doc[26], ext)
    assert trig27 is False
    assert "Cu3 Au" in page27_fixed
    assert "29%" in page27_fixed

    # Verify full-document extraction writes clean output to tmp_path without touching production cache
    if EXISTING_FULL_MD.is_file():
        old_md = EXISTING_FULL_MD.read_text(encoding="utf-8")
        assert "## --- Page 5 ---" in old_md
        # Compare extracted Page 5 section on-disk vs fresh extractor run in temp dir
        out_dir = tmp_path / "pdf_out"
        ext.extract(PAPER_PDF, out_dir)
        new_md = (out_dir / "full_text_extracted.md").read_text(encoding="utf-8")

        def _page_slice(md: str, p: int) -> str:
            start = md.index(f"## --- Page {p} ---")
            nxt = f"## --- Page {p + 1} ---"
            end = md.index(nxt) if nxt in md else len(md)
            return md[start:end].strip()

        for unchanged_page in (5, 27, 33):
            assert hashlib.sha256(_page_slice(new_md, unchanged_page).encode("utf-8")).hexdigest() == hashlib.sha256(
                _page_slice(old_md, unchanged_page).encode("utf-8")
            ).hexdigest(), f"Page {unchanged_page} output drifted!"

        p44_new = _page_slice(new_md, 44)
        p44_old = _page_slice(old_md, 44)
        assert p44_new != p44_old
        assert "100 mA cm− 2" in p44_new
        assert p44_new.count("78%") == 1


def test_table_aware_splitter_respects_rows_and_cells():
    """Synthetic multi-row table splits between rows, and single oversized row splits only at cell boundaries."""
    rows = [f"Row {i} label | Value {i * 10}% | Condition {i} mA cm-2 | Notes on membrane {i}" for i in range(1, 20)]
    table_block = "\n".join(rows)
    chunks = _split_chunk_semantically(table_block, max_chars=260)
    assert len(chunks) > 1
    for c in chunks:
        assert len(c) <= 260
    # Every original complete row must appear unbroken in exactly one chunk
    for r in rows:
        assert sum(1 for c in chunks if r in c) == 1

    # Single oversized row (> max_chars): splits cleanly at cell ' | ' boundaries
    big_row = "Header Cell [1] | " + ("Cell A data 123 mA cm-2; stable 50 h | " * 4) + "Final Cell 99%"
    row_chunks = _split_chunk_semantically(big_row, max_chars=120)
    assert len(row_chunks) >= 2
    for rc in row_chunks:
        assert len(rc) <= 120
        assert not rc.startswith("|") and not rc.endswith("|")
