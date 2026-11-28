# Reviewer 授权补齐：Job 元数据 Fail-Closed 修复报告

- **日期**: 2026-11-28
- **分支**: `fix/reviewer-contract-authority-glossary-20261128`
- **基准提交**: `f179a89a857e76372bd5ae3e2b1d5eb136fac191`

---

## 1. Fail-Closed 校验实现（源码验证）

在 `scripts/worker_orchestrator.py` `_apply_sentence_level_review_repairs()` 中已移除所有可选/跳过路径，强制执行：
1. `expected_review_signature`（非空字符串）与 `expected_review_round`（非负整数且非布尔值）必须显式传入，省略即拒绝。
2. `translation_dir / "translation_review_job.json"` 必须存在、可读且为有效 JSON 字典。
3. 必须完整包含全部 6 个非空必需字段：
   - `state == "completed"`
   - `translation_dir`（精确等于当前 `Path(translation_dir).resolve()`）
   - `report_sha256`（精确等于当前 `review_report` 的 SHA256）
   - `input_signature`（精确等于 `expected_review_signature`）
   - `review_round`（精确等于 `expected_review_round`）
   - `job_id`（非空字符串）
4. 所有校验均在启动任何 Repair Worker 与写入任何文件/快照/审计日志之前完成。

---

## 2. 首次测试失败与解决说明

- **首次运行结果**（`f179a89` 之前）：`1 failed, 100 passed in 8.61s`（`test_gap_b_shard_replay_to_wrong_body_chunk_rejected` 因 `else` 分支单行交集兜底误放行 `body_0002`），改为 `eligible_cids = set()` 后解决（`101 passed`）。
- **本轮首次运行结果**：`2 failed, 107 passed, 5 warnings in 9.01s`（退出码 `1`）：
  1. `test_auth_attack_f_cross_target_or_cross_chunk_reuse_rejected`：因该测试原本在无 `translation_review_job.json` 和无 `expected_review_signature` 下直接调用 `_apply_sentence_level_review_repairs()`，触发了新加的 Fail-Closed 守卫 `Missing or empty expected_review_signature`。
  2. `test_gap_b_cross_article_and_cross_round_replay_rejected`：因测试内构造的 `dir_b / "translation_review_job.json"` 缺少第 6 个必需字段 `job_id`，在到达 `round mismatch` 之前先触发了 `missing required field 'job_id'`。
- **解决方式**：为 `test_auth_attack_f` 补充有效的 `translation_review_job.json` 与 `expected_*` 参数，为 `test_gap_b_cross_article_and_cross_round_replay_rejected` 补充 `"job_id": "rev-b-r2"` 后重跑，全部通过。

---

## 3. 最终测试结果

执行命令：
```powershell
python -m pytest tests/test_translation_patch_and_scope_fixes.py tests/test_reviewer_authority_glossary_contract.py tests/test_provenance_gate.py tests/test_pdf_vision_fallback.py tests/test_dual_channel_ctx_upgrade.py tests/test_cross_run_reliability_fixes_20261125.py tests/test_session_contaminated_reuse_regression_20261125.py tests/test_structured_reviewer_gate.py tests/test_fine_grained_subchunk_recovery.py -v
```
- **实际结果**：**109 passed, 0 failed, 0 skipped**（耗时 `8.34s`）。
- 新增 Fail-Closed Job 专项测试全部通过：
  - `test_job_fail_closed_missing_file_and_missing_expected_params`
  - `test_job_fail_closed_missing_each_required_field`（6 字段参数化）
  - `test_job_fail_closed_state_mismatches_and_cross_article_job_copy`（含跨文章复制 `translation_review_job.json` 攻击验证及有效 Job 正常通过验证）
- 所有拒绝场景均验证 Repair Worker 调用次数为 `0`、正文 SHA256 不变且无 `review_edit_audit.jsonl`。

---

## 4. 实际修改文件

- `scripts/worker_orchestrator.py`
- `tests/test_reviewer_authority_glossary_contract.py`
- `tests/test_translation_patch_and_scope_fixes.py`（仅在授权的两处补充 `translation_review_job.json` fixture 与 `expected_review_signature` / `expected_review_round` 参数）
- `docs/reports/reviewer_job_fail_closed_fix_20261128.md`（本报告）
