# 运行时真实调用链与关键实现说明

本文档基于 `E:\Agent\WeChat` 当前工作区实际运行代码快照编写，追踪从 `Run_WeChat_Drafts.bat` 入口到翻译失败、Job 持久化及恢复的真实调用关系。

---

## 0. 入口到翻译主链路的完整调用关系

1. `Run_WeChat_Drafts.bat` (L34) → `powershell.exe -File scripts\Run_WeChat_Drafts.ps1 -Mode manual`
2. `scripts/Run_WeChat_Drafts.ps1` (L78) → `D:\Anaconda\python.exe -X utf8 scripts\windows_launcher.py --mode manual`
3. `scripts/windows_launcher.py` → 启动 `scripts/run_autonomous.py`（先 `--preflight-only` 后正式运行）
4. `scripts/run_autonomous.py` → 依次调度 `guoke_lowcarbon` 与 `research_subscription` 的 `scripts/run_daily_draft.py`
5. `scripts/run_daily_draft.py` → 调用 `scripts/worker_orchestrator.py` 执行论文全文分段翻译与校验
6. `scripts/worker_orchestrator.py` → 调用 `scripts/opencode_cli_runner.py` 执行 OpenCode CLI 子进程，并调用 `scripts/translation_validator.py` 校验译文

---

## 1. 实际运行的 `translation_validator.py` 绝对路径

- **绝对路径**：`E:\Agent\WeChat\scripts\translation_validator.py`
- **入口函数**：`validate_translation_chunk(source_text: str, translated_text: str, ...)`（L418）
- **调用方**：`scripts/worker_orchestrator.py` 中的 `_execute_translation_attempt`

---

## 2. 数字上下文分类之后，哪些条件真正决定 `NUMERIC_MISMATCH`？

- **文件**：`scripts/translation_validator.py`
- **函数**：`validate_translation_chunk`（L418-L715）
- **判定逻辑**：
  1. 对原文与译文分别提取数字 token 并做上下文分类（`prose_number`、`identifier_or_ref`、`scientific_value`）。
  2. 优先级判定（L685-L705）：
     - 若 `doi_mismatches` 非空 → `DOI_MISMATCH`（L685-687）
     - 若 `pct_mismatches` 非空 → `PERCENTAGE_MISMATCH`（L691-692）
     - 若 `missing_numbers` 或 `extra_numbers` 非空（扣除允许的月份/格式换算后）→ `NUMERIC_MISMATCH`（L700-701）
  3. **现场对应**：`guoke_lowcarbon` 的 `body_0001_5df4e8d362` 中，译文将 `1,2-bis(borinium)` 译为 `1,2-双(硼鎓)` 后被提取出额外 `prose_number` / `identifier_or_ref`（`'1': 1, '2': 2` 等），触发 `NUMERIC_MISMATCH`。

---

## 3. DOI 正则是否可能把 PDF 文件路径或引用文本误认为 DOI？

- **文件**：`scripts/translation_validator.py`
- **函数**：`_extract_dois_with_wrap_variants`（L235）、`_extract_dois`（L254），在 `validate_translation_chunk`（L436-462）中被调用。
- **现场证据**：`guoke_lowcarbon` `attempt_03_initial_longcat-2.5-free.validation.json` 中，`doi_mismatches.extra` 出现 `['10.1021/jacs.6c17635/69179937/jacs.6c17635.pdf，由univ']`。说明 DOI 正则在遇到紧邻 `/69179937/jacs.6c17635.pdf，由univ` 的非空白字符串时，未在标准 DOI 边界截断，将后续路径及中文字符一并纳入 DOI token，导致 `DOI_MISMATCH`。

---

## 4. 百分比验证是否严格保留正负号？

- **文件**：`scripts/translation_validator.py`
- **函数**：`validate_translation_chunk`（L418，百分比校验分支 L691-692）
- **现场证据**：`research_subscription` 的 `body_0002_2af61a0a1a` 在 `attempt_06_repair_beam-free.validation.json` 中报 `PERCENTAGE_MISMATCH`：`missing={'1%': 1}, extra={'-1%': 1}`。原文第 2 页存在 `beyond -1%, the ...`，第 3 页存在 `1% compressive strain`。校验器将 `-1%` 与 `1%` 视为不同百分比 token，当原文或译文提取对负号归属不一致时即触发 `PERCENTAGE_MISMATCH`。

