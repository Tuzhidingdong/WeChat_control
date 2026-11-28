# Reviewer 格式契约、正文修改权限与术语表文件读取最终定向验收报告

- **验收日期**: 2026-11-28
- **目标分支**: `fix/reviewer-contract-authority-glossary-20261128`
- **基线提交**: `79fa3cd232da2177a0a5e7e85a0300a50cacf28e`
- **前置修改报告**: `docs/reports/reviewer_and_glossary_contract_fix_20261128.md`

---

## A. 历史故障回归与检索证据

### 1. `task-1778`（`## Issue`）与 `task-1879`（无 `- ` 缩进字段）原始完整输出检索结果
已检索以下目录与文件：
- `data/literature_cache/`（含 `data/literature_cache/10_1038_s41467-026-79393-w/translation/`，共扫描 917 个近期文件）
- `logs/launcher/`
- `data/runtime/opencode/cli_jobs/`（扫描 431 个近期文件及全部近期 `result.json`）

**核查结论与原因**：
- `task-1778` 与 `task-1879` 的**完整**原始 Reviewer 响应文件未能从磁盘取回：
  - `data/literature_cache/10_1038_s41467-026-79393-w/translation/` 中的 `translation_review.md` 已被后续运行（`task-1879` 及 `task-1941`）覆盖或清除，当前 `translation_review_job.json` 仅保留 `task-1941` 的 `cli-3d29857fd2934c81a956eb4b9d8ceb9b`（`2026-11-28T17:06:28+08:00`）。
  - `data/runtime/opencode/cli_jobs/**/result.json` 中未命中 `## Issue` 或 `  **Location:**` 的 `TRANSLATION_STATUS: FAIL` 记录。
- **可核验的真实历史 Reviewer 故障产物**：在 `data/literature_cache/10_1021_acsnano_6c18349/translation/translation_review.round3_recovery_fail.md` 发现一份真实历史旧格式 Reviewer 输出（含 `### Issue 1 — ...` 及 `- **Exact source file and line/location:**` 等非规范字段）。
- **回归处理**：
  - 不将日志片段构造的样本冒充完整历史输出；
  - 对 `task-1778`（`## Issue 1`）与 `task-1879`（无 `- ` 缩进 `  **Location:**`）采用依据调查报告确认的结构片段进行补充回归测试（`test_reviewer_validator_accepts_canonical_pass_and_fail_and_rejects_malformed`），同时对真实落盘文件 `translation_review.round3_recovery_fail.md` 执行真实历史产物回归（`test_real_historical_acsnano_legacy_review_rejected_as_invalid`），均被严格判定为 `INVALID`。

---

## B. Reviewer 固定格式一致性验收

- **正式固定格式**：
  - 顶行唯一裁决：`TRANSLATION_STATUS: PASS` 或 `TRANSLATION_STATUS: FAIL`。
  - `PASS` 时严禁夹带 `### Issue` 或 `**ACTION:**` 块。
  - `FAIL` 时每条问题必须使用精确 `### Issue N` 标题，且包含全部 6 个带 `- ` 前缀的字段：`- **ACTION:**`（仅 `REPLACE` 或 `DELETE`）、`- **Location:**`、`- **Original English sentence:**`、`- **Current Chinese sentence:**`、`- **Concrete error and reason:**`、`- **Guidance:**`。
- **一致性检查**：
  - `_build_translation_review_prompt`（`scripts/worker_orchestrator.py`）已给出上述完整模板与红线。
  - `_validate_reviewer_report` 与 `_parse_reviewer_sentence_issues` 完全对齐该固定格式，不再放行任意 Markdown。
  - `run_full_translation_worker` 在 `INVALID` 时保存 `translation_review_invalid_r{R}_a{A}.md` 与 `translation_review_format_error_r{R}_a{A}.json`，不推进 `review_round`，调用 `_request_reviewer_format_reoutput` 要求按固定格式重新输出并复验；复验仍无效时显式失败，绝不视为 0 问题。
  - 第 3 轮全量执行 `REPLACE` 与 `DELETE` 并完成收口，不开启第 4 轮（`test_mock_e2e_round1_to_round3_closure`、`test_round3_executes_both_replace_and_delete_without_round4` 均通过）。

---

## C. 正文内容修改权限与写入入口盘点

### 1. 完整写入入口清单

