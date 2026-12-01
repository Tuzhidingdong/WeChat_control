from __future__ import annotations

import hashlib
import inspect
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import scripts.worker_orchestrator as wo
from scripts.figure_caption_contract import (
    assemble_slot1_figure_captions,
    build_approved_figure_caption_map,
    _parse_blocks,
)


FIGURES = [
    {"fig_id": 1, "label": "Fig. 1", "subpanels_detected": ["a"], "full_caption": "Figure 1 source caption."},
    {"fig_id": 2, "label": "Fig. 2", "subpanels_detected": [], "full_caption": "Figure 2 source caption."},
    {"fig_id": 3, "label": "Fig. 3", "subpanels_detected": ["a", "b"], "full_caption": "Figure 3 source caption."},
]

# The final line of each block is immediately followed by the next FIGURE_ID.
# Figure 2 intentionally has an empty ALLOWED_SUBPANELS value.
SOURCE = """FIGURE_ID: 1
ALLOWED_SUBPANELS: a
ORIGINAL_CAPTION:
Figure 1 source text for panel (a).
FIGURE_ID: 2
ALLOWED_SUBPANELS:
ORIGINAL_CAPTION:
Figure 2 source text without subpanels.
FIGURE_ID: 3
ALLOWED_SUBPANELS: a, b
ORIGINAL_CAPTION:
Figure 3 source text for panels (a) and (b).
"""

# Short translations with no reproduced panel labels are intentional: the
# adapter must not become a second translation-quality validator.
TRANSLATED = """FIGURE_ID: 1
图 1 极短译文。
FIGURE_ID: 2
无子图的译文。
FIGURE_ID: 3
图 3 简短译文。
"""

REVIEW_TEXT = "TRANSLATION_STATUS: PASS\nAll body and caption shards reviewed.\n"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _approval_inputs(
    source: str = SOURCE,
    translated: str = TRANSLATED,
    *,
    review_text: str = REVIEW_TEXT,
):
    source_bytes = source.encode("utf-8")
    translated_bytes = translated.encode("utf-8")
    review_bytes = review_text.encode("utf-8")
    fixture_dir = Path(tempfile.gettempdir()) / "wechat-caption-contract-fixtures"
    fixture_dir.mkdir(parents=True, exist_ok=True)
    chunk_fixtures = {}
    for fid in _parse_blocks(source, source=True):
        output_path = fixture_dir / f"caption-chunk-{fid}.md"
        output_text = f"fixture translated chunk {fid}"
        output_path.write_text(output_text, encoding="utf-8")
        chunk_fixtures[fid] = {
            "chunk_id": f"figure_captions_{fid:04d}_fixture",
            "input_sha256": f"source-chunk-{fid}",
            "output_sha256": _sha(output_path.read_bytes()),
            "output_path": str(output_path),
        }

    shard_hashes = {
        "src_captions_01.md": "source-shard-sha",
        "zh_captions_01.md": "translated-shard-sha",
    }
    report_sha = _sha(review_bytes)
    report_text_sha = _sha(review_text.encode("utf-8"))
    manifest = {
        "complete": True,
        "status": "complete",
        "review_status": "PASS",
        "caption_source_sha256": _sha(source_bytes),
        "figure_captions_sha256": _sha(translated_bytes),
        "review_job_id": "review-job-fixture",
        "review_model": "reviewer-fixture",
        "review_input_signature": "review-input-fixture",
        "review_round": 0,
        "review_report_sha256": report_sha,
        "review_text_sha256": report_text_sha,
        "review_shard_sha256": shard_hashes,
        "review_path": "translation_review.md",
        "figure_caption_identity_map": [
            {
                "figure_id": fid,
                "source_caption_sha256": _sha(" ".join(record["caption"].split()).encode("utf-8")),
                "translation_chunk_ids": [chunk_fixtures[fid]["chunk_id"]],
                "translation_input_sha256": [chunk_fixtures[fid]["input_sha256"]],
                "translation_output_sha256": [chunk_fixtures[fid]["output_sha256"]],
            }
            for fid, record in _parse_blocks(source, source=True).items()
        ],
        "caption_chunks": [
            {
                **chunk_fixtures[fid],
                "state": "complete",
            }
            for fid, _record in _parse_blocks(source, source=True).items()
        ],
    }
    review_job = {
        "state": "completed",
        "job_id": "review-job-fixture",
        "model_id": "reviewer-fixture",
        "input_signature": "review-input-fixture",
        "review_round": 0,
        "report_sha256": report_text_sha,
        "output_sha256": report_sha,
        "shard_sha256": shard_hashes,
    }
    return {
        "captions_source": source,
        "captions_zh": translated,
        "expected_figures": FIGURES,
        "translation_manifest": manifest,
        "captions_source_bytes": source_bytes,
        "captions_zh_bytes": translated_bytes,
        "translation_review_text": review_text,
        "translation_review_bytes": review_bytes,
        "translation_review_job": review_job,
    }