---

## 5. 一个 chunk 失败后，Worker 的 attempt、repair 和 fallback 如何执行？

- **文件**：`scripts/worker_orchestrator.py`
- **函数**：`_execute_translation_attempt`
- **行为**：
  1. 按路由表顺序（`iceman-contributor-free` → `beam-free` → `longcat-2.5-free`）执行 `initial` 翻译。
  2. 每次完成后调用 `validate_translation_chunk`。若失败，记录 `attempt_XX_<kind>_<model>.validation.json` 与 `.zh.md` 到 `diagnostics/<chunk_id>/`，并根据错误类型决定 `next_action`（`escalate_next_model` 或 `targeted_repair`）。
  3. 所有授权模型耗尽后抛出 `RuntimeError`（如 `guoke_lowcarbon` 的 `recovery_attempts=4, repairs_attempted=1`）。

---

## 6. 一个仍未完成的 Job 如何持久化？

- **文件**：`scripts/opencode_cli_runner.py` & `scripts/run_autonomous.py`
- **关键位置**：
  - `opencode_cli_runner.py` L996 生成 `cli-<uuid>` Job ID。
  - 超时或异常时在 `opencode_cli_runner.py` L1185/1219/1227/1351/1361 将状态标记为 `outcome_unknown`。
  - `worker_orchestrator.py` L1154 检测到非终态 Job 时抛出保护性 `RuntimeError`，阻止重复派发，并将 `job_id`、`session_id`、`state="outcome_unknown"` 写入 `sections/chunks_manifest.json`。
  - `run_autonomous.py` L1118 将未终结 Job 追加到 `worker_jobs.jsonl`。

---

## 7. 下一次生产运行如何发现并恢复这个 Job？

- **文件**：`scripts/run_daily_draft.py`（L563 `resume_run`、L580-581 `resolve_run_dir`、L1353）与 `scripts/run_autonomous.py`（L1540 `resume_run=pipeline_id`）。
- **行为**：恢复运行时读取 `sections/chunks_manifest.json` 中已持久化的 `job_id` 与 `session_id`，对非终态（`starting`/`running`/`outcome_unknown`）Job 执行 reattach/状态查询，而不是重新创建新 Job。

---

## 8. Pipeline 和 Controller 如何从 `NEEDS_RECOVERY` 继续？

- **Controller**：`scripts/run_autonomous.py` 在账号异常时将 `controller_manifest.json` 中对应账号状态置为 `RECOVERY_REQUIRED`（L1593/1613），整体返回 `NEEDS_RECOVERY`（L1407，退出码 `2`）。
- **单账号 Pipeline**：`scripts/run_daily_draft.py` 写入 `run_state.json`（`RECOVERY_REQUIRED`，L891），保留已完成的 chunk（如 `research_subscription` 的 `body_0001_221a4fbbc2` 已 `complete` 且有 `ARTIFACT_READY_CONFIRMED`），下次通过 `--resume-run <run_id>` 仅恢复未完成阶段。

---

## 9. 哪些环节实际有代码连接，哪些存在断层？

- **已实际连接**：
  - `Run_WeChat_Drafts.bat` → `Run_WeChat_Drafts.ps1` → `windows_launcher.py` → `run_autonomous.py` → `run_daily_draft.py` → `worker_orchestrator.py` → `opencode_cli_runner.py` / `translation_validator.py`。
  - 非终态 Job 防重复派发保护（`worker_orchestrator.py:1154`）与 `worker_jobs.jsonl` 持久化已真实生效。
- **本次暴露的断层/阻塞点**：
  - `translation_validator.py` 的 DOI/数字/百分比正则对 PDF 页眉路径、化学命名编号（`1,2-`）及负号百分比（`-1%`）过于敏感，导致所有免费模型在 `initial`/`repair` 阶段被反复拦截直至配额/重试耗尽。
