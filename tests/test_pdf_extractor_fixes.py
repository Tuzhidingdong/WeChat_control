"""Synthetic unit tests for LiteraturePdfExtractor body/caption isolation, multi-block stitching, and text normalization."""
from pathlib import Path
import pymupdf

from scripts.literature_pdf_extractor import EXTRACTOR_VERSION, LiteraturePdfExtractor


def _make_synthetic_pdf(path: Path, pages_fn) -> Path:
    doc = pymupdf.open()
    pages_fn(doc)
    doc.save(str(path))
    doc.close()
    return path


def test_body_and_floating_caption_isolation(tmp_path: Path):
    def build(doc):
        page = doc.new_page(width=595, height=842)
        page.draw_rect(pymupdf.Rect(40, 50, 280, 110))
        # Floating caption in left column at y=120
        page.insert_textbox(
            pymupdf.Rect(40, 120, 280, 175),
            "Fig. 1 | Catalyst characterization. a XRD patterns. b TEM image of the synthetic sample.",
            fontsize=9,
        )
        # Body prose below caption in left column
        page.insert_textbox(
            pymupdf.Rect(40, 200, 280, 260),
            "First body paragraph continues cleanly without any caption text.",
            fontsize=10,
        )
        # Body prose in right column
        page.insert_textbox(
            pymupdf.Rect(310, 200, 555, 260),
            "Second body paragraph in the right column follows in reading order.",
            fontsize=10,
        )

    pdf_path = _make_synthetic_pdf(tmp_path / "t1.pdf", build)
    out_dir = tmp_path / "out1"
    res = LiteraturePdfExtractor().extract(pdf_path, out_dir)
    full_md = (out_dir / "full_text_extracted.md").read_text(encoding="utf-8")

    assert "First body paragraph continues cleanly" in full_md
    assert "Second body paragraph in the right column" in full_md
    assert "Catalyst characterization" not in full_md
    assert len(res["figures"]) == 1
    assert "Catalyst characterization" in res["figures"][0]["full_caption"]


def test_multi_block_cross_column_caption_stitching(tmp_path: Path):
    def build(doc):
        page = doc.new_page(width=595, height=842)
        page.draw_rect(pymupdf.Rect(40, 380, 555, 490))
        # Left column block 1 (start)
        page.insert_textbox(
            pymupdf.Rect(40, 500, 280, 535),
            "Fig. 2 | Multi-column synthesis scheme. a Reaction pathway. b Kinetic curve.",
            fontsize=9,
        )
        # Left column block 2 (vertical continuation)
        page.insert_textbox(
            pymupdf.Rect(40, 538, 280, 565),
            "c Proposed adsorption mechanism and DFT energy profile.",
            fontsize=9,
        )
        # Right column block (companion)
        page.insert_textbox(
            pymupdf.Rect(310, 500, 555, 535),
            "d Cycling stability over 100 cycles at 298 K.",
            fontsize=9,
        )
        # Normal body prose far below (must NOT be merged)
        page.insert_textbox(
            pymupdf.Rect(40, 620, 280, 670),
            "Unrelated normal body prose paragraph below the figure.",
            fontsize=10,
        )

    pdf_path = _make_synthetic_pdf(tmp_path / "t2.pdf", build)
    out_dir = tmp_path / "out2"
    res = LiteraturePdfExtractor().extract(pdf_path, out_dir)
    assert len(res["figures"]) == 1
    cap = " ".join(res["figures"][0]["full_caption"].split())
    assert "a Reaction pathway" in cap
    assert "c Proposed adsorption mechanism" in cap
    assert "d Cycling stability" in cap
    assert "Unrelated normal body prose" not in cap


def test_alphanumeric_identifier_normalization():
    norm = LiteraturePdfExtractor._normalize_extracted_text
    assert norm("Grant No. U23A\u00ad20104, 22366013") == "Grant No. U23A20104, 22366013"
    assert norm("Grant No. U23A-\n20104, 22366013") == "Grant No. U23A20104, 22366013"
    # Normal word spaces and separate numbers must remain untouched
    assert norm("Samples 123 and 456 were tested.") == "Samples 123 and 456 were tested."


