"""Diagnostic translation validation for scientific Chinese academic chunks."""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

TRANSLATION_NUMBER_RE = re.compile(
    r"(?<![0-9_.])[-+]?\d+(?:,\d{3})*(?:\.\d+)?(?:[eE][+-]?\d+)?%?"
)

SCAFFOLDING_LINE_RE = re.compile(
    r"(?im)^(?:"
    r">\s*\*\*(?:Total Pages|总页数)\*\*[:：].*"
    r"|(?:##\s*)?---\s*(?:Page|第)\s*\d+\s*(?:页\s*)?---"
    r"|\[\s*---\s*(?:Page|第)\s*\d+\s*(?:页\s*)?---\s*\]"
    r"|1234567890\(\):,;"
    r")\s*$"
)
DOI_URL_RE = re.compile(r"https?://(?:dx\.)?doi\.org/\S+", re.IGNORECASE)
DOI_TOKEN_RE = re.compile(r"\b10\.\d{4,9}/[^\s<>\"'\]\)）]+", re.IGNORECASE)

MONTH_NAME_TO_NUM = {
    "january": "1",
    "february": "2",
    "march": "3",
    "april": "4",
    "may": "5",
    "june": "6",
    "july": "7",
    "august": "8",
    "september": "9",
    "october": "10",
    "november": "11",
    "december": "12",
}

DIM_WORD_MAP = {
    "1": "一维",
    "2": "二维",
    "3": "三维",
    "4": "四维",
    "5": "五维",
}

# Physical units that commonly carry negative exponents (e.g., cm-1, m-2, s-1).
_UNIT_STEMS = (
    r"cm|mm|nm|μm|um|km|pm|m|s|h|hr|hrs|min|day|yr|mol|kg|mg|μg|ug|g|"
    r"L|l|mL|μL|uL|K|V|mV|μV|uV|A|mA|μA|uA|W|mW|kW|J|kJ|eV|keV|MeV|"
    r"Å|M|Hz|kHz|MHz|GHz|Pa|kPa|MPa|GPa|bar|atm|ppm|ppb|ohm|Ω"
)

# Word-hyphenated isotope/label modifiers such as labeled-18O, post-2020, F-19, C-13.
# Never matches unit negative exponents (-1, -2, -3, -4) on unit stems.
_ISOTOPE_OR_LONG_HYPHEN_RE = re.compile(
    r"([A-Za-z]{2,})-(?=\d+[A-Z])"
    r"|([A-Za-z]{3,})-(?=(?:[5-9]|\d{2,})\b)"
    r"|(\b[A-Z][a-z]?)-(?=(?:1[0-9]|[2-9]\d|\d{3})\b)"
)


def _replace_word_hyphen(match: re.Match[str]) -> str:
    prefix = match.group(1) or match.group(2) or match.group(3) or ""
    return f"{prefix} "

_RANGE_NEG_UNIT_RE = re.compile(
    rf"(?<![0-9_.])\d+(?:,\d{{3}})*(?:\.\d+)?\s*(?:to|and|–|—|-|~|至|到)\s*"
    rf"\d+(?:,\d{{3}})*(?:\.\d+)?\s*(?:{_UNIT_STEMS})\s*([-−][1-4])(?![0-9])",
    re.IGNORECASE,
)

_RANGE_PCT_RE = re.compile(
    r"(?<![0-9_.])(\d+(?:,\d{3})*(?:\.\d+)?)\s*(?:to|and|–|—|-|~|至|到)\s*"
    r"(\d+(?:,\d{3})*(?:\.\d+)?)%"
)

_UNIT_NEGATIVE_EXPONENT_RE = re.compile(
    rf"\b(?:{_UNIT_STEMS})\s*([-−][1-4])(?![0-9])"
)

_SCIENTIFIC_EXP_RE = re.compile(
    r"(?<![0-9_.])(\d+(?:\.\d+)?)\s*(?:[×x*]\s*10\^?\{?([-+]?\d+)\}?|[eE]([-+]?\d+))"
)

_UNIT_SCALE_FAMILIES: dict[str, tuple[str, ...]] = {
    "voltage": ("μV", "uV", "mV", "kV", "V"),
    "current": ("μA", "uA", "mA", "kA", "A"),
    "length": ("pm", "nm", "μm", "um", "mm", "cm", "km"),
    "pressure": ("Pa", "kPa", "MPa", "GPa"),
    "energy": ("meV", "eV", "keV", "MeV", "GeV", "kJ", "MJ", "J", "kWh", "Wh"),
    "mass": ("μg", "ug", "mg", "kg", "g"),
}

