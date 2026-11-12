from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from scripts.worker_orchestrator import _slot_cache_signature, _translation_chunk_is_valid


class WriterSlotCacheSafetyTests(unittest.TestCase):
    def test_translation_numeric_multiset_must_match_exactly(self):
        source = "容量达到 120 mAh g-1，循环 500 次，效率 99.5%。"
        self.assertTrue(_translation_chunk_is_valid(
            source, "容量达到 120 mAh g-1，循环 500 次，效率 99.5%。"
        ))
        self.assertFalse(_translation_chunk_is_valid(
            source, "容量达到 120 mAh g-1，循环 500 次。"
        ))
        self.assertFalse(_translation_chunk_is_valid(
            source, "容量达到 120 mAh g-1，循环 500 次，效率 99.5%，另一个 99.5%。"
        ))
        self.assertFalse(_translation_chunk_is_valid(
            source, "容量达到 120 mAh g-1，循环 500 次，效率 99.4%。"
        ))

    def test_slot_signature_changes_when_plan_changes(self):
        base = {"slot": 1, "topic_name": "Topic A", "collection_pillar_id": "literature_manuscript"}
        first = _slot_cache_signature(base, None, None, None, None, ["writer-a"])
        changed = _slot_cache_signature(
            {**base, "topic_name": "Topic B"}, None, None, None, None, ["writer-a"]
        )
        self.assertNotEqual(first, changed)

    def test_slot_signature_changes_when_translation_or_model_changes(self):
        with tempfile.TemporaryDirectory() as temp:
            translation = Path(temp) / "translation.md"
            captions = Path(temp) / "captions.md"
            translation.write_text("translation v1", encoding="utf-8")
            captions.write_text("captions v1", encoding="utf-8")
            base = {"slot": 1, "topic_name": "Academic"}
            first = _slot_cache_signature(
                base, None, translation, captions, {1: "https://cdn/fig1"}, ["writer-a"]
            )
            translation.write_text("translation v2", encoding="utf-8")
            changed_translation = _slot_cache_signature(
                base, None, translation, captions, {1: "https://cdn/fig1"}, ["writer-a"]
            )
            changed_model = _slot_cache_signature(
                base, None, translation, captions, {1: "https://cdn/fig1"}, ["writer-b"]
            )
            self.assertNotEqual(first, changed_translation)
            self.assertNotEqual(changed_translation, changed_model)


if __name__ == "__main__":
    unittest.main()