def test_boundary_no_caption_and_multiple_captions(tmp_path: Path):
    def build(doc):
        # Page 1: no captions, 2-column body
        p1 = doc.new_page(width=595, height=842)
        p1.insert_textbox(pymupdf.Rect(40, 100, 280, 160), "Page one left column prose.", fontsize=10)
        p1.insert_textbox(pymupdf.Rect(310, 100, 555, 160), "Page one right column prose.", fontsize=10)
        # Page 2: two separate captions
        p2 = doc.new_page(width=595, height=842)
        p2.draw_rect(pymupdf.Rect(40, 50, 280, 110))
        p2.insert_textbox(
            pymupdf.Rect(40, 120, 280, 170),
            "Fig. 1 | First figure caption on page two with sufficient length.",
            fontsize=9,
        )
        p2.draw_rect(pymupdf.Rect(40, 240, 280, 310))
        p2.insert_textbox(
            pymupdf.Rect(40, 320, 280, 370),
            "Fig. 2 | Second figure caption on page two with sufficient length.",
            fontsize=9,
        )

    pdf_path = _make_synthetic_pdf(tmp_path / "t4.pdf", build)
    out_dir = tmp_path / "out4"
    res = LiteraturePdfExtractor().extract(pdf_path, out_dir)
    assert EXTRACTOR_VERSION == "2.2.0"
    assert len(res["figures"]) == 2
    full_md = (out_dir / "full_text_extracted.md").read_text(encoding="utf-8")
    assert "Page one left column prose." in full_md
    assert "First figure caption" not in full_md
    assert "Second figure caption" not in full_md
    assert res["extractor_version"] == "2.2.0"


def test_geometry_span_merging_and_word_spacing():
    class _FakePage:
        def get_text(self, mode, clip=None):
            return {
                "blocks": [
                    {
                        "type": 0,
                        "lines": [
                            {
                                "spans": [
                                    {"text": "G99X", "origin": (40.0, 100.0), "bbox": (40.0, 90.0, 65.0, 102.0)},
                                    {"text": "12345", "origin": (65.2, 100.0), "bbox": (65.2, 90.0, 90.0, 102.0)},
                                    {"text": "and", "origin": (95.0, 100.0), "bbox": (95.0, 90.0, 112.0, 102.0)},
                                    {"text": "67890", "origin": (117.0, 100.0), "bbox": (117.0, 90.0, 145.0, 102.0)},
                                ]
                            },
                            {
                                "spans": [
                                    {"text": "Next", "origin": (40.0, 115.0), "bbox": (40.0, 105.0, 62.0, 117.0)},
                                    {"text": "line", "origin": (66.5, 115.0), "bbox": (66.5, 105.0, 85.0, 117.0)},
                                ]
                            },
                        ],
                    }
                ]
            }

    out = LiteraturePdfExtractor._extract_block_text_with_geometry(
        _FakePage(), pymupdf.Rect(0, 0, 200, 200), "fallback"
    )
    assert out == "G99X12345 and 67890\nNext line"


def test_cache_version_isolation_signature():
    import hashlib, json

    def _sig(payload: dict) -> str:
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()

    old_sig = _sig({"contract": "pdf-extraction-v2", "pdf_sha256": "abc", "extractor": "LiteraturePdfExtractor", "dpi": 250})
    new_sig = _sig({
        "contract": "pdf-extraction-v2",
        "pdf_sha256": "abc",
        "extractor": "LiteraturePdfExtractor",
        "extractor_version": EXTRACTOR_VERSION,
        "dpi": 250,
    })
    assert old_sig != new_sig


def test_mixed_block_caption_over_50pct_preserves_body_lines():
    class _FakeMixedPage:
        def get_text(self, mode, clip=None):
            return {
                "blocks": [
                    {
                        "type": 0,
                        "lines": [
                            {
                                "bbox": (40.0, 100.0, 280.0, 130.0),
                                "spans": [{"text": "Fig. 1 | Caption line one.", "origin": (40.0, 120.0), "bbox": (40.0, 100.0, 280.0, 130.0)}],
                            },
                            {
                                "bbox": (40.0, 132.0, 280.0, 162.0),
                                "spans": [{"text": "a Subpanel description.", "origin": (40.0, 152.0), "bbox": (40.0, 132.0, 280.0, 162.0)}],
                            },
                            {
                                "bbox": (40.0, 165.0, 280.0, 180.0),
                                "spans": [{"text": "Preserved body prose line.", "origin": (40.0, 177.0), "bbox": (40.0, 165.0, 280.0, 180.0)}],
                            },
                        ],
                    }
                ]
            }

    cap_rect = pymupdf.Rect(40.0, 100.0, 280.0, 163.0)
    out = LiteraturePdfExtractor._extract_block_text_with_geometry(
        _FakeMixedPage(), pymupdf.Rect(40.0, 100.0, 280.0, 180.0), "fallback", exclude_rects=[cap_rect]
    )
    assert "Preserved body prose line." in out
    assert "Fig. 1" not in out
    assert "Subpanel description" not in out