_IDENTIFIER_RE = re.compile(
    r"\b(?:Supplementary\s+(?:Figs?\.?|Tables?|Data|Notes?)|"
    r"Figs?\.?|Figures?|Tables?|Schemes?|Eqs?\.?|Equations?)\s*"
    r"(?:\(?\d+[a-zA-Z]?(?:\s*[–-]\s*\d+[a-zA-Z]?)?\)?)",
    re.IGNORECASE,
)

_ZH_IDENTIFIER_RE = re.compile(
    r"(?:补充图|补充表|补充数据|补充注|图|表|图式|公式|式)\s*"
    r"(?:\(?\d+[a-zA-Z]?(?:\s*[–\-—~至到]\s*\d+[a-zA-Z]?)?\)?)"
)

_EN_FUNCTION_WORDS = {
    "the", "and", "of", "with", "from", "that", "which", "between",
    "respectively", "indicating", "showing", "demonstrating", "for",
    "in", "are", "was", "were", "is", "to", "by", "as", "on", "this",
    "these", "those", "under", "using", "revealed", "suggesting",
}

_REFERENCE_HEADING_RE = re.compile(r"(?im)^(?:#+\s*)?(?:references|acknowledgements?|bibliography|参考文献|致谢)\b")
_REFERENCE_LINE_RE = re.compile(r"^\s*(?:\[\d+\]|\d+\.\s+[A-Z]|https?://|doi:|e-mail:|Corresponding|1[A-Z][a-z]+)")


@dataclass
class TranslationValidationResult:
    is_valid: bool
    reason_code: str
    summary: str
    missing_numbers: dict[str, int] = field(default_factory=dict)
    extra_numbers: dict[str, int] = field(default_factory=dict)
    unit_mismatches: list[str] = field(default_factory=list)
    percentage_mismatches: dict[str, list[str]] = field(default_factory=dict)
    scientific_notation_mismatches: dict[str, list[str]] = field(default_factory=dict)
    doi_mismatches: dict[str, list[str]] = field(default_factory=dict)
    identifier_mismatches: list[str] = field(default_factory=list)
    untranslated_spans: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    mismatch_classification: dict[str, list[str]] = field(default_factory=dict)
    mismatch_locations: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "is_valid": self.is_valid,
            "reason_code": self.reason_code,
            "summary": self.summary,
            "missing_numbers": dict(self.missing_numbers),
            "extra_numbers": dict(self.extra_numbers),
            "unit_mismatches": list(self.unit_mismatches),
            "percentage_mismatches": dict(self.percentage_mismatches),
            "scientific_notation_mismatches": dict(self.scientific_notation_mismatches),
            "doi_mismatches": dict(self.doi_mismatches),
            "identifier_mismatches": list(self.identifier_mismatches),
            "untranslated_spans": list(self.untranslated_spans),
            "notes": list(self.notes),
            "mismatch_classification": dict(self.mismatch_classification),
            "mismatch_locations": list(self.mismatch_locations),
        }

    def format_diagnostic_report(self) -> str:
        lines = [f"[{self.reason_code}] {self.summary}"]
        if self.missing_numbers:
            lines.append(f"  - 原文有但译文缺失的数字/数值: {self.missing_numbers}")
        if self.extra_numbers:
            lines.append(f"  - 译文多出或被篡改的数字/数值: {self.extra_numbers}")
        if self.mismatch_classification:
            lines.append(f"  - 差异类别划分: {self.mismatch_classification}")
        if self.mismatch_locations:
            lines.append("  - 差异定位片段:")
            for loc in self.mismatch_locations[:8]:
                lines.append(
                    f"    * [{loc.get('side')} L{loc.get('line')}][{loc.get('category')}] "
                    f"token={loc.get('token')}: {loc.get('snippet')}"
                )
        if self.percentage_mismatches:
            lines.append(f"  - 百分比不一致: {self.percentage_mismatches}")
        if self.unit_mismatches:
            lines.append(f"  - 单位/量纲不一致: {self.unit_mismatches}")
        if self.scientific_notation_mismatches:
            lines.append(f"  - 科学计数法不一致: {self.scientific_notation_mismatches}")
        if self.doi_mismatches:
            lines.append(f"  - DOI 不一致: {self.doi_mismatches}")
        if self.identifier_mismatches:
            lines.append(f"  - 图表/公式编号可能遗漏: {self.identifier_mismatches}")
        if self.untranslated_spans:
            lines.append(f"  - 未翻译英文段落 ({len(self.untranslated_spans)} 处): {self.untranslated_spans}")
        if self.notes:
            lines.append(f"  - 合法本地化已解释项: {self.notes}")
        return "\n".join(lines)

    def format_repair_instructions(self) -> str:
        items: list[str] = []
        if self.missing_numbers:
            items.append(f"- Missing source numeric tokens (must appear accurately in translation): {self.missing_numbers}")
        if self.extra_numbers:
            items.append(f"- Unexpected/altered/duplicated numeric tokens in translation (must match source values): {self.extra_numbers}")
        if self.mismatch_classification:
            items.append(f"- Mismatch categories: {self.mismatch_classification}")
        if self.mismatch_locations:
            loc_lines = [
                f"  * [{loc.get('side')} line {loc.get('line')}] ({loc.get('category')}, token={loc.get('token')}): {loc.get('snippet')}"
                for loc in self.mismatch_locations[:8]
            ]
            items.append("- Exact mismatch locations (fix ONLY these offending passages; do NOT duplicate captions/sentences):\n" + "\n".join(loc_lines))
        if self.percentage_mismatches:
            items.append(f"- Percentage token mismatches: {self.percentage_mismatches}")
        if self.unit_mismatches:
            items.append(f"- Unit scale mismatches: {self.unit_mismatches}")
        if self.scientific_notation_mismatches:
            items.append(f"- Scientific notation mismatches: {self.scientific_notation_mismatches}")
        if self.doi_mismatches:
            items.append(f"- DOI mismatches: {self.doi_mismatches}")
        if self.identifier_mismatches:
            items.append(f"- Missing Figure/Table/Equation identifiers: {self.identifier_mismatches}")
        if self.untranslated_spans:
            joined = "\n  * ".join(self.untranslated_spans)
            items.append(f"- Untranslated English prose spans that MUST be translated into Chinese:\n  * {joined}")
        if not items:
            items.append(f"- Validation error: {self.summary}")
        return "\n".join(items)