| 写入入口 | 所处理的内容 | 是否修改已翻译正文 | 是否要求 Reviewer 授权 | 最终写入函数 / 授权依据 | 验收结果 |
|---|---|---|---|---|---|
| `_execute_translation_attempt` / `_translate_text_asset` 初始与块级修复 | 分块初次翻译结果与结构校验前块级重译 | 否（属于正式审核前的翻译生成阶段） | 否 | `_atomic_write_text`；正常翻译生成阶段 | 通过 |
| `_recover_chunk_fine_grained`（子块翻译/恢复/拼接） | 失败分块的子块恢复生成 | 否（属于翻译生成阶段，未过门禁前不进入最终通过态） | 否 | `_atomic_write_text`；正常翻译恢复生成 | 通过 |
| `_run_chunk_provenance_gate()` (`pg_res.modified`) | 溯源核验（数字/单位/实体） | **否（修复前会直写，修复后已禁止）** | **是（仅收集证据交 Reviewer）** | 修复前 `_atomic_write_text(out_path, pg_res.final_translated_text)` 已删除；现仅写入 `rec["provenance_gate"]` (`evidence_only=True`, `body_mutated_by_program=False`) | **通过** |
| `_adjudicate_and_filter_pdf_tail_pollution()` | PDF 页尾/噪声跨度核验 | 否（仅 `evidence_only=True`） | 是（仅向 Reviewer 提供证据） | 不写正文，仅输出证据供 `_collect_translation_anomalies_evidence` | 通过 |
| `_collect_translation_anomalies_evidence()` | DOI / 占位符 / 编辑说明 / 尾注异常扫描 | 否 | 是（仅向 Reviewer 提供证据） | 仅拼装文本报告送入 Reviewer Prompt | 通过 |
| `_apply_sentence_level_review_repairs()` | 逐句 `REPLACE`（Repair Worker）与 `DELETE`（程序精确删句） | **是（修改已翻译正文与图注分块）** | **是（唯一授权修改入口）** | `_atomic_write_text(chunk_paths[cid], updated)`；本次验收进一步加固：强制校验 `review_report` 为 `VALID_FAIL` 且每条 issue 必须带有 `_reviewer_validated=True`、`issue_id` 与 `action in {"REPLACE", "DELETE"}`，并写入 `review_edit_audit.jsonl` | **通过** |
| `run_full_translation_worker()` 分块拼装 | 将各分块合并为 `full_translation.md` 与 `figure_captions_zh.md` | 否（只做无损序列化拼装） | 否（前置各分块已受 Reviewer 约束） | `_atomic_write_text`；序列化归档 | 通过 |

### 2. `pg_res.modified` 修复前后区别与无授权拒绝证据
- **修复前**：`_run_chunk_provenance_gate()` 在 `pg_res.modified=True` 时直接覆盖 `out_path`，导致 `test_orchestrator_cache_reuse_and_context_propagation_with_modify` 中 `"35%"` 被未经 Reviewer 裁决地改写为 `"32%"`。
- **修复后**：`_run_chunk_provenance_gate()` 保持原分块内容不变，仅记录 `evidence_only=True`、`body_mutated_by_program=False` 与 `needs_spot_check=True`（已在 `tests/test_provenance_gate.py` 与 `tests/test_reviewer_authority_glossary_contract.py` 验证）。
- **无有效 Reviewer 授权拒绝修改**：本次验收补充加固 `_apply_sentence_level_review_repairs`：除校验 `review_report` 为 `VALID_FAIL` 与 `_reviewer_validated=True` 外，当传入 `review_report` 时进一步逐条核对 `(issue_id, action, current_zh)` 必须精确匹配 `_vr["issues"]`；新增 `test_arbitrary_unvalidated_issue_id_rejected_without_mutating_chunk` 与 `test_mismatched_issue_against_review_report_rejected`，验证伪造或跨报告不匹配的 issue 均触发 `RuntimeError("[Authority Violation] ...")` 且分块文件零改动。

---

## D. 术语表本地文件路径读取与 Worker 权限验收

### 1. 全 Prompt 入口清单
所有翻译与审核 Prompt 均通过 `_require_context_brief(..., translation_dir=translation_dir, ...)` -> `render_context_brief(..., glossary_file_path=...)` 仅注入 `translation_context.json` 绝对路径与读取指令，**0 词条内容注入**：
1. 整块初译：`_translate_text_asset` -> `_build_initial_translation_prompt`
2. 子块初译：`_recover_chunk_fine_grained` -> `_build_initial_translation_prompt`
3. 整块修复：`_translate_text_asset` -> `_build_repair_translation_prompt`
4. 子块修复：`_recover_chunk_fine_grained` -> `_build_repair_translation_prompt`
5. 拼接精修：`_recover_chunk_fine_grained` (post-merge) -> `_build_repair_translation_prompt`
6. PDF 视觉恢复：`_recover_chunk_fine_grained` -> `recover_subchunk_via_pdf_vision` -> `_build_vision_prompt`
7. 单句 Repair Worker：`_apply_sentence_level_review_repairs` -> `_build_sentence_repair_prompt`
8. Reviewer：`run_full_translation_worker` -> `_build_translation_review_prompt`