def test_span_level_mixed_line_and_straddling_span_preserved():
    class _FakeSpanPage:
        def get_text(self, mode, clip=None):
            return {
                "blocks": [
                    {
                        "type": 0,
                        "lines": [
                            {
                                "bbox": (40.0, 100.0, 350.0, 120.0),
                                "spans": [
                                    {"text": "Fig. 3 | Cap.", "origin": (40.0, 115.0), "bbox": (40.0, 100.0, 120.0, 120.0)},
                                    {"text": "BodyStart", "origin": (125.0, 115.0), "bbox": (125.0, 100.0, 200.0, 120.0)},
                                    # Straddling span (50% inside cap_rect, 50% outside) -> must be conservatively preserved
                                    {"text": "StraddleText", "origin": (205.0, 115.0), "bbox": (100.0, 100.0, 140.0, 120.0)},
                                ],
                            }
                        ],
                    }
                ]
            }

    cap_rect = pymupdf.Rect(40.0, 100.0, 120.0, 120.0)
    out = LiteraturePdfExtractor._extract_block_text_with_geometry(
        _FakeSpanPage(), pymupdf.Rect(40.0, 100.0, 350.0, 120.0), "fallback", exclude_rects=[cap_rect]
    )
    assert "Fig. 3 | Cap." not in out
    assert "BodyStart" in out
    assert "StraddleText" in out


def test_single_line_prose_and_short_tail_excluded_above_figure(tmp_path: Path):
    from PIL import Image

    def build(doc):
        page = doc.new_page(width=612, height=792)
        # Indented opening line + full prose lines + single-line prose + 3-word tail above figure
        page.insert_text((108, 235), "This indented opening line starts the experimental discussion of epitaxial growth.", fontsize=10)
        page.insert_text((68, 255), "The resulting thin films exhibit sharp crystallographic interfaces across large wafer areas", fontsize=10)
        page.insert_text((68, 270), "when annealed under controlled oxygen partial pressure at elevated temperatures during synthesis.", fontsize=10)
        page.insert_text((68, 295), "1a and Extended Figure 2c). High-resolution cross-sectional imaging confirms coherent lattice", fontsize=10)
        page.insert_text((68, 315), "matching along the substrate boundary without secondary phase precipitation in the bulk matrix.", fontsize=10)
        page.insert_text((68, 335), "(100) STO crystals.", fontsize=10)

        # Authentic colored figure below prose
        page.draw_rect(pymupdf.Rect(70, 355, 530, 560), color=(0, 0.2, 0.8), fill=(0.15, 0.45, 0.85), width=2.0)
        page.insert_textbox(
            pymupdf.Rect(68, 575, 530, 620),
            "Fig. 2 | Structural characterization of epitaxial oxide heterostructures.",
            fontsize=9,
        )

    pdf_path = _make_synthetic_pdf(tmp_path / "t_prose_tail.pdf", build)
    out_dir = tmp_path / "out_prose_tail"
    res = LiteraturePdfExtractor(dpi=150).extract(pdf_path, out_dir)
    assert len(res["figures"]) == 1
    fig = res["figures"][0]
    # Figure top must stay strictly below the 3-word tail (y1 ~ 338)
    assert fig["figure_bbox"][1] >= 338.0

    img = Image.open(out_dir / "figures" / "fig_2_full_pdf.png").convert("RGB")
    # Verify colored figure pixels are present and no prose text leaked
    pixels = list(img.getdata())
    blue_pixels = sum(1 for r, g, b in pixels if b > 150 and r < 100)
    assert blue_pixels > 1000
    full_md = (out_dir / "full_text_extracted.md").read_text(encoding="utf-8")
    assert "(100) STO crystals." in full_md