def _approved_map(**overrides):
    args = _approval_inputs(**overrides)
    return build_approved_figure_caption_map(**args)


class TestFigureCaptionContract(unittest.TestCase):

    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._temp.name)
        self.addCleanup(self._temp.cleanup)

    def _three_round_finalization_inputs(self):
        failed_report = (
            "TRANSLATION_STATUS: FAIL\n"
            "### Issue 1\n"
            "- **ACTION:** REPLACE\n"
            "- **Location:** zh_body_01.md:1\n"
            "- **Original English sentence:** \"Body source sentence.\"\n"
            "- **Current Chinese sentence:** \"正文定稿前句。\"\n"
            "- **Concrete error and reason:** One scientific term needs correction.\n"
            "- **Guidance:** Use the terminology in the supplied source.\n"
        )
        args = _approval_inputs(review_text=failed_report)
        manifest = args["translation_manifest"]
        job = args["translation_review_job"]
        report_bytes = failed_report.encode("utf-8")
        report_sha = _sha(report_bytes)
        text_sha = _sha(failed_report.encode("utf-8"))
        translation_dir = self.tmp_path / "translation"
        translation_dir.mkdir(parents=True, exist_ok=True)
        review_path = translation_dir / "translation_review.md"
        review_path.write_bytes(report_bytes)

        shard_bytes = {
            "src_captions_01.md": b"FIGURE_ID: 1\nFigure source caption shards\n",
            "zh_captions_01.md": b"FIGURE_ID: 1\nTranslated caption shards\n",
        }
        shard_hashes = {name: _sha(raw) for name, raw in shard_bytes.items()}
        job.update({
            "review_round": 2,
            "report_sha256": text_sha,
            "output_sha256": report_sha,
            "shard_sha256": shard_hashes,
            "translation_dir": str(translation_dir.resolve()),
        })
        manifest.update({
            "complete": True,
            "status": "finalized_after_repairs",
            "review_status": "FAIL",
            "review_job_id": job["job_id"],
            "review_model": job["model_id"],
            "review_input_signature": job["input_signature"],
            "review_round": 2,
            "review_report_sha256": report_sha,
            "review_text_sha256": text_sha,
            "review_shard_sha256": shard_hashes,
            "review_path": str(review_path),
            "source_sha256": _sha(b"Body source sentence."),
            "repair_rounds_completed": 3,
            "post_repair_reviewer_run": False,
            "draft_delivery_eligible": True,
            "round3_repair_summary": {
                "repaired_count": 1,
                "deleted_count": 0,
                "unlocated_count": 0,
                "failed_count": 0,
            },
        })

        body_source = b"Body source sentence."
        body_output = "正文定稿句。\n".encode("utf-8")
        body_chunk_path = translation_dir / "body_chunk.md"
        body_chunk_path.write_bytes(body_output)
        body_records = [{
            "chunk_id": "body_0001_finalized_fixture",
            "input_sha256": _sha(body_source),
            "output_sha256": _sha(body_output),
            "state": "complete",
            "output_path": str(body_chunk_path),
        }]
        manifest["body_chunks"] = body_records
        manifest["full_translation_sha256"] = _sha(body_output)
        manifest["figure_captions_sha256"] = _sha(args["captions_zh_bytes"])

        def receipt_digest(records):
            normalized = []
            for record in records:
                output_raw = str(record.get("output_path") or "")
                normalized.append({
                    "chunk_id": str(record.get("chunk_id") or ""),
                    "input_sha256": str(record.get("input_sha256") or ""),
                    "output_sha256": str(record.get("output_sha256") or ""),
                    "state": str(record.get("state") or ""),
                    "output_path": str(Path(output_raw).resolve()) if output_raw else "",
                })
            payload = __import__("json").dumps(
                normalized, ensure_ascii=False, sort_keys=True, separators=(",", ":")
            )
            return _sha(payload.encode("utf-8"))

        manifest["finalization_status"] = "FINALIZED_AFTER_3_REPAIR_ROUNDS"
        proof = {
            "schema_version": 1,
            "status": "FINALIZED_AFTER_3_REPAIR_ROUNDS",
            "repair_rounds_completed": 3,
            "post_repair_reviewer_run": False,
            "draft_delivery_eligible": True,
            "source_sha256": manifest["source_sha256"],
            "caption_source_sha256": manifest["caption_source_sha256"],
            "full_translation_sha256": manifest["full_translation_sha256"],
            "figure_captions_sha256": manifest["figure_captions_sha256"],
            "body_chunk_receipts_sha256": receipt_digest(body_records),
            "caption_chunk_receipts_sha256": receipt_digest(manifest["caption_chunks"]),
            "review": {
                "verdict": "FAIL",
                "job_id": job["job_id"],
                "model_id": job["model_id"],
                "input_signature": job["input_signature"],
                "review_round": 2,
                "report_sha256": report_sha,
                "report_text_sha256": text_sha,
                "shard_sha256": shard_hashes,
                "shard_archive": "review_history/round_3",
            },
        }
        manifest["finalization_proof"] = proof
        archive = translation_dir / "review_history" / "round_3"
        archive.mkdir(parents=True, exist_ok=True)
        for name, raw in shard_bytes.items():
            (archive / name).write_bytes(raw)

        args.update({
            "translation_review_text": failed_report,
            "translation_review_bytes": report_bytes,
            "translation_review_job": job,
            "full_translation_bytes": body_output,
            "translation_review_shards": shard_bytes,
        })
        return args

    def test_three_round_finalization_is_eligible_without_becoming_reviewer_pass(self):
        args = self._three_round_finalization_inputs()
        result = build_approved_figure_caption_map(**args)
        self.assertEqual(list(result), [1, 2, 3])
        self.assertEqual(args["translation_manifest"]["review_status"], "FAIL")
        self.assertEqual(args["translation_review_text"].splitlines()[0], "TRANSLATION_STATUS: FAIL")
        self.assertEqual(
            args["translation_manifest"]["finalization_status"],
            "FINALIZED_AFTER_3_REPAIR_ROUNDS",
        )
        self.assertIs(
            wo._translation_review_pass_is_hash_bound(
                manifest=args["translation_manifest"],
                review_job=args["translation_review_job"],
                review_text=args["translation_review_text"],
                review_bytes=args["translation_review_bytes"],
                observed_shard_sha256=args["translation_review_job"]["shard_sha256"],
                review_path=Path(args["translation_manifest"]["review_path"]),
            ),
            False,
        )

    def test_three_round_finalization_rejects_tampered_body_or_archived_review_shards(self):
        args = self._three_round_finalization_inputs()
        with self.assertRaisesRegex(ValueError, "full-translation asset changed"):
            build_approved_figure_caption_map(
                **{**args, "full_translation_bytes": args["full_translation_bytes"] + b"tampered"}
            )

        args = self._three_round_finalization_inputs()
        tampered_shards = dict(args["translation_review_shards"])
        tampered_shards["zh_captions_01.md"] += b"tampered"
        with self.assertRaisesRegex(ValueError, "archived third-round Reviewer input hash changed"):
            build_approved_figure_caption_map(
                **{**args, "translation_review_shards": tampered_shards}
            )

    def test_three_round_finalization_rejects_incomplete_repair_summary(self):
        args = self._three_round_finalization_inputs()
        args["translation_manifest"]["round3_repair_summary"]["unlocated_count"] = 1
        with self.assertRaisesRegex(ValueError, "proof is incomplete or inconsistent"):
            build_approved_figure_caption_map(**args)

    def test_empty_subpanel_inventory_and_adjacent_ids_do_not_swallow_next_figure(self):
        records = _parse_blocks(SOURCE, source=True)
        assert list(records) == [1, 2, 3]
        assert records[2]["allowed_subpanels"] == ""
        assert "Figure 2 source text" in records[2]["caption"]
        assert "Figure 3 source text" not in records[2]["caption"]


    def test_identity_adapter_accepts_short_reviewed_text_without_translation_quality_checks(self):
        captions = _approved_map()
        assert captions == {
            1: "极短译文。",
            2: "无子图的译文。",
            3: "简短译文。",
        }


    def test_identity_adapter_rejects_missing_translated_figure_record(self):
        incomplete = TRANSLATED.split("FIGURE_ID: 3", 1)[0]
        with self.assertRaisesRegex(ValueError, "Translated FIGURE_ID inventory/order"):
            _approved_map(translated=incomplete)


    def test_identity_adapter_rejects_duplicate_translated_figure_id(self):
        duplicated = TRANSLATED.replace("FIGURE_ID: 3", "FIGURE_ID: 2")
        with self.assertRaisesRegex(ValueError, "occurs more than once"):
            _approved_map(translated=duplicated)


    def test_identity_adapter_rejects_translated_records_in_wrong_figure_order(self):
        blocks = TRANSLATED.split("FIGURE_ID: ")
        reordered = "FIGURE_ID: " + blocks[1] + "FIGURE_ID: " + blocks[3] + "FIGURE_ID: " + blocks[2]
        with self.assertRaisesRegex(ValueError, "Translated FIGURE_ID inventory/order"):
            _approved_map(translated=reordered)


    def test_identity_adapter_uses_figure_id_without_requiring_translator_wrapper_lines(self):
        assert "ALLOWED_SUBPANELS:" not in TRANSLATED
        assert "ORIGINAL_CAPTION:" not in TRANSLATED
        assert _approved_map()[2] == "无子图的译文。"


    def test_assembly_requires_translation_reviewer_pass_and_exact_asset_hashes(self):
        args = _approval_inputs()
        args["translation_manifest"]["review_status"] = "pending"
        with self.assertRaisesRegex(ValueError, "not approved by the Translation Reviewer"):
            build_approved_figure_caption_map(**args)

        args = _approval_inputs()
        args["captions_zh_bytes"] += b"tampered"
        with self.assertRaisesRegex(ValueError, "changed after Translation Reviewer PASS"):
            build_approved_figure_caption_map(**args)


    def test_identity_map_requires_matching_manifest_chunk_receipts(self):
        args = _approval_inputs()
        args["translation_manifest"]["caption_chunks"] = []
        with self.assertRaisesRegex(ValueError, "not backed by its exact completed manifest receipt"):
            build_approved_figure_caption_map(**args)


    def test_assembly_requires_hash_bound_completed_reviewer_report_and_caption_shards(self):
        args = _approval_inputs()
        args["translation_review_job"]["output_sha256"] = "stale"
        with self.assertRaisesRegex(ValueError, "report hash"):
            build_approved_figure_caption_map(**args)

        args = _approval_inputs()
        args["translation_review_job"]["shard_sha256"] = {"src_captions_01.md": "source"}
        with self.assertRaisesRegex(ValueError, "both source and translated caption shards"):
            build_approved_figure_caption_map(**args)


    def test_reviewer_report_must_contain_exactly_one_pass_verdict(self):
        with self.assertRaisesRegex(ValueError, "not a single PASS"):
            _approved_map(review_text="TRANSLATION_STATUS: PASS\nTRANSLATION_STATUS: FAIL\n")


    def test_deterministically_replaces_writer_markers_with_approved_caption_and_cdn_rows(self):
        markdown = """# Article
    ## 2. 图 1 实验结果
    <!-- FIGURE_CAPTION_SLOT: 1 -->

    ## 3. 图 2 稳定性
    <!-- FIGURE_CAPTION_SLOT: 2 -->

    ## 4. 图 3 表征
    <!-- FIGURE_CAPTION_SLOT: 3 -->
    """
        output = assemble_slot1_figure_captions(
            markdown,
            {"figures": FIGURES},
            _approved_map(),
            {
                1: "https://mmbiz.qpic.cn/fig1.png",
                2: "https://mmbiz.qpic.cn/fig2.png",
                3: "https://mmbiz.qpic.cn/fig3.png",
            },
        )
        assert "FIGURE_CAPTION_SLOT" not in output
        assert output.count("![图 1 ｜") == 1
        assert output.count("![图 2 ｜") == 1
        assert output.count("![图 3 ｜") == 1
        assert output.index("![图 1 ｜") < output.index("![图 2 ｜") < output.index("![图 3 ｜")
        assert "https://mmbiz.qpic.cn/fig2.png" in output
        assert "极短译文" in output


    def test_unknown_writer_marker_is_diagnosed_removed_and_expected_figures_still_assemble(self):
        markdown = """# Article
## 2. 图 1 实验结果
<!-- FIGURE_CAPTION_SLOT: 1 -->
<!-- FIGURE_CAPTION_SLOT: 999 -->

## 3. 图 2 稳定性
<!-- FIGURE_CAPTION_SLOT: 2 -->

## 4. 图 3 表征
<!-- FIGURE_CAPTION_SLOT: 3 -->
"""
        diagnostics = []
        with patch(
            "scripts.literature_typesetter.verify_grounding_assertions",
            side_effect=AssertionError("legacy semantic gate must not run in PR16"),
        ) as legacy_gate:
            with self.assertWarnsRegex(RuntimeWarning, "FIGURE_ID 999"):
                output = assemble_slot1_figure_captions(
                    markdown,
                    {"figures": FIGURES},
                    _approved_map(),
                    {
                        1: "https://mmbiz.qpic.cn/fig1.png",
                        2: "https://mmbiz.qpic.cn/fig2.png",
                        3: "https://mmbiz.qpic.cn/fig3.png",
                    },
                    diagnostics=diagnostics,
                )

        self.assertEqual(len(diagnostics), 1)
        self.assertEqual(diagnostics[0]["code"], "UNKNOWN_FIGURE_CAPTION_SLOT")
        self.assertEqual(diagnostics[0]["figure_id"], 999)
        self.assertEqual(diagnostics[0]["line"], 4)
        self.assertNotIn("FIGURE_CAPTION_SLOT", output)
        self.assertEqual(
            [int(value) for value in __import__("re").findall(r"!\[图 (\d+) ｜", output)],
            [1, 2, 3],
        )
        legacy_gate.assert_not_called()

    def test_writer_revision_is_reassembled_from_the_same_approved_caption_asset(self):
        approved = _approved_map()
        cdn = {
            1: "https://mmbiz.qpic.cn/fig1.png",
            2: "https://mmbiz.qpic.cn/fig2.png",
            3: "https://mmbiz.qpic.cn/fig3.png",
        }
        first_writer = "# Article\n## 图 1 实验结果\n<!-- FIGURE_CAPTION_SLOT: 1 -->\n"
        revised_writer = "# Revised Article\n补充了正文论述。\n## 图 1 实验结果\n<!-- FIGURE_CAPTION_SLOT: 1 -->\n"
        first = assemble_slot1_figure_captions(first_writer, {"figures": [FIGURES[0]]}, {1: approved[1]}, {1: cdn[1]})
        revised = assemble_slot1_figure_captions(revised_writer, {"figures": [FIGURES[0]]}, {1: approved[1]}, {1: cdn[1]})
        assert "补充了正文论述" not in first
        assert "补充了正文论述" in revised
        assert revised.count("![图 1 ｜ 极短译文。]") == 1
        assert "https://mmbiz.qpic.cn/fig1.png" in revised


    def test_assembly_rejects_missing_duplicate_or_ambiguous_cdn_bindings(self):
        approved = _approved_map()
        markdown = "\n".join(f"## 图 {fid}\n<!-- FIGURE_CAPTION_SLOT: {fid} -->" for fid in (1, 2, 3))
        with self.assertRaisesRegex(ValueError, "exactly cover"):
            assemble_slot1_figure_captions(markdown, {"figures": FIGURES}, approved, {1: "https://mmbiz.qpic.cn/1"})
        with self.assertRaisesRegex(ValueError, "same CDN URL"):
            assemble_slot1_figure_captions(
                markdown,
                {"figures": FIGURES},
                approved,
                {1: "https://mmbiz.qpic.cn/shared", 2: "https://mmbiz.qpic.cn/shared", 3: "https://mmbiz.qpic.cn/3"},
            )


    def test_assembly_rejects_caption_mapping_with_wrong_order_or_duplicates(self):
        markdown = "\n".join(f"## 图 {fid}\n<!-- FIGURE_CAPTION_SLOT: {fid} -->" for fid in (1, 2, 3))
        with self.assertRaisesRegex(ValueError, "incomplete, duplicated, or out of order"):
            assemble_slot1_figure_captions(
                markdown,
                {"figures": FIGURES},
                {2: "二", 1: "一", 3: "三"},
                {1: "https://mmbiz.qpic.cn/1", 2: "https://mmbiz.qpic.cn/2", 3: "https://mmbiz.qpic.cn/3"},
            )


    def test_missing_image_rows_are_inserted_after_matching_figure_heading(self):
        markdown = """# Article
    ## 2. 图 1 实验结果
    相关结果见图 1。

    ## 3. 图 2 稳定性
    相关结果见图 2。

    ## 4. 图 3 表征
    相关结果见图 3。

    ## 5. 结论
    总结。
    """
        output = assemble_slot1_figure_captions(
            markdown,
            {"figures": FIGURES},
            _approved_map(),
            {
                1: "https://mmbiz.qpic.cn/fig1.png",
                2: "https://mmbiz.qpic.cn/fig2.png",
                3: "https://mmbiz.qpic.cn/fig3.png",
            },
        )
        assert output.index("![图 1 ｜") < output.index("## 3.")
        assert output.index("![图 2 ｜") < output.index("## 4.")
        assert output.index("![图 3 ｜") < output.index("## 5.")


    def test_two_figures_with_one_shared_unmarked_reference_position_fail_closed(self):
        markdown = "# Article\n相关结果见图 1 和图 2。\n"
        with self.assertRaisesRegex(ValueError, "same Writer insertion point"):
            assemble_slot1_figure_captions(
                markdown,
                {"figures": FIGURES[:2]},
                {1: "译文一", 2: "译文二"},
                {1: "https://mmbiz.qpic.cn/1", 2: "https://mmbiz.qpic.cn/2"},
            )


    def test_paper_without_main_text_figures_can_have_an_empty_reviewed_mapping(self):
        source_bytes = b""
        translated_bytes = b""
        review_bytes = REVIEW_TEXT.encode("utf-8")
        result = build_approved_figure_caption_map(
            "",
            "",
            [],
            translation_manifest={
                "complete": True,
                "status": "complete",
                "review_status": "PASS",
                "caption_source_sha256": _sha(source_bytes),
                "figure_captions_sha256": _sha(translated_bytes),
                "review_job_id": "empty-paper-review-job",
                "review_model": "reviewer-fixture",
                "review_input_signature": "empty-paper-input",
                "review_round": 0,
                "review_report_sha256": _sha(review_bytes),
                "review_text_sha256": _sha(REVIEW_TEXT.encode("utf-8")),
                "review_shard_sha256": {
                    "src_body_01.md": "source-body-shard",
                    "zh_body_01.md": "translated-body-shard",
                },
            },
            captions_source_bytes=source_bytes,
            captions_zh_bytes=translated_bytes,
            translation_review_text=REVIEW_TEXT,
            translation_review_bytes=review_bytes,
            translation_review_job={
                "state": "completed",
                "job_id": "empty-paper-review-job",
                "model_id": "reviewer-fixture",
                "input_signature": "empty-paper-input",
                "review_round": 0,
                "report_sha256": _sha(REVIEW_TEXT.encode("utf-8")),
                "output_sha256": _sha(review_bytes),
                "shard_sha256": {
                    "src_body_01.md": "source-body-shard",
                    "zh_body_01.md": "translated-body-shard",
                },
            },
        )
        assert result == {}


    def test_assembler_is_a_data_only_consumer_and_does_not_dispatch_translation(self):
        source = inspect.getsource(assemble_slot1_figure_captions)
        assert "Translator" not in source
        assert "_translate_text_asset" not in source
        assert "run_full_translation_worker" not in source


