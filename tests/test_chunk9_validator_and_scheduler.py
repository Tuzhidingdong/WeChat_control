import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))

import translation_validator

DIAG_9 = pathlib.Path(
    r"E:\Agent\WeChat\data\literature_cache\10_1038_s41467-026-79156-7\translation\diagnostics\body_0009_97f8b0b58e"
)


def test_chunk9_three_historical_outputs_still_caught_for_real_errors():
    if not DIAG_9.exists():
        return
    src = (DIAG_9 / "source_chunk.txt").read_text(encoding="utf-8")

    # attempt_01: missing Zview 2, 1 Hz / 25+-1 C, 202338, 39, 40, 41; extra 2023
    zh1 = (DIAG_9 / "attempt_01_initial_iceman-contributor-free.zh.md").read_text(encoding="utf-8")
    r1 = translation_validator.validate_translation_chunk(src, zh1)
    assert not r1.is_valid
    assert r1.reason_code == "NUMERIC_MISMATCH"

    # attempt_02: repair added extra equation numbers 4, 5, 6, 7, 8 and still missed 2, 1
    zh2 = (DIAG_9 / "attempt_02_repair_iceman-contributor-free.zh.md").read_text(encoding="utf-8")
    r2 = translation_validator.validate_translation_chunk(src, zh2)
    assert not r2.is_valid
    for extra_num in ("4", "5", "6", "7", "8"):
        assert extra_num in r2.extra_numbers

    # attempt_03: beam omitted Zview 2 and 1
    zh3 = (DIAG_9 / "attempt_03_initial_beam-free.zh.md").read_text(encoding="utf-8")
    r3 = translation_validator.validate_translation_chunk(src, zh3)
    assert not r3.is_valid
    assert "2" in r3.missing_numbers
    assert "1" in r3.missing_numbers


def test_year_and_superscript_ref_separated_without_relaxing_science():
    src = "BIOVIA Materials Studio 202338. Tested at 25 ± 1 °C from 100 kHz to 1 Hz."
    ok_zh = "使用 BIOVIA Materials Studio 2023 [38]。在 25 ± 1 °C 下从 100 kHz 至 1 Hz 测试。"
    r_ok = translation_validator.validate_translation_chunk(src, ok_zh)
    assert r_ok.is_valid

    missing_ref_zh = "使用 BIOVIA Materials Studio 2023。在 25 ± 1 °C 下从 100 kHz 至 1 Hz 测试。"
    r_miss = translation_validator.validate_translation_chunk(src, missing_ref_zh)
    assert not r_miss.is_valid
    assert "38" in r_miss.missing_numbers
    assert "2023" not in r_miss.missing_numbers
    src = "The cell was tested at 25 ± 1 °C from 100 kHz to 1 Hz using Zview 2."
    bad_zh = "电池在 25 ± 1 °C 下从 100 kHz 测试至 Hz，使用 ZView。"
    res = translation_validator.validate_translation_chunk(src, bad_zh)
    assert not res.is_valid
    assert "1" in res.missing_numbers
    assert "2" in res.missing_numbers