def normalize_for_numeric_check(text: str) -> str:
    cleaned = (text or "").replace("\u2212", "-")
    cleaned = re.sub(r"(10\.\d{4,9}/[^\s<>\"']*?\.)\s*\n\s*([0-9][A-Za-z0-9./_-]*)", r"\1\2", cleaned)
    cleaned = re.sub(r"(?<=\d)\.[ \t]*\n(?!\n)[ \t]*(?=\d(?![A-Za-z]))", ".", cleaned)
    cleaned = re.sub(r"(?<=[A-Za-z][1-9])\s*(?=[23][+-](?!\d))", " ", cleaned)
    cleaned = re.sub(r"(?<=[\d%])-(?=\d)", " ", cleaned)
    cleaned = _ISOTOPE_OR_LONG_HYPHEN_RE.sub(_replace_word_hyphen, cleaned)
    cleaned = SCAFFOLDING_LINE_RE.sub("", cleaned)
    cleaned = re.sub(r"https?://(?:dx\.)?doi\.org/", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"(?<![0-9.])((?:19\d{2}|20[0-2]\d))(\d{1,2})(?=[.,;:\s]|$)", r"\1 \2", cleaned)
    return cleaned


_SOFT_WRAP_DOI_RE = re.compile(
    r"(10\.\d{4,9}/[^\s<>\"']*?)-\s*\n\s*([A-Za-z0-9][^\s<>\"']*)",
    re.IGNORECASE,
)


def _extract_dois_with_wrap_variants(text: str) -> tuple[Counter[str], dict[str, set[str]]]:
    """Extract DOIs while handling PDF line-wrap hyphens and dot-newline wraps."""
    raw = text or ""
    # Rejoin DOIs broken across a line right after a dot (e.g. '10.1073/pnas.\n231691412').
    rejoined = re.sub(r"(10\.\d{4,9}/[^\s<>\"']*?\.)\s*\n\s*([0-9][A-Za-z0-9./_-]*)", r"\1\2", raw)
    # Track soft-wrap hyphen alternatives (with-hyphen vs elided-hyphen).
    wrap_variants: dict[str, set[str]] = {}
    for m in _SOFT_WRAP_DOI_RE.finditer(rejoined):
        with_hyphen = (m.group(1) + "-" + m.group(2)).rstrip(".,;:!?。，；：、！？」』)）]】》\"'").casefold()
        without_hyphen = (m.group(1) + m.group(2)).rstrip(".,;:!?。，；：、！？」』)）]】》\"'").casefold()
        wrap_variants.setdefault(with_hyphen, set()).add(without_hyphen)
    rejoined = _SOFT_WRAP_DOI_RE.sub(r"\1-\2", rejoined)
    counts = Counter(
        m.group(0).rstrip(".,;:!?。，；：、！？」』)）]】》\"'").casefold()
        for m in DOI_TOKEN_RE.finditer(rejoined)
    )
    return counts, wrap_variants


def _extract_dois(text: str) -> Counter[str]:
    counts, _ = _extract_dois_with_wrap_variants(text)
    return counts


