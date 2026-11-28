# Reviewer 授权不可伪造与完整 Issue 绑定最终修复报告

- **日期**: 2026-11-28
- **分支**: `fix/reviewer-contract-authority-glossary-20261128`
- **基准提交**: `2a004f5bcbe38502a071d7dc3e1f3f351a642ebe`
- **结论**: **`PASS`**（不存在可通过普通函数调用伪造 Reviewer 授权、篡改 Issue 字段或省略有效报告来修改已有译文的路径）

---

## 1. 修复前实际绕过路径

在 `2a004f5` 之前，`_apply_sentence_level_review_repairs()`（`scripts/worker_orchestrator.py`）存在以下接口层薄弱点：
1. `review_report` 参数默认为 `None`，省略 `review_report` 时跳过报告校验；
2. `_reviewer_validated=True` 为普通内存字典字段，外部调用者可自行构造 `{"_reviewer_validated": True, ...}` 通过末尾写入守卫；
3. 传入 `review_report` 时仅比对 `(issue_id, action, current_zh)` 三个字段，未绑定 `location`、`original_en`、`reason`、`guidance`；
4. 先逐条遍历执行定位与 Repair Worker，若后续条目存在异常，前面的条目已产生 Repair Worker 副作用。

---

## 2. 修复后的完整授权调用链

1. `run_full_translation_worker()` 在 Round 1/2/3 获得 Reviewer `VALID_FAIL` 报告 `round_fail_report` 后，传入 `_apply_sentence_level_review_repairs(..., issues=..., review_report=round_fail_report)`。
2. `_apply_sentence_level_review_repairs()` 在函数最前端、任何上下文读取/Repair Worker/写盘之前执行：
   - **强制报告校验**：检查 `review_report` 为非空字符串并内部重新调用 `_validate_reviewer_report(review_report)`，要求 `status == "VALID_FAIL"` 且 `_vr["issues"]` 非空；否则直接抛出 `RuntimeError("[Authority Violation] ...")`。
   - **Canonical Issue 一对一绑定与防重放**：以全部 7 个字段 `(issue_id, action, location, original_en, current_zh, reason, guidance)` 构建 `canonical_by_key`，逐条验证 `issues` 中的每个元素必须精确命中且未重复消费，随后**仅采用 `canonical_by_key[_k]`（内部重新解析的 canonical dict）**进入后续定位与执行，彻底忽略调用者字典中的任意附加/篡改字段。
   - **全量预定位与跨目标绑定校验**：在启动任何 Repair Worker 之前，对全部 `authorized_issues` 完成跨 chunk ID（`body_NNNN`/`figure_captions_NNNN`）、跨资产（`zh_body` vs `zh_captions`）与句级精确 span 定位。
   - **执行与写盘**：仅对 `REPLACE` 启动 Repair Worker；`DELETE` 不调用 Repair Worker；写入前再次校验 `e["issue"]` 的 7 字段 key 属于 `canonical_by_key` 且 `action in {"REPLACE", "DELETE"}`，最后追加 `review_edit_audit.jsonl`。

---

## 3. `_reviewer_validated` 职责移除

- `_parse_reviewer_sentence_issues()` 已移除 `"_reviewer_validated": True` 标记（`scripts/worker_orchestrator.py:5074`）。
- `_apply_sentence_level_review_repairs()` 不再读取或信任任何 `_reviewer_validated` 布尔值，授权完全依赖函数内部对 `review_report` 的 `_validate_reviewer_report()` 实时重新解析结果。

---

## 4. `review_report` 缺失、无效与跨目标复用拒绝行为

- **缺失/空字符串/非 `VALID_FAIL`（`PASS`、`INVALID`、伪造 `"VALID_FAIL"` 文本）**：立即抛出 `RuntimeError("[Authority Violation] ...")`，Repair Worker 调用次数为 `0`，正文 SHA256 不变，不产生 `review_edit_audit.jsonl`。
- **跨目标/跨 chunk 复用**：`Location` 显式指向 `body_0001` 或 `zh_captions` 等不匹配目标时，预定位阶段直接拦截为 `unlocated_issues`，Repair Worker 调用次数为 `0`，目标分块 SHA256 不变，不产生审计记录。

---

## 5. 完整 Issue 字段绑定实现

`_issue_auth_key()` 精确绑定以下全部 7 个字段：
- `issue_id`
- `action`
- `location`
- `original_en`
- `current_zh`
- `reason`
- `guidance`

任何单字段篡改、重复提交同一 Issue、或附加报告中不存在的额外 Issue，均在启动任何 Repair Worker 前抛出 `RuntimeError("[Authority Violation] ...")` 或 `Duplicate submission`。

---

## 6. 授权校验与副作用顺序

所有授权校验（报告校验 -> 7 字段 canonical 一对一绑定 -> 跨目标与 span 预定位）均严格发生在 `core.CLIENT.start_worker()`（Repair Worker）、`base_snap` 快照写入、分块覆盖及 `review_edit_audit.jsonl` 写入**之前**。所有 A–F 失败场景均实测验证 `len(worker_calls) == 0`、文件 SHA256 不变且无审计日志生成。

---

## 7. 新增攻击测试与 9 个核心回归测试结果

执行命令：
```powershell
python -m pytest tests/test_translation_patch_and_scope_fixes.py tests/test_reviewer_authority_glossary_contract.py tests/test_provenance_gate.py tests/test_pdf_vision_fallback.py tests/test_dual_channel_ctx_upgrade.py tests/test_cross_run_reliability_fixes_20261125.py tests/test_session_contaminated_reuse_regression_20261125.py tests/test_structured_reviewer_gate.py tests/test_fine_grained_subchunk_recovery.py -v
```
- **实际结果**：**97 passed, 0 failed, 0 skipped**（耗时 `8.68s`）。
- 其中 `tests/test_reviewer_authority_glossary_contract.py` 新增并全部通过 A–J 授权攻击与正常行为测试：
  - A：`test_auth_attack_a_forged_boolean_without_report`
  - B：`test_auth_attack_b_invalid_or_fake_status_reports`（5 组参数化）
  - C：`test_auth_attack_c_tampering_any_of_seven_fields`（7 字段参数化）
  - D & E：`test_auth_attack_d_duplicate_issue_and_e_extra_issue_rejected`
  - F：`test_auth_attack_f_cross_target_or_cross_chunk_reuse_rejected`
  - G & H：`test_auth_g_valid_replace_and_h_valid_delete_behavior`
  - I & J：已通过 `test_mock_e2e_round1_to_round3_closure` 与上述全量副作用零触发断言。

---

## 8. 修改文件清单与 Git 状态

仅修改授权范围内的 3 个代码/测试文件并新增本独立报告：
- `scripts/worker_orchestrator.py`
- `tests/test_reviewer_authority_glossary_contract.py`
- `tests/test_translation_patch_and_scope_fixes.py`（仅在 `L238` 补传 `review_report=report`、`L415` 补传 `review_report=review_md`，未改任何逻辑或断言）
- `docs/reports/reviewer_authority_final_fix_20261128.md`（本报告）

分支与推送状态：见最终回复中的 Commit SHA 与 `origin/fix/reviewer-contract-authority-glossary-20261128` 推送确认。
