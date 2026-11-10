"""literature_pdf_extractor.py
===========================
Directly localized from chem-literature's SourcePreprocessor (source_preprocessor.py).
Zero LLM tokens required.

Core Capabilities:
1. Opens paper.pdf via PyMuPDF (pymupdf).
2. Extracts metadata, Abstract, and structured text sections from text blocks.
3. Automatically identifies Figure / Fig. captions via regular expression.
4. Uses vector drawing and image geometry analysis (_infer_figure_bbox) to precisely
   bound composite figures above captions.
5. High-resolution rasterization (_render) at 250 DPI to produce publication-grade PNG figures.
6. Packages output into a standard paper_bundle.json for downstream typesetting.
"""

from __future__ import annotations
import os
import re
import json
import requests
from pathlib import Path
from typing import Optional, Dict, Any, List, Tuple
import pymupdf

CAPTION_RE = re.compile(r"^\s*((?:Figure|Fig\.?|Scheme)\s+[A-Z]?\d+[A-Za-z]?)\b", re.I)

class LiteraturePdfExtractor:
    def __init__(self, dpi: int = 250):
        self.dpi = dpi

    @staticmethod
    def _clamp(page: pymupdf.Page, bbox: List[float], margin: float = 3.0) -> Optional[List[float]]:
        rect = page.rect
        x0, y0, x1, y1 = map(float, bbox)
        result = [max(rect.x0, x0 - margin), max(rect.y0, y0 - margin),
                  min(rect.x1, x1 + margin), min(rect.y1, y1 + margin)]
        if result[2] > result[0] and result[3] > result[1]:
            return [round(x, 2) for x in result]
        return None

    @staticmethod
    def _render(page: pymupdf.Page, bbox: List[float], target: Path, dpi: int):
        clip = pymupdf.Rect(*bbox)
        if clip.width <= 0 or clip.height <= 0:
            raise ValueError(f"Invalid crop box: {bbox}")
        matrix = pymupdf.Matrix(dpi / 72.0, dpi / 72.0)
        pix = page.get_pixmap(matrix=matrix, clip=clip, alpha=False)
        target.parent.mkdir(parents=True, exist_ok=True)
        pix.save(str(target))

    def _infer_figure_bbox(self, page: pymupdf.Page, caption_bbox: List[float], previous_caption_bottom: float) -> Optional[List[float]]:
        """Infers complete figure bounding box by unifying vector drawings, images, and text labels."""
        if not caption_bbox:
            return None
        caption_top = float(caption_bbox[1])
        header_limit = max(35.0, previous_caption_bottom)
        candidates = []

        try:
            for drawing in page.get_drawings():
                r = pymupdf.Rect(drawing.get("rect", (0, 0, 0, 0)))
                if r.y1 <= caption_top + 1 and r.y0 >= header_limit:
                    candidates.append(r)
                elif r.y0 < header_limit and r.y1 > header_limit and r.y1 <= caption_top + 1:
                    candidates.append(pymupdf.Rect(r.x0, header_limit + 1.0, r.x1, r.y1))
        except Exception:
            pass

        try:
            for image in page.get_images(full=True):
                for r in page.get_image_rects(image[0]):
                    r = pymupdf.Rect(r)
                    if r.y1 <= caption_top + 2 and r.y0 >= header_limit:
                        candidates.append(r)
        except Exception:
            pass

        try:
            for b in page.get_text("blocks"):
                if b[1] >= header_limit and b[3] <= caption_top - 1.0:
                    candidates.append(pymupdf.Rect(b[:4]))
        except Exception:
            pass

        if candidates:
            box = candidates[0]
            for rect in candidates[1:]:
                box |= rect
            crop_box = [
                round(max(page.rect.x0 + 36.0, box.x0 - 4.0), 2),
                round(max(header_limit + 1.0, box.y0 - 4.0), 2),
                round(min(page.rect.x1 - 33.0, box.x1 + 4.0), 2),
                round(min(caption_top - 2.0, box.y1 + 4.0), 2)
            ]
            if crop_box[2] > crop_box[0] + 30 and crop_box[3] > crop_box[1] + 30:
                return crop_box

        return self._clamp(page, [page.rect.width * 0.05, max(header_limit, caption_top - page.rect.height * 0.55),
                                  page.rect.width * 0.95, caption_top - 3], margin=0.0)

    def extract(self, pdf_path: str | Path, output_dir: str | Path, meta: Optional[dict] = None) -> Dict[str, Any]:
        """Deconstructs the paper PDF into text, sections, figures, and captions."""
        pdf_file = Path(pdf_path).resolve()
        if not pdf_file.exists():
            raise FileNotFoundError(f"PDF not found: {pdf_file}")

        out_dir = Path(output_dir).resolve()
        figs_dir = out_dir / "figures"
        figs_dir.mkdir(parents=True, exist_ok=True)

        doc = pymupdf.open(str(pdf_file))
        print(f"[*] Opened PDF: {pdf_file.name} ({len(doc)} pages)")

        figures_raw = []
        pages_text = []
        abstract_candidates = []

        # 1. First pass: read text blocks and detect captions
        for idx in range(len(doc)):
            page_num = idx + 1
            page = doc[idx]
            blocks = page.get_text("blocks")
            page_pieces = []

            for block in blocks:
                text = block[4].strip() if len(block) > 4 and isinstance(block[4], str) else ""
                if not text:
                    continue
                bbox = [round(float(x), 2) for x in block[:4]]
                page_pieces.append(text)

                # Caption matching
                cap_match = CAPTION_RE.match(text)
                if cap_match:
                    label = cap_match.group(1)
                    figures_raw.append({
                        "page_number": page_num,
                        "label": label,
                        "caption_bbox": bbox,
                        "caption_text": text
                    })

                # Potential abstract heuristic on page 1
                if page_num == 1 and len(text) > 200 and not text.lower().startswith(("nature", "http", "received", "published")):
                    abstract_candidates.append(text)

            pages_text.append({"page": page_num, "text": "\n\n".join(page_pieces)})

        # 2. Extract Figures via vector + image geometry crop
        extracted_figures = []
        for i, fig in enumerate(figures_raw):
            page_num = fig["page_number"]
            page = doc[page_num - 1]
            caption_bbox = fig["caption_bbox"]
            fig_bbox = self._infer_figure_bbox(page, caption_bbox, previous_caption_bottom=24.0)

            if fig_bbox:
                fig_idx = i + 1
                fig_filename = f"fig_{fig_idx}_pdf.png"
                fig_path = figs_dir / fig_filename
                self._render(page, fig_bbox, fig_path, self.dpi)

                rel_path = fig_path.relative_to(Path.cwd()).as_posix() if fig_path.is_relative_to(Path.cwd()) else str(fig_path)
                extracted_figures.append({
                    "fig_id": fig_idx,
                    "label": fig["label"],
                    "page_number": page_num,
                    "local_path": rel_path,
                    "en_caption": fig["caption_text"][:300].strip(),
                    "full_caption": fig["caption_text"].strip(),
                    "bbox": fig_bbox,
                    "render_dpi": self.dpi
                })
                print(f"[+] Extracted {fig['label']} on Page {page_num} -> {fig_filename} (BBox: {fig_bbox})")

        # Select abstract
        abstract = abstract_candidates[0] if abstract_candidates else ""
        if len(abstract_candidates) > 1 and len(abstract_candidates[0]) < 300:
            abstract = abstract_candidates[1]

        # 3. Assemble paper bundle
        bundle = {
            "meta": meta or {
                "title": pdf_file.stem,
                "pdf_path": str(pdf_file),
                "total_pages": len(doc)
            },
            "abstract": abstract,
            "figures": extracted_figures,
            "pages_summary": {
                "total_pages": len(doc),
                "total_figures_extracted": len(extracted_figures)
            }
        }

        bundle_path = out_dir / "paper_bundle.json"
        bundle_path.write_text(json.dumps(bundle, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"[+] Successfully wrote structured bundle: {bundle_path}")
        doc.close()
        return bundle
