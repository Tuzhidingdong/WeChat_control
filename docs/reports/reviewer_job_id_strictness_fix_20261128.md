# Reviewer Job `job_id` 严格非空字符串校验补充报告

- **日期**: 2026-11-28
- **分支**: `fix/reviewer-contract-authority-glossary-20261128`
- **基准提交**: `b61e48df9f9db800a98ac5577464429e9baceebf`

---

## 1. 修改内容

在 `scripts/worker_orchestrator.py` `_apply_sentence_level_review_repairs()` 的 `translation_review_job.json` 校验中新增显式类型与非空字符串校验：
```python
if not isinstance(_rjob["job_id"], str) or not _rjob["job_id"].strip():
    raise RuntimeError(
        f"[Authority Violation] translation_review_job.json field 'job_id' must be a non-empty string, got {type(_rjob['job_id']).__name__}."
    )
```

---

## 2. 新增测试与核心回归验证

在 `tests/test_reviewer_authority_glossary_contract.py` 新增：
- `test_job_fail_closed_invalid_job_id_types`（参数化覆盖 `123`、`{"id": "j1"}`、`["j1"]`、`""`、`"   "`，均验证 `RuntimeError("[Authority Violation] ...")`、Repair Worker 调用次数为 `0`、正文 SHA256 不变且无 `review_edit_audit.jsonl`）
- `test_job_fail_closed_valid_nonempty_job_id_passes`（验证合法非空字符串 `"job-valid-1"` 正常通过）

执行命令：
```powershell
python -m pytest tests/test_translation_patch_and_scope_fixes.py tests/test_reviewer_authority_glossary_contract.py tests/test_provenance_gate.py tests/test_pdf_vision_fallback.py tests/test_dual_channel_ctx_upgrade.py tests/test_cross_run_reliability_fixes_20261125.py tests/test_session_contaminated_reuse_regression_20261125.py tests/test_structured_reviewer_gate.py tests/test_fine_grained_subchunk_recovery.py -v
```
- **实际结果**：**115 passed, 0 failed, 0 skipped**（耗时 `8.92s`）。

---

## 3. 修改文件清单

- `scripts/worker_orchestrator.py`
- `tests/test_reviewer_authority_glossary_contract.py`
- `docs/reports/reviewer_job_id_strictness_fix_20261128.md`（本报告）
