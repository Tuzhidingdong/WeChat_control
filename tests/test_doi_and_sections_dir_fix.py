"""Targeted regression tests for DOI normalization and diagnostics_root scope."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.translation_validator import validate_translation_chunk  # noqa: E402


class TestDoiNormalizationAndValidation(unittest.TestCase):
    def test_pdf_newline_wraps_in_doi(self):
        src = (
            "Ref 1: https://doi.org/10.\n1103/PhysRevB.19.3593 .\n"
            "Ref 2: https://doi.org/10.1038/\ns41586-021-03268-x .\n"
            "Ref 3: https://doi.org/10.1103/PhysRevLett.\n127.040503 ."
        )
        zh = (
            "参考文献1：https://doi.org/10.1103/PhysRevB.19.3593。\n"
            "参考文献2：https://doi.org/10.1038/s41586-021-03268-x。\n"
            "参考文献3：https://doi.org/10.1103/PhysRevLett.127.040503。"
        )
        res = validate_translation_chunk(src, zh)
        self.assertTrue(res.is_valid, msg=f"Expected valid, got {res.reason_code}: {res.doi_mismatches}")

    def test_hyphen_space_wrap_in_doi(self):
        src = "Ref: https://doi.org/10.1140/epjqt/s40507- 019- 0072- 0 ."
        zh = "参考文献：https://doi.org/10.1140/epjqt/s40507-019-0072-0。"
        res = validate_translation_chunk(src, zh)
        self.assertTrue(res.is_valid, msg=f"Expected valid, got {res.reason_code}: {res.doi_mismatches}")

    def test_glued_reference_number_after_doi(self):
        src = "1. A. Author, https://doi.org/10.1038/s41567-024-02741-4 . 2. B. Author."
        zh = "参考文献：1. A. Author，https://doi.org/10.1038/s41567-024-02741-4.2. B. Author。"
        res = validate_translation_chunk(src, zh)
        self.assertTrue(res.is_valid, msg=f"Expected valid, got {res.reason_code}: {res.doi_mismatches}")

    def test_legitimate_doi_with_dots_preserved(self):
        src = "Ref: https://doi.org/10.1063/1.1660761 ."
        zh = "参考文献：https://doi.org/10.1063/1.1660761。"
        res = validate_translation_chunk(src, zh)
        self.assertTrue(res.is_valid, msg=f"Expected valid, got {res.reason_code}: {res.doi_mismatches}")

    def test_deleted_doi_still_detected(self):
        src = "Ref: https://doi.org/10.1038/s41567-024-02741-4 ."
        zh = "参考文献：已省略。"
        res = validate_translation_chunk(src, zh)
        self.assertFalse(res.is_valid)
        self.assertEqual(res.reason_code, "DOI_MISMATCH")

    def test_modified_doi_suffix_still_detected(self):
        src = "Ref: https://doi.org/10.1063/1.1660761 ."
        zh = "参考文献：https://doi.org/10.1063/1.9999999。"
        res = validate_translation_chunk(src, zh)
        self.assertFalse(res.is_valid)
        self.assertEqual(res.reason_code, "DOI_MISMATCH")


if __name__ == "__main__":
    unittest.main()
