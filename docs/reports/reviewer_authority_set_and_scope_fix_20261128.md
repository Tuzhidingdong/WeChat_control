# Reviewer Issue 完整集合与目标范围防重放补充报告

- **日期**: 2026-11-28
- **分支**: `fix/reviewer-contract-authority-glossary-20261128`
- **基准提交**: `a8b4cd2897ad72eb4cc79757cb713b1ba375efe8`

---

## 1. 缺口 A：完整 Issue 集合一对一强制校验（源码验证）

在 `scripts/worker_orchestrator.py` `_apply_sentence_level_review_repairs()` 中新增完整集合比对：
- 在完成 7 字段 canonical key（`issue_id`, `action`, `location`, `original_en`, `current_zh`, `reason`, `guidance`）逐条校验与去重后，强制校验 `len(consumed_keys) == len(canonical_by_key) and len(authorized_issues) == len(_vr["issues"])`。
- 若只传入报告中的部分 Issue（如 2 条只传第 1 条或第 2 条），在启动任何 Repair Worker 与写入任何文件前直接抛出 `RuntimeError("[Authority Violation] Partial issue execution is forbidden...")`。
- 若传入完整集合但顺序调整，允许执行并按内部 canonical Issues 顺序/倒序 span 正常完成。

---

## 2. 缺口 B：真实审查目标、Shard 与轮次防重放绑定（源码验证）

1. **Manifest / Job 状态绑定**：
   - `run_full_translation_worker()` 在 Reviewer 终态写盘 `translation_review_job.json` 时写入 `review_round`、`translation_dir`、`report_sha256`、`input_signature`，并在 Round 1/2/3 调用 `_apply_sentence_level_review_repairs()` 时传入 `expected_review_signature=review_input_signature`、`expected_review_round=review_round`。
   - `_apply_sentence_level_review_repairs()` 在执行前核验 `translation_review_job.json` 中的 `translation_dir`、`report_sha256`、`input_signature` 与 `review_round`；任何跨文章、跨 run 或跨轮次重放均直接抛出 `RuntimeError("[Authority Violation] ...")` / `round mismatch`。
2. **Shard 到 Chunk 范围绑定**：
   - 当 `translation_dir/review_shards/` 存在且 `Location` 指定 `zh_body_XX.md` / `zh_captions_XX.md` 时，读取对应 shard 文件并核验 `current_zh` 确实存在于该 shard 内，同时按 `body_records` / `caption_records` 拼接字符区间映射该 shard 实际覆盖的 `chunk_id` 集合 `eligible_cids`。
   - 若 shard 内容与当前目标分块不匹配，则 `eligible_cids = set()`（Fail-Closed，绝不因另一分块或另一资产恰好有相同中文句子而误匹配）。

---

## 3. 本机测试证明与未覆盖边界

- **本机测试证明**（命令与实际结果）：
  ```powershell
  python -m pytest tests/test_translation_patch_and_scope_fixes.py tests/test_reviewer_authority_glossary_contract.py tests/test_provenance_gate.py tests/test_pdf_vision_fallback.py tests/test_dual_channel_ctx_upgrade.py tests/test_cross_run_reliability_fixes_20261125.py tests/test_session_contaminated_reuse_regression_20261125.py tests/test_structured_reviewer_gate.py tests/test_fine_grained_subchunk_recovery.py -v
  ```
  - **结果**：**101 passed, 0 failed, 0 skipped**（耗时 `8.48s`）。
  - 新增并验证通过 4 项缺口 A/B 专项测试：
    - `test_gap_a_partial_issue_subset_rejected_and_reordered_complete_allowed`（2 选 1 子集均被拒且 0 Repair Worker 调用、SHA256 不变、无审计日志；乱序完整集合通过）
    - `test_gap_b_shard_replay_to_wrong_body_chunk_rejected`（`zh_body_01.md` 重放至含相同句子的 `body_0002` 被 Fail-Closed 拒绝）
    - `test_gap_b_body_report_replayed_to_captions_rejected`（`zh_body_01.md` 重放至含相同句子的 `caption_records` 被拒绝）
    - `test_gap_b_cross_article_and_cross_round_replay_rejected`（跨文章相同中文句子重放与跨轮次重放均被拒绝）
- **尚未覆盖的边界**：
  - 所有端到端与逐句修复测试均使用 `SimpleNamespace` / `monkeypatch` 模拟 `core.CLIENT`，未调用真实大模型或运行完整 `Run_WeChat_Drafts_Research.bat`；
  - 若调用者在没有任何 `review_shards/` 目录且没有任何 `translation_review_job.json` 的极简单元测试场景中直接调用 `_apply_sentence_level_review_repairs()`，此时目标绑定退化为资产类型（`zh_body` vs `zh_captions`）与显式 `body_NNNN` 前缀匹配。

---

## 4. 修改文件清单

- `scripts/worker_orchestrator.py`
- `tests/test_reviewer_authority_glossary_contract.py`
- `docs/reports/reviewer_authority_set_and_scope_fix_20261128.md`（本报告）