def _detect_untranslated_spans(source_text: str, translated_text: str) -> list[str]:
    """Detect substantial English prose blocks left untranslated in non-reference body text."""
    # Only check if source itself has non-trivial English prose.
    norm_source = normalize_for_numeric_check(source_text)
    if len(re.findall(r"\b[A-Za-z]{2,}\b", norm_source)) < 25:
        return []

    lines = (translated_text or "").replace("\r\n", "\n").split("\n")
    in_references = False
    paragraphs: list[str] = []
    buf: list[str] = []
    for line in lines:
        stripped = line.strip()
        if _REFERENCE_HEADING_RE.match(stripped):
            if buf:
                paragraphs.append(" ".join(buf))
                buf = []
            in_references = True
            continue
        if in_references:
            continue
        if not stripped:
            if buf:
                paragraphs.append(" ".join(buf))
                buf = []
        else:
            buf.append(stripped)
    if buf:
        paragraphs.append(" ".join(buf))

    untranslated: list[str] = []
    for para in paragraphs:
        if SCAFFOLDING_LINE_RE.match(para) or _REFERENCE_LINE_RE.match(para):
            continue
        if DOI_URL_RE.search(para) and len(para) < 160:
            continue
        en_words = re.findall(r"\b[A-Za-z]{2,}\b", para)
        if len(en_words) < 25:
            continue
        func_hits = sum(1 for w in en_words if w.lower() in _EN_FUNCTION_WORDS)
        if func_hits < 4:
            continue
        cjk_count = len(re.findall(r"[\u4e00-\u9fff]", para))
        if cjk_count <= 4 or (cjk_count / max(1, len(en_words))) < 0.08:
            snippet = para[:160] + ("..." if len(para) > 160 else "")
            untranslated.append(snippet)
    return untranslated


def _detect_unit_scale_mismatches(norm_source: str, norm_translated: str) -> list[str]:
    """Flag conflicting SI scale prefixes (e.g. mV -> V or nm -> μm) when counts shift."""
    # PyMuPDF PDF font-encoding occasionally emits ETX (\x03) for Greek mu (μ) before SI units.
    norm_source = re.sub(r"\x03([AmgLsM])", r"μ\1", norm_source)
    norm_translated = re.sub(r"\x03([AmgLsM])", r"μ\1", norm_translated)
    mismatches: list[str] = []
    for family, units in _UNIT_SCALE_FAMILIES.items():
        # Match standalone units preceded by digit/space (avoid matching letters inside English words).
        src_counts: dict[str, int] = {}
        tr_counts: dict[str, int] = {}
        for unit in units:
            pattern = re.compile(rf"(?:(?<=\d)|(?<=[\s(/]))({re.escape(unit)})(?![A-Za-z])")
            src_counts[unit] = len(pattern.findall(norm_source))
            tr_counts[unit] = len(pattern.findall(norm_translated))
        # Only flag if total family count matches (so a unit wasn't simply translated to a Chinese word)
        # OR a unit disappeared while another unit in the same family gained count!
        dropped = {u: src_counts[u] - tr_counts[u] for u in units if src_counts[u] > tr_counts[u]}
        gained = {u: tr_counts[u] - src_counts[u] for u in units if tr_counts[u] > src_counts[u]}
        if dropped and gained:
            mismatches.append(f"{family}: dropped={dropped}, gained={gained}")
    return mismatches


def _extract_sci_tokens(text: str) -> Counter[str]:
    cleaned = (text or "").replace("\u2212", "-")
    tokens: list[str] = []
    for match in _SCIENTIFIC_EXP_RE.finditer(cleaned):
        mantissa = match.group(1)
        exp = match.group(2) if match.group(2) is not None else match.group(3)
        tokens.append(f"{mantissa}e{exp}")
    return Counter(tokens)


def _extract_identifier_numbers(text: str, *, include_zh: bool) -> Counter[str]:
    ids: list[str] = []
    for m in _IDENTIFIER_RE.finditer(text or ""):
        ids.extend(re.findall(r"\d+", m.group(0)))
    if include_zh:
        for m in _ZH_IDENTIFIER_RE.finditer(text or ""):
            ids.extend(re.findall(r"\d+", m.group(0)))
    return Counter(ids)


_THOUSANDS_RE = re.compile(r"^\d{1,3}(?:,\d{3})+(?:\.\d+)?%?$")
_BILINGUAL_PAREN_RE = re.compile(r"[\u4e00-\u9fff][^\n（(]{0,80}[（(]([A-Za-z0-9][^）)\n]{4,140})[）)]")
_SCI_UNIT_HINT_RE = re.compile(
    rf"(?:%|±|°C|℃|Å|\b(?:{_UNIT_STEMS})\b|×\s*10|\be[+-]?\d+\b)",
    re.IGNORECASE,
)
_GROUPED_SUBPANEL_ID_RE = re.compile(
    r"\b(?:Supplementary\s+Figs?\.?|Figs?\.?|Figures?|Tables?|Schemes?|Eqs?\.?)\s*(\d+)\s*[a-zA-Z]\s*(?:,|&|and|–|-)\s*[a-zA-Z]",
    re.IGNORECASE,
)


