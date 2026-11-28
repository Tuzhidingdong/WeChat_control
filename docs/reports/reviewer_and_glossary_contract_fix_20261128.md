# Reviewer 格式契约、正文修改权限与术语表文件读取修复报告

- **日期**: 2026-11-28
- **分支**: `fix/reviewer-contract-authority-glossary-20261128`
- **基准调查报告**: `docs/reports/research_pipeline_termination_root_cause_20261128.md`

---

## 1. 修复范围与边界说明

本次严格限定修复以下三项已定位的架构缺陷，未修改 Worker 网络重试/模型切换机制，未修改跨日 Controller/Pipeline 恢复逻辑，未运行 `Run_WeChat_Drafts_Research.bat` 或真实大模型：

1. **Reviewer 固定输出格式与解析器统一 + 无效输出重排/显式失败**
2. **严格的内容修改权限收口（严禁程序绕过 Reviewer 改写正文）**
3. **术语表全链路本地文件路径读取（严禁将术语表内容注入 Prompt）**

---

## 2. 问题一：Reviewer 固定格式契约与异常输出闭环

### 根因
- `_build_translation_review_prompt()`（`scripts/worker_orchestrator.py`）此前未给出 `### Issue N` 标题模板与强制格式红线，导致 `task-1778`（`## Issue 1`）与 `task-1879`（缺 `- ` 缩进字段 `  **Location:**`）偏离格式。
- `run_full_translation_worker()` 仅检查 `TRANSLATION_STATUS`，在 `FAIL` 解析出 0 条 issue 时直接 `break` 导致失败，未区分“有效 FAIL”与“格式不合规”。

### 修改内容
- **Prompt 规范化**（`scripts/worker_orchestrator.py` `_build_translation_review_prompt`）：明确强制 `TRANSLATION_STATUS: PASS` / `TRANSLATION_STATUS: FAIL`、严格 `### Issue N` 标题、全 6 个 `- **Field:**` 列表字段以及 `ACTION` 仅允许 `REPLACE` / `DELETE`。
- **严格校验器与解析器统一**（`scripts/worker_orchestrator.py` `_validate_reviewer_report`、` _parse_reviewer_sentence_issues`）：
  - 区分三类结果：`VALID_PASS`、`VALID_FAIL`、`INVALID`。
  - 拒绝非 `### Issue N` 标题（如 `## Issue 1`）、缺少 `- ` 前缀字段（如 `  **Location:**`）、缺失/空字段、截断或 `PASS` 夹带 Issue 块，不再把非规范 Markdown 当作有效结果。
- **格式异常重输出与显式失败**（`scripts/worker_orchestrator.py` `_build_reviewer_format_reoutput_prompt`、`_request_reviewer_format_reoutput`、`run_full_translation_worker`）：
  - 若 `state == "completed"` 但 `val_res["status"] == "INVALID"`，保存原始输出 `translation_review_invalid_r{R}_a{A}.md` 与诊断 `translation_review_format_error_r{R}_a{A}.json`，不推进 `review_round`，向 Reviewer 请求按固定格式重新输出并复验；
  - 若复验仍无效，记录 `translation_review_format_invalid` 并显式报错失败，绝不将解析失败当成 0 条问题推进。
  - 保留第 1–3 轮闭环修复与第 3 轮全量执行 `REPLACE`/`DELETE` 后直接收口（不开启第 4 轮）。

---

## 3. 问题二：严格的内容修改权限收口

### 根因
- `_translate_text_asset()` 内的 `_run_chunk_provenance_gate()`（`scripts/worker_orchestrator.py`）在 `pg_res.modified` 为 `True` 时直接调用 `_atomic_write_text(out_path, pg_res.final_translated_text)` 覆盖译文分块，绕过了 Reviewer 裁决。

