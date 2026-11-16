import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.literature_pdf_extractor import LiteraturePdfExtractor

BUNDLE_PATH = Path("E:/Agent/WeChat/data/literature_cache/10_1038_s41467-026-78208-2/pdf_extracted/full_paper_bundle.json")


def test_figure5_no_hallucinated_h_or_i():
    bundle = json.loads(BUNDLE_PATH.read_text(encoding="utf-8"))
    f5 = [f for f in bundle["figures"] if f["fig_id"] == 5][0]
    subs, clauses = LiteraturePdfExtractor._parse_subpanels_from_caption(f5["full_caption"])
    assert subs == ["a", "b", "c", "d", "e", "f", "g"]
    assert "h" not in subs
    assert "i" not in subs
    assert "i" not in clauses


def test_genuine_a_to_i_still_extracted():
    cap = (
        "Fig. 9 | Test. a First. b Second. c Third. d Fourth. "
        "e Fifth. f Sixth. g Seventh. h Eighth. i Ninth."
    )
    subs, _ = LiteraturePdfExtractor._parse_subpanels_from_caption(cap)
    assert subs == ["a", "b", "c", "d", "e", "f", "g", "h", "i"]


def test_no_single_letter_gap_autofill_from_prose():
    cap = "Fig. 2 | Test. a First panel with c in prose. b Second panel. d Fourth panel."
    subs, _ = LiteraturePdfExtractor._parse_subpanels_from_caption(cap)
    assert subs == ["a", "b"]
