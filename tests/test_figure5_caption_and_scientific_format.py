from __future__ import annotations

import re

from scripts.literature_pdf_extractor import CAPTION_START_RE, PAGE_NUMBER_RE, SECTION_HEADER_RE
from scripts.render_wechat import _clean_inline_typography, format_scientific_symbols


def test_caption_start_re_rejects_lowercase_prose():
    prose = "Figure 5 compares the temperature-dependent electro-optic coefficients [10, 11] and [13] and [24]."
    assert CAPTION_START_RE.match(prose) is None


def test_caption_start_re_accepts_valid_captions():
    for cap in (
        "Figure 5 | Temperature-dependent electro-optic coefficients.",
        "Figure 5. Temperature-dependent electro-optic coefficients.",
        "Fig. 5 | Temperature-dependent electro-optic coefficients.",
        "FIGURE 5\nTemperature-dependent electro-optic coefficients.",
    ):
        m = CAPTION_START_RE.match(cap)
        assert m is not None and m.group(2) == "5"


def test_caption_start_re_rejects_subpanel_inline_ref():
    assert CAPTION_START_RE.match("Figure 5a shows the low-temperature curve.") is None


def test_section_header_and_page_number_patterns():
    assert SECTION_HEADER_RE.match("2.3 | Electro-Optic Performance in the Quantum Saturation Regime") is not None
    assert PAGE_NUMBER_RE.match("5 |") is not None


def test_format_scientific_symbols_and_idempotency():
    raw = "Ba0.77 Ca0.23 TiO3 and BaTiO3 and r51 and SrTi (O16 0 . 67 O18 0 . 33 ) 3 and [Fe3+] and [O2] and https://doi.org/10.1002/adma.75543"
    once = format_scientific_symbols(raw)
    twice = format_scientific_symbols(once)
    assert once == twice
    assert "Ba<sub>0.77</sub>Ca<sub>0.23</sub>TiO<sub>3</sub>" in once
    assert "BaTiO<sub>3</sub>" in once
    assert "r<sub>51</sub>" in once
    assert "SrTi(<sup>16</sup>O<sub>0.67</sub><sup>18</sup>O<sub>0.33</sub>)<sub>3</sub>" in once
    assert "[Fe<sup>3+</sup>]" in once
    assert "[O<sub>2</sub>]" in once
    assert "https://doi.org/10.1002/adma.75543" in once


def test_clean_inline_typography_numeric_citations():
    s = "bulk BaTiO3 [ 10, 11 ], BaTiO3 on Si [ 13 ], and [Fe3+]."
    cleaned = _clean_inline_typography(s)
    assert "[10, 11]" in cleaned
    assert "[13]" in cleaned
    assert "[Fe3+]" in cleaned
    assert _clean_inline_typography(cleaned) == cleaned