### 2. 各角色 Agent 权限与工作目录核验
- **Translator / Repair Worker**（`role="translator"` -> `.opencode/agents/wechat-translator.md`）：
  - `cwd=project_root`（`scripts/opencode_cli_runner.py`）；
  - 权限规则保持默认 `* -> deny` 与 `external_directory -> deny`，仅放行 `read` 对 `**/translation_context.json` 与 `translation_context.json`，并由 `_EXPECTED_TRANSLATOR_RULES` 与 `_validate_worker_agent` 强校验。
- **PDF 视觉恢复 Worker**（`scripts/pdf_vision_fallback.py` `invoke_vision_model()`）：
  - 验收发现此前 `invoke_vision_model()` 未传 `--agent` 且将 `OPENCODE_CONFIG_CONTENT` 硬编码为全工具 `deny`，已最小定向修复为校验并传入 `--agent wechat-translator`，且 `OPENCODE_CONFIG_CONTENT` 仅放行 `read` 对 `**/translation_context.json` 与 `translation_context.json`（保留 `* -> deny` 与 `external_directory -> deny`），并由 `test_invoke_vision_model_allows_glossary_read_and_uses_translator_agent` 验证。
- **Reviewer Worker**（`role="reviewer"` -> `.opencode/agents/wechat-worker.md`）：
  - `cwd=project_root`；
  - 权限规则允许 `read *`（排除 `config/accounts.json`、`data/runtime/**`、`.git/**`、`.env*` 等敏感路径），因此可直接读取 `data/literature_cache/**/translation_context.json`，且 `external_directory` 保持 `deny`。
- **Fail-Closed 行为**：当 `context_translation_enabled=True` 且 `translation_context.json` 缺失、损坏或缺少 `paper_meta` 时，`_require_context_brief` 立即抛出 `RuntimeError` 阻断，不静默回退（`test_require_context_brief_fail_closed_on_missing_or_corrupt` 通过）。

---

## E. 测试命令与结果明细

### 1. 本次修改直接覆盖的核心回归与契约套件（全部通过）
```powershell
python -m pytest tests/test_translation_patch_and_scope_fixes.py tests/test_reviewer_authority_glossary_contract.py tests/test_provenance_gate.py tests/test_pdf_vision_fallback.py tests/test_dual_channel_ctx_upgrade.py tests/test_cross_run_reliability_fixes_20261125.py tests/test_session_contaminated_reuse_regression_20261125.py tests/test_structured_reviewer_gate.py tests/test_fine_grained_subchunk_recovery.py -v
```
- **结果**：**81 passed, 0 failed, 0 skipped**（耗时 `8.26s`）。
  - `test_translation_patch_and_scope_fixes.py`: 17 passed
  - `test_reviewer_authority_glossary_contract.py`: 11 passed（含 `test_arbitrary_unvalidated_issue_id_rejected_without_mutating_chunk`、`test_real_historical_acsnano_legacy_review_rejected_as_invalid`、`test_mismatched_issue_against_review_report_rejected` 与 `test_invoke_vision_model_allows_glossary_read_and_uses_translator_agent`）
  - `test_pdf_vision_fallback.py`: 4 passed
  - `test_provenance_gate.py` + `test_dual_channel_ctx_upgrade.py` + `test_cross_run_reliability_fixes_20261125.py` + `test_session_contaminated_reuse_regression_20261125.py` + `test_structured_reviewer_gate.py` + `test_fine_grained_subchunk_recovery.py`: 49 passed

### 2. 其余关联模块测试对照说明（基线已有无关故障）
- `python -m pytest tests/test_opencode_cli_runner.py tests/test_review_repair_loop.py --tb=short -q`：
  - 当前分支结果：11 failed, 25 passed（`test_opencode_cli_runner.py` 9 项因本地动态免费池已不含测试硬编码的 `kimi-k3`；`test_review_repair_loop.py` 2 项为文章级 `orchestrate_daily_bundle` 旧测试）。
  - **父提交对照证据**（在独立 detached worktree `953f84d6bcf0a7fbd1f9cc42f309c313e251fbc7` 上运行同一命令）：**11 failed, 25 passed**，失败用例与报错完全一致，确认均非本次修改引入。
- `tests/test_translation_context.py`：仓库中不存在该文件名（已确认 `translation_context.py` 的测试分布于 `test_dual_channel_ctx_upgrade.py`、`test_cross_run_reliability_fixes_20261125.py`、`test_session_contaminated_reuse_regression_20261125.py`、`test_translation_patch_and_scope_fixes.py`、`test_reviewer_authority_glossary_contract.py`）。

---

## F. Git 交付状态

- **仓库地址**: `https://github.com/Tuzhidingdong/WeChat_control.git`
- **分支**: `fix/reviewer-contract-authority-glossary-20261128`
- **提交历史**: 基线 `79fa3cd232da2177a0a5e7e85a0300a50cacf28e` + 本次验收加固提交（详见最终输出 Commit SHA）
- **推送与工作区状态**: 已尝试推送至 `origin/fix/reviewer-contract-authority-glossary-20261128`（详见最终回复中的实际推送结果与工作区说明）。