def _classify_number_context(line: str, token: str) -> str:
    """Distinguish scientific measurement values from identifiers/references/prose numbers."""
    idx = line.find(token)
    window = line[max(0, idx - 28): min(len(line), idx + len(token) + 28)] if idx >= 0 else line
    if re.search(r"10\.\d{4,9}/", window):
        return "identifier_or_ref"
    if _IDENTIFIER_RE.search(window) or _ZH_IDENTIFIER_RE.search(window):
        return "identifier_or_ref"
    if re.search(r"(?:^|\s)\[\d+(?:[,\s–-]+\d+)*\]|(?:ref|refs|文献|第\s*\d+\s*[章节条页])", window, re.IGNORECASE):
        return "identifier_or_ref"
    if token.endswith("%") or _SCI_UNIT_HINT_RE.search(window) or re.search(r"[=<>±~≈]", window):
        return "scientific_value"
    return "prose_number"


def _locate_mismatches(
    source_text: str,
    translated_text: str,
    missing_numbers: dict[str, int],
    extra_numbers: dict[str, int],
) -> tuple[dict[str, list[str]], list[dict[str, Any]]]:
    classification: dict[str, list[str]] = {}
    locations: list[dict[str, Any]] = []

    def scan_side(text: str, tokens: dict[str, int], side: str) -> None:
        if not tokens:
            return
        raw_text = text or ""
        lines = raw_text.splitlines(keepends=True)
        line_offset = 0
        for lineno, raw_line in enumerate(lines, 1):
            line = raw_line.rstrip("\r\n")
            if SCAFFOLDING_LINE_RE.match(line.strip()):
                line_offset += len(raw_line)
                continue
            for tok in tokens:
                pat = re.compile(rf"(?<![0-9_.]){re.escape(tok)}(?![0-9.])")
                hits = sum(1 for item in locations if item.get("side") == side and item.get("token") == tok)
                if hits >= 2:
                    continue
                for match in pat.finditer(line):
                    if hits >= 2:
                        break
                    cat = _classify_number_context(line, tok)
                    classification.setdefault(cat, [])
                    if tok not in classification[cat]:
                        classification[cat].append(tok)
                    char_start = line_offset + match.start()
                    char_end = line_offset + match.end()
                    paragraph_index = len(re.findall(r"\r?\n[ \t]*\r?\n", raw_text[:char_start]))
                    locations.append({
                        "side": side,
                        "line": lineno,
                        "token": tok,
                        "category": cat,
                        "snippet": line.strip()[:180],
                        "char_start": char_start,
                        "char_end": char_end,
                        "line_start_offset": line_offset,
                        "line_end_offset": line_offset + len(line),
                        "paragraph_index": paragraph_index,
                    })
                    hits += 1
            line_offset += len(raw_line)

    scan_side(source_text, missing_numbers, "source")
    scan_side(translated_text, extra_numbers, "translation")
    return classification, locations