def test_external_figure_labels_and_rotated_axis_preserved_while_prose_excluded(tmp_path: Path):
    from PIL import Image

    def build(doc):
        page = doc.new_page(width=612, height=792)
        # Body prose paragraph above figure
        page.insert_text((60, 120), "Optical absorption spectra were recorded at room temperature across the visible spectrum", fontsize=10)
        page.insert_text((60, 135), "to evaluate band-edge shifts induced by cation substitution in the layered host lattice", fontsize=10)
        page.insert_text((60, 150), "under ambient pressure.", fontsize=10)

        # Plot box
        page.draw_rect(pymupdf.Rect(140, 200, 400, 360), color=(0, 0, 0), width=1.5)
        page.draw_line((150, 330), (380, 220), color=(0.8, 0.1, 0.1), width=2.0)
        # External rotated Y-axis label (left of plot box)
        page.insert_text((105, 310), "Intensity (a.u.)", fontsize=10, rotate=90, color=(0, 0, 0.8))
        # External X-axis ticks & title (below plot box)
        page.insert_text((140, 376), "400", fontsize=8, color=(0, 0.5, 0))
        page.insert_text((385, 376), "800", fontsize=8, color=(0, 0.5, 0))
        page.insert_text((230, 392), "Wavelength (nm)", fontsize=10, color=(0, 0.5, 0))
        # External legend (right of plot box)
        page.insert_text((415, 225), "Sample A", fontsize=9, color=(0.7, 0, 0.7))

        page.insert_textbox(
            pymupdf.Rect(60, 415, 520, 460),
            "Fig. 1 | Optical spectroscopy with external axis labels and legend.",
            fontsize=9,
        )

    pdf_path = _make_synthetic_pdf(tmp_path / "t_ext_labels.pdf", build)
    out_dir = tmp_path / "out_ext_labels"
    res = LiteraturePdfExtractor(dpi=150).extract(pdf_path, out_dir)
    assert len(res["figures"]) == 1
    fig = res["figures"][0]
    bbox = fig["figure_bbox"]
    # Must include rotated Y-axis (~105), X-axis title (~392), and legend (~415+)
    assert bbox[0] <= 105.0
    assert bbox[2] >= 445.0
    assert bbox[3] >= 390.0
    # Must exclude prose above (y1 ~ 153)
    assert bbox[1] >= 153.0

    img = Image.open(out_dir / "figures" / "fig_1_full_pdf.png").convert("RGB")
    pixels = list(img.getdata())
    # Blue rotated Y-axis, green X-axis, purple legend all preserved
    assert any(b > 140 and r < 80 and g < 80 for r, g, b in pixels)
    assert any(g > 90 and r < 60 and b < 60 for r, g, b in pixels)
    assert any(r > 120 and b > 120 and g < 60 for r, g, b in pixels)


def test_l_shaped_figure_concave_corner_prose_masked_without_erasing_visuals(tmp_path: Path):
    from PIL import Image

    def build(doc):
        page = doc.new_page(width=612, height=792)
        # Left tall panel + bottom wide panel forming an L-shape
        page.draw_rect(pymupdf.Rect(60, 120, 220, 380), color=(0, 0, 0.7), fill=(0.1, 0.3, 0.8), width=2.0)
        page.draw_rect(pymupdf.Rect(60, 280, 520, 380), color=(0, 0.5, 0), fill=(0.1, 0.7, 0.2), width=2.0)

        # Prose paragraph sitting inside the concave top-right notch of the L-shape (x=250..530, y=130..220)
        page.insert_text((250, 140), "Concave corner body prose paragraph describing reaction kinetics in detail", fontsize=10)
        page.insert_text((250, 156), "across multiple temperature regimes and catalyst loadings without affecting", fontsize=10)
        page.insert_text((250, 172), "the adjacent figure panels.", fontsize=10)

        page.insert_textbox(
            pymupdf.Rect(60, 405, 520, 445),
            "Fig. 4 | L-shaped composite figure with concave corner prose.",
            fontsize=9,
        )

    pdf_path = _make_synthetic_pdf(tmp_path / "t_lshape.pdf", build)
    out_dir = tmp_path / "out_lshape"
    res = LiteraturePdfExtractor(dpi=150).extract(pdf_path, out_dir)
    assert len(res["figures"]) == 1
    fig = res["figures"][0]
    bbox = fig["figure_bbox"]
    assert bbox[0] <= 60.0 and bbox[2] >= 520.0
    assert bbox[1] <= 120.0 and bbox[3] >= 380.0

    img = Image.open(out_dir / "figures" / "fig_4_full_pdf.png").convert("RGB")
    w, h = img.size
    # Top-right concave notch region must be masked pure white (no dark prose text pixels)
    notch_crop = img.crop((int(w * 0.55), int(h * 0.12), int(w * 0.92), int(h * 0.42)))
    notch_nonwhite = sum(1 for r, g, b in notch_crop.getdata() if r < 245 or g < 245 or b < 245)
    assert notch_nonwhite == 0

    # Both L-shape arms (blue left arm & green bottom arm) must retain colored pixels
    all_pixels = list(img.getdata())
    assert sum(1 for r, g, b in all_pixels if b > 150 and r < 80) > 1000
    assert sum(1 for r, g, b in all_pixels if g > 130 and r < 80) > 1000