### 修改内容
- **消除溯源门禁直写正文**（`scripts/worker_orchestrator.py` `_run_chunk_provenance_gate`）：移除 `if pg_res.modified:` 写盘逻辑；改为只记录 `rec["provenance_gate"]`（含 `evidence_only=True`、`body_mutated_by_program=False`）与 `needs_spot_check=True`，交由 Reviewer 裁决 `REPLACE` 或 `DELETE`。
- **核验与审计链**（`scripts/worker_orchestrator.py` `_apply_sentence_level_review_repairs`）：
  - 对所有经由逐句修复落盘的修改强制校验 `issue_id` 与 `action in {"REPLACE", "DELETE"}` 授权；
  - 每次修改追加写入 `translation_dir/review_edit_audit.jsonl`，记录 `timestamp`、`chunk_id`、`issue_id`、`action`、`location`、`current_zh`、`replacement`、`repair_model`、`repair_job_id`、`pre_sha256`、`post_sha256`、`authorized_by="reviewer"`。
  - 已核验 `_adjudicate_and_filter_pdf_tail_pollution` 仅存在 `evidence_only=True` 调用路径。

---

## 4. 问题三：术语表本地文件路径化与 Worker 权限打通

### 根因
- `scripts/translation_context.py` 的 `render_context_brief()` 将 `glossary[:28]` 与 `pending_review` 冲突条目直接拼接进 Prompt；
- `.opencode/agents/wechat-translator.md` 与 `scripts/opencode_cli_runner.py`（`_EXPECTED_TRANSLATOR_RULES`）此前全量禁用 `read` 工具，导致 Translator Worker 无法读取本地 `translation_context.json`。

### 修改内容
- **全 Prompt 去除术语注入，仅提供本地文件路径**（`scripts/translation_context.py` `render_context_brief`、`scripts/worker_orchestrator.py` `_require_context_brief` 及 `_translate_text_asset` 初始翻译调用点）：
  - 删除 `glossary[:28]` 与 `pending_review` 词条拼接逻辑；
  - 改为仅输出简短读取指令与 `translation_context.json` 的本地绝对路径；
  - 当 `context_translation_enabled=True` 且 `translation_context.json` 缺失、不可读或缺少 `paper_meta` 时，Fail-Closed 抛出 `RuntimeError`。
  - 覆盖全部入口：初始分块翻译、分块修复、细粒度子块初始/修复/合并后修复、PDF 视觉恢复、逐句修复、Reviewer 审核。
- **OpenCode Translator 权限最小化放行**（`.opencode/agents/wechat-translator.md`、`scripts/opencode_cli_runner.py`）：
  - 在保持默认全禁与 `external_directory: deny` 的前提下，仅放行 `read` 对 `**/translation_context.json` 和 `translation_context.json` 的只读权限，并同步更新 `_EXPECTED_TRANSLATOR_RULES`。

---

## 5. 修改文件清单

- `scripts/worker_orchestrator.py`
- `scripts/translation_context.py`
- `scripts/opencode_cli_runner.py`
- `.opencode/agents/wechat-translator.md`
- `tests/test_translation_patch_and_scope_fixes.py`
- `tests/test_reviewer_authority_glossary_contract.py`（新增）
- `docs/reports/reviewer_and_glossary_contract_fix_20261128.md`（本报告）

---

## 6. 回归与 Mock 端到端测试验证

执行命令：
```powershell
python -m pytest tests/test_translation_patch_and_scope_fixes.py tests/test_reviewer_authority_glossary_contract.py -v
```

实际结果：
- **24 passed, 0 failed, 0 skipped**（耗时 `2.38s`）。
- 覆盖验证：
  - A 组：标准 `PASS`/`FAIL` 校验、`task-1778`（`## Issue`）与 `task-1879`（缺 `- ` 字段）格式拒收、截断输出拒收、无效格式保存原始件并触发重输出后通过、持续无效格式显式失败；
  - B 组：`_run_chunk_provenance_gate` 在 `modified=True` 时绝不改写分块文件且记录 `evidence_only=True`、逐句修复写入 `review_edit_audit.jsonl`；
  - C 组：含哨兵词条的 `translation_context.json` 在全部 5 类 Prompt（初始/修复/逐句修复/视觉/Reviewer）中仅出现绝对路径、绝不出现哨兵词条，且 `wechat-translator.md` / `wechat-worker.md` 通过 `_validate_worker_agent` 校验；
  - D 组：Mock E2E 完整验证 Round 1 -> Round 2 -> Round 3 闭环执行，无 Round 4。

---

## 7. 后续建议

本分支已具备完整单元测试与 Mock 端到端回归覆盖，可在用户确认后进行真实 Research 单跑验收。