def validate_translation_chunk(source_text: str, translated_text: str) -> TranslationValidationResult:
    """Validate translation completeness, scientific numeric/unit/DOI preservation, and prose coverage."""
    if not translated_text or not translated_text.strip():
        return TranslationValidationResult(
            is_valid=False,
            reason_code="EMPTY_OUTPUT",
            summary="翻译输出为空。",
        )

    norm_source = normalize_for_numeric_check(source_text)
    if re.search(r"[A-Za-z]{2,}", norm_source) and not re.search(r"[\u4e00-\u9fff]", translated_text):
        return TranslationValidationResult(
            is_valid=False,
            reason_code="NO_CHINESE_OUTPUT",
            summary="原文包含英文内容，但输出中不包含任何中文字符。",
        )

    # 1. Check DOIs verbatim (allowing PDF line-wrap hyphen/dot artifacts to reconcile cleanly)
    src_dois, src_wrap_variants = _extract_dois_with_wrap_variants(source_text)
    tr_dois, _ = _extract_dois_with_wrap_variants(translated_text)
    adj_src_dois = Counter(src_dois)
    adj_tr_dois = Counter(tr_dois)
    notes: list[str] = []
    if adj_src_dois != adj_tr_dois:
        for wrapped_doi, alt_forms in src_wrap_variants.items():
            while adj_src_dois.get(wrapped_doi, 0) > adj_tr_dois.get(wrapped_doi, 0):
                matched_alt = next(
                    (alt for alt in alt_forms if adj_tr_dois.get(alt, 0) > adj_src_dois.get(alt, 0)),
                    None,
                )
                if not matched_alt:
                    break
                adj_src_dois[wrapped_doi] -= 1
                if adj_src_dois[wrapped_doi] <= 0:
                    del adj_src_dois[wrapped_doi]
                adj_tr_dois[matched_alt] -= 1
                if adj_tr_dois[matched_alt] <= 0:
                    del adj_tr_dois[matched_alt]
                notes.append(f"doi_linewrap:{wrapped_doi}->{matched_alt}")
    doi_mismatches: dict[str, list[str]] = {}
    if adj_src_dois != adj_tr_dois:
        missing_dois = list((adj_src_dois - adj_tr_dois).elements())
        extra_dois = list((adj_tr_dois - adj_src_dois).elements())
        if missing_dois or extra_dois:
            doi_mismatches = {"missing": missing_dois, "extra": extra_dois}

    # 2. Check untranslated English prose blocks
    untranslated_spans = _detect_untranslated_spans(source_text, translated_text)

    # 3. Numeric multiset check with explainable scientific/localization rules
    norm_translated = normalize_for_numeric_check(translated_text)
    source_numbers = Counter(TRANSLATION_NUMBER_RE.findall(norm_source))
    translated_numbers = Counter(TRANSLATION_NUMBER_RE.findall(norm_translated))

    adj_src = Counter(source_numbers)
    adj_tr = Counter(translated_numbers)

    if adj_tr != adj_src:
        # 3a-0. Equivalent thousands-separator formatting (e.g. "2,450" <-> "2450")
        for src_tok in list((adj_src - adj_tr).keys()):
            if _THOUSANDS_RE.match(src_tok):
                plain = src_tok.replace(",", "")
                extra_plain = adj_tr.get(plain, 0) - adj_src.get(plain, 0)
                missing_sep = adj_src.get(src_tok, 0) - adj_tr.get(src_tok, 0)
                pair = min(extra_plain, missing_sep)
                if pair > 0:
                    adj_src[src_tok] -= pair
                    if adj_src[src_tok] <= 0:
                        del adj_src[src_tok]
                    adj_tr[plain] -= pair
                    if adj_tr[plain] <= 0:
                        del adj_tr[plain]
                    notes.append(f"thousands_sep:{src_tok}->{plain}(x{pair})")
        for tr_tok in list((adj_tr - adj_src).keys()):
            if _THOUSANDS_RE.match(tr_tok):
                plain = tr_tok.replace(",", "")
                missing_plain = adj_src.get(plain, 0) - adj_tr.get(plain, 0)
                extra_sep = adj_tr.get(tr_tok, 0) - adj_src.get(tr_tok, 0)
                pair = min(missing_plain, extra_sep)
                if pair > 0:
                    adj_src[plain] -= pair
                    if adj_src[plain] <= 0:
                        del adj_src[plain]
                    adj_tr[tr_tok] -= pair
                    if adj_tr[tr_tok] <= 0:
                        del adj_tr[tr_tok]
                    notes.append(f"thousands_sep:{plain}->{tr_tok}(x{pair})")

        # 3a-pre. Explainable percentage range repetition: "10 to 20%" -> "10% 至 20%"
        for m in _RANGE_PCT_RE.finditer(source_text or ""):
            bare_num = m.group(1)
            end_num = m.group(2)
            pct_num = f"{bare_num}%"
            if (
                adj_src.get(bare_num, 0) > 0
                and adj_tr.get(pct_num, 0) > 0
                and re.search(
                    rf"(?<![0-9_.]){re.escape(bare_num)}%\s*(?:to|and|–|—|-|~|至|到)\s*{re.escape(end_num)}%",
                    translated_text or "",
                )
            ):
                adj_src[bare_num] -= 1
                if adj_src[bare_num] <= 0:
                    del adj_src[bare_num]
                adj_tr[pct_num] -= 1
                if adj_tr[pct_num] <= 0:
                    del adj_tr[pct_num]
                notes.append(f"pct_range_repeat:{bare_num}->{pct_num}")

        # 3a. Explainable date & unit-rate localization in translated text
        extra_tr = adj_tr - adj_src
        if extra_tr:
            for month_word, month_num in MONTH_NAME_TO_NUM.items():
                if month_num not in extra_tr:
                    continue
                flags = 0 if month_word == "may" else re.IGNORECASE
                pattern = rf"\bMay\b" if month_word == "may" else rf"\b{month_word}\b"
                source_month_hits = len(re.findall(pattern, norm_source, flags))
                zh_month_hits = len(re.findall(rf"(?<!\d){month_num}\s*月", norm_translated))
                explainable = min(extra_tr[month_num], source_month_hits, zh_month_hits)
                if explainable > 0:
                    adj_tr[month_num] -= explainable
                    if adj_tr[month_num] <= 0:
                        del adj_tr[month_num]
                    notes.append(f"month:{month_word}->{month_num}月(x{explainable})")
            if "1" in extra_tr:
                per_hits = len(re.findall(r"\bper\b", norm_source, re.IGNORECASE))
                zh_per_one_hits = len(
                    re.findall(r"每[^\d\n]{0,8}(?<![0-9_.])1(?![0-9.])", norm_translated)
                )
                explainable = min(extra_tr["1"], per_hits, zh_per_one_hits)
                if explainable > 0:
                    adj_tr["1"] -= explainable
                    if adj_tr["1"] <= 0:
                        del adj_tr["1"]
                    notes.append(f"per->每1(x{explainable})")

            # 3b. Explainable range-unit negative-exponent repetition:
            # e.g. "1407 to 1388 cm-1" -> "1407 cm-1 到 1388 cm-1"
            range_unit_exps = Counter(m.group(1).replace("−", "-") for m in _RANGE_NEG_UNIT_RE.finditer(source_text or ""))
            tr_unit_exps = Counter(m.group(1).replace("−", "-") for m in _UNIT_NEGATIVE_EXPONENT_RE.finditer(norm_translated))
            src_unit_exps = Counter(m.group(1).replace("−", "-") for m in _UNIT_NEGATIVE_EXPONENT_RE.finditer(norm_source))
            for exp_tok, range_count in range_unit_exps.items():
                if exp_tok not in extra_tr:
                    continue
                unit_exp_increase = max(0, tr_unit_exps[exp_tok] - src_unit_exps[exp_tok])
                explainable = min(extra_tr[exp_tok], range_count, unit_exp_increase)
                if explainable > 0:
                    adj_tr[exp_tok] -= explainable
                    if adj_tr[exp_tok] <= 0:
                        del adj_tr[exp_tok]
                    notes.append(f"range_unit_repeat:{exp_tok}(x{explainable})")

            # 3b-2. Explainable grouped subpanel figure reference repetition:
            # e.g. "Fig. 1c, d" -> "图 1c 和图 1d"
            grouped_fig_nums = Counter(m.group(1) for m in _GROUPED_SUBPANEL_ID_RE.finditer(source_text or ""))
            for fig_num, grp_hits in grouped_fig_nums.items():
                if fig_num not in extra_tr:
                    continue
                zh_fig_repeats = len(
                    re.findall(rf"(?:补充图|图|表|图式|公式|Fig\.?|Table)\s*{re.escape(fig_num)}\s*[a-zA-Z]", translated_text or "", re.IGNORECASE)
                )
                src_fig_single = len(
                    re.findall(rf"(?:Supplementary\s+Figs?\.?|Figs?\.?|Figures?|Tables?|Schemes?|Eqs?\.?)\s*{re.escape(fig_num)}\s*[a-zA-Z]", source_text or "", re.IGNORECASE)
                )
                extra_allowed = max(0, zh_fig_repeats - src_fig_single)
                explainable = min(extra_tr[fig_num], grp_hits, extra_allowed)
                if explainable > 0:
                    adj_tr[fig_num] -= explainable
                    if adj_tr[fig_num] <= 0:
                        del adj_tr[fig_num]
                    notes.append(f"grouped_id_repeat:{fig_num}(x{explainable})")

            # 3b-3. Explainable bilingual parenthetical English title/license citation
            # e.g. "知识共享署名4.0国际许可协议（Creative Commons Attribution 4.0 International License）"
            extra_tr_after = adj_tr - adj_src
            if extra_tr_after:
                paren_nums: Counter[str] = Counter()
                for pm in _BILINGUAL_PAREN_RE.finditer(translated_text or ""):
                    inner = pm.group(1)
                    if len(re.findall(r"\b[A-Za-z]{2,}\b", inner)) < 2:
                        continue
                    if _SCI_UNIT_HINT_RE.search(inner):
                        continue
                    for tok in TRANSLATION_NUMBER_RE.findall(normalize_for_numeric_check(inner)):
                        if source_numbers.get(tok, 0) > 0:
                            paren_nums[tok] += 1
                for tok, p_cnt in paren_nums.items():
                    if tok in extra_tr_after:
                        explainable = min(extra_tr_after[tok], p_cnt)
                        if explainable > 0:
                            adj_tr[tok] -= explainable
                            if adj_tr[tok] <= 0:
                                del adj_tr[tok]
                            notes.append(f"bilingual_paren:{tok}(x{explainable})")

        # 3c. Explainable dimension shorthand localization (e.g. 2D -> 二维)
        extra_src = adj_src - adj_tr
        if extra_src:
            for dim_num, dim_zh in DIM_WORD_MAP.items():
                if dim_num not in extra_src:
                    continue
                src_dim_hits = len(re.findall(rf"\b{dim_num}D\b", norm_source))
                zh_dim_hits = len(re.findall(dim_zh, norm_translated))
                explainable = min(extra_src[dim_num], src_dim_hits, zh_dim_hits)
                if explainable > 0:
                    adj_src[dim_num] -= explainable
                    if adj_src[dim_num] <= 0:
                        del adj_src[dim_num]
                    notes.append(f"dim:{dim_num}D->{dim_zh}(x{explainable})")

    missing_numbers = dict(adj_src - adj_tr)
    extra_numbers = dict(adj_tr - adj_src)

    # 4. Percentage-specific diff
    src_pct = {k: v for k, v in missing_numbers.items() if k.endswith("%")}
    tr_pct = {k: v for k, v in extra_numbers.items() if k.endswith("%")}
    pct_mismatches: dict[str, list[str]] = {}
    if src_pct or tr_pct:
        pct_mismatches = {
            "missing": [k for k in src_pct],
            "extra": [k for k in tr_pct],
        }

    # 5. Unit scale check
    unit_mismatches = _detect_unit_scale_mismatches(norm_source, norm_translated)

    # 6. Scientific notation check (only flag if explicit sci tokens differ)
    src_sci = _extract_sci_tokens(source_text)
    tr_sci = _extract_sci_tokens(translated_text)
    sci_mismatches: dict[str, list[str]] = {}
    if src_sci != tr_sci:
        sci_mismatches = {
            "missing": list((src_sci - tr_sci).elements()),
            "extra": list((tr_sci - src_sci).elements()),
        }

    # 7. Identifier check (contextualize if numbers differ)
    src_ids = _extract_identifier_numbers(source_text, include_zh=False)
    tr_ids = _extract_identifier_numbers(translated_text, include_zh=True)
    missing_id_nums = src_ids - tr_ids
    identifier_mismatches: list[str] = []
    if missing_id_nums and (missing_numbers or extra_numbers):
        for m in _IDENTIFIER_RE.finditer(source_text or ""):
            nums = re.findall(r"\d+", m.group(0))
            if any(n in missing_id_nums for n in nums):
                identifier_mismatches.append(m.group(0))

    has_numeric_error = bool(missing_numbers or extra_numbers)
    has_error = bool(
        has_numeric_error
        or doi_mismatches
        or untranslated_spans
        or unit_mismatches
    )
    if not has_error:
        return TranslationValidationResult(
            is_valid=True,
            reason_code="PASS",
            summary="翻译数值、单位、DOI、图表编号及中文完整性校验全部通过。",
            notes=notes,
        )

    mismatch_classification, mismatch_locations = _locate_mismatches(
        source_text, translated_text, missing_numbers, extra_numbers
    )

    if doi_mismatches:
        code = "DOI_MISMATCH"
        summary = f"DOI 保留不一致: {doi_mismatches}"
    elif untranslated_spans and not has_numeric_error:
        code = "UNTRANSLATED_PROSE"
        summary = f"检测到 {len(untranslated_spans)} 段英文正文未翻译。"
    elif pct_mismatches:
        code = "PERCENTAGE_MISMATCH"
        summary = f"百分比数值不一致: missing={missing_numbers}, extra={extra_numbers}"
    elif unit_mismatches and not has_numeric_error:
        code = "UNIT_MISMATCH"
        summary = f"物理单位量纲变化: {unit_mismatches}"
    elif sci_mismatches and (sci_mismatches.get("missing") or sci_mismatches.get("extra")):
        code = "SCIENTIFIC_NOTATION_MISMATCH"
        summary = f"科学计数法或数值不一致: missing={missing_numbers}, extra={extra_numbers}, sci={sci_mismatches}"
    else:
        code = "NUMERIC_MISMATCH"
        extra_note = f"; 未翻译段落={len(untranslated_spans)}" if untranslated_spans else ""
        summary = f"数值/编号保留校验未通过: missing={missing_numbers}, extra={extra_numbers}{extra_note}"

    return TranslationValidationResult(
        is_valid=False,
        reason_code=code,
        summary=summary,
        missing_numbers=missing_numbers,
        extra_numbers=extra_numbers,
        unit_mismatches=unit_mismatches,
        percentage_mismatches=pct_mismatches,
        scientific_notation_mismatches=sci_mismatches,
        doi_mismatches=doi_mismatches,
        identifier_mismatches=identifier_mismatches,
        untranslated_spans=untranslated_spans,
        notes=notes,
        mismatch_classification=mismatch_classification,
        mismatch_locations=mismatch_locations,
    )
