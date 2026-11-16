# WeChat_control — 本地实际运行版本与故障上下文同步报告

- **生成时间**：`2026-11-16T12:21:50+08:00`
- **工作区根目录**：`E:\Agent\WeChat`
- **任务性质**：只读信息采集与上下文同步（未修改任何代码、配置、缓存或 Git 状态；未启动任何 OpenCode Worker）。

---

## 1. 实际运行环境和入口

- **Python 解释器**：`D:\Anaconda\python.exe`（`Python 3.12.4`，Windows 10 `10.0.19044-SP0`）
- **OpenCode CLI**：`C:\Users\Administrator\AppData\Roaming\npm\opencode.cmd`（`opencode v2.2.6`，Provider：`opencode-go`，Agent ID：`wechat-worker`，Policy SHA256：`5aa55a4befaadae69f95ecc716d5f1c57e7a17b6fc929857729fe1cd2b86a75d`）
- **Playwright / Edge**：`playwright 1.64.1` / `msedge 156.0.4314.58`（`headless_persistent_profile`）
- **BAT 真实入口及调用链**：
  1. `E:\Agent\WeChat\Run_WeChat_Drafts.bat`（设置 `MODE=manual` 及并发/限流环境变量）
  2. `powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File E:\Agent\WeChat\scripts\Run_WeChat_Drafts.ps1 -Mode manual`
  3. 读取 `config\windows_runtime.json`，调用 `D:\Anaconda\python.exe -X utf8 E:\Agent\WeChat\scripts\windows_launcher.py --mode manual`
  4. `windows_launcher.py` 调度 `E:\Agent\WeChat\scripts\run_autonomous.py`（日志中可见先执行 `--preflight-only`，通过后进入双账号正式运行）。

---

## 2. 本地项目版本和 Git 状态

- **当前分支**：`feat/standalone-opencode-cli-launcher-20261113`
- **当前 HEAD**：`953f84d6bcf0a7fbd1f9cc42f309c313e251fbc7`（`feat: add UCAS WebVPN heartbeat service and fix 01:00 BAT scheduler`）
- **Remote**：`origin https://github.com/Tuzhidingdong/WeChat_control.git`
- **与远端分支关系**：
  - `HEAD` vs `origin/main`：本地领先 **459** 个提交，远端无本地没有的提交（`459 0`；109 个文件差异，+26248 / -1652 行）。
  - `HEAD` vs `origin/feat/standalone-opencode-cli-launcher-20261113`：完全同步（`0 0`），无未推送提交。
- **本地未提交修改（6 个）**：
  - `M Run_WeChat_Drafts.bat`
  - `M config/topics_taxonomy.json`
  - `M scripts/literature_harvester.py`
  - `M scripts/native_collection_assigner.py`
  - `M scripts/run_autonomous.py`
  - `M scripts/windows_launcher.py`
- **本地未跟踪文件（4 个）**：
  - `?? scripts/run_wechat_drafts_hidden.vbs`
  - `?? tests/test_collection_preflight_and_tail_link.py`
  - `?? tests/test_webvpn_heartbeat_integration.py`
  - `?? tests/test_worker_recovery_and_run_id_isolation.py`

---

## 3. 实际执行代码调用链

`Run_WeChat_Drafts.bat` → `scripts/Run_WeChat_Drafts.ps1` → `scripts/windows_launcher.py` → `scripts/run_autonomous.py`（Controller）→ `scripts/run_daily_draft.py`（单账号 Pipeline）→ `scripts/worker_orchestrator.py`（翻译分块/调度/修复）→ `scripts/opencode_cli_runner.py`（OpenCode CLI 子进程执行与 Job 持久化）+ `scripts/translation_validator.py`（翻译结果确定性校验）。

---

## 4. 两个账号的失败现场（Controller Run `20261116T114213-3bffe7d0`）

- **运行时间**：`2026-11-16T11:41:52+08:00` 至 `2026-11-16T12:01:53+08:00`
- **Controller 状态**：`NEEDS_RECOVERY`（退出码 `2`）
- **Launcher 日志**：`E:\Agent\WeChat\logs\launcher\20261116T114152-20248.log`
- **错误汇总**：`E:\Agent\WeChat\logs\launcher\latest_error.txt`
- **Controller 目录**：`E:\Agent\WeChat\data\autonomous_runs\2026-11-16\20261116T114213-3bffe7d0\`（含 `controller_manifest.json`、`events.jsonl`、`final_report.json`、`preflight.json`、`worker_jobs.jsonl`）

### 账号一：`guoke_lowcarbon`（国科低碳视界）
- **Pipeline Run ID**：`20261116T114213-47ae03ee`（`data/daily_runs/2026-11-16/guoke_lowcarbon/20261116T114213-47ae03ee/`）
- **论文 DOI**：`10.1021/jacs.6c17635`
- **PDF 解构**：`pdf_sha256=30b0f92af22445cb1a4146a84b6a4bc328c4796fcf9ad9515995fa8c89bc55cf`，`full_text_sha256=0ae7fda55431d1cf671deab1c5971625dd96903a7679755e00937637572cb7d9`
- **失败阶段**：`阶段 6/8：文章审核与排版`（实际卡在翻译块 `body_0001_5df4e8d362`）
- **状态**：`RECOVERY_REQUIRED`
- **错误**：`Translation chunk body_0001_5df4e8d362 failed across all authorized models (recovery_attempts=4, repairs_attempted=1)`

### 账号二：`research_subscription`（成核生长）
- **Pipeline Run ID**：`20261116T114213-17efc204`（`data/daily_runs/2026-11-16/research_subscription/20261116T114213-17efc204/`）
- **论文 DOI**：`10.1002/adma.75543`
- **PDF 解构**：`pdf_sha256=8ed1b7559d078dc3467424318ec6c4fa9168f8fbc6058204812f8ae9440b2508`，`full_text_sha256=d77981b2573de8276e232f96abfcab0c816ef3aee2cf31f70d39dcaa6fc2789b`
- **失败阶段**：`阶段 6/8：文章审核与排版`（翻译块 `body_0001_221a4fbbc2` 已 `complete`，卡在 `body_0002_2af61a0a1a`）
- **状态**：`RECOVERY_REQUIRED`
- **错误**：`Translator job cli-053bc69d7ace49e28808bcb88674d451 may still be active after an exception ...`

---

## 5. 两个翻译块的原文、译文及校验差异

### A. 国科低碳视界：`body_0001_5df4e8d362`
- **目录**：`E:\Agent\WeChat\data\literature_cache\10_1021_jacs_6c17635\translation\diagnostics\body_0001_5df4e8d362\`
- **Input SHA256**：`5df4e8d362a1c335586c038abb0f78dc2f315686f755478fa36a123e9d0e80e7`（`source_chunk.txt` 7735 字符）
- **Attempts（共 4 次，全部 `remote_state=completed`，但校验未通过）**：
  1. `iceman-contributor-free` (`initial`, `cli-5f9a7c46798248bebb17e41f3148fa1f`, `ses_e1d8c9ce0ffe2QgoigCHyjFMII`) → `NUMERIC_MISMATCH`: `missing={}, extra={'1': 1, '2': 2, '6': 1, '5': 1, '10': 1, '8': 1, '9': 1, '14': 1, '11': 1, '17': 1, '18': 1}`（译文将 `1,2-双(硼鎓)` 拆出数字或将上标/编号分开提取）。
  2. `beam-free` (`initial`, `cli-6ca6bff8466f4937899f9113031c97f4`, `ses_e1d8b88cfffeIqQznx0Gnckyas`) → `NUMERIC_MISMATCH`: `missing={'17635': 2, '6': 1, '1021': 1, '69179937': 1, '16': 1, '2026': 1}, extra={...}`。
  3. `longcat-2.5-free` (`initial`, `cli-4b3b3a5185124d839edc363c43a86d48`, `ses_e1d898a78ffe8ob13wY3m16LQ7`) → `DOI_MISMATCH`: `extra=['10.1021/jacs.6c17635/69179937/jacs.6c17635.pdf，由univ']`（DOI 正则将紧邻的中文标点/URL 路径一并捕获）。
  4. `iceman-contributor-free` (`initial`, `cli-8914b5c2f08849a38e4ebd3d6e2fcfc0`, `ses_e1d8763c7ffenl5IH4GgP8U37Y`) → `NUMERIC_MISMATCH`（同上）。

### B. 成核生长：`body_0002_2af61a0a1a`
- **目录**：`E:\Agent\WeChat\data\literature_cache\10_1002_adma_75543\translation\diagnostics\body_0002_2af61a0a1a\`
- **Input SHA256**：`2af61a0a1a9cd9667dbd49e5a79d6d5d273c5482621cf4906444ac3ad8645c78`（`source_chunk.txt` 7986 字符）
- **历史 Attempts 典型失败原因**：
  - `PERCENTAGE_MISMATCH`：`missing={'1%': 1}, extra={'-1%': 1, '1': 1, '11': 1}`（原文含 `beyond -1%, the ...` 与 `1% compressive strain`）。
  - `NUMERIC_MISMATCH`：例如 `attempt_05_repair_iceman-contributor-free` 出现 `missing={'3': 1, '2': 1, '1': 2, '51': 1, '11': 2, '31': 1, '21': 1}`。
- **当前阻塞点**：`attempt=3`, `model_id=longcat-2.5-free`, `state=outcome_unknown`, `job_id=cli-053bc69d7ace49e28808bcb88674d451`, `session_id=ses_e1d7c664dffeDCyi43wWRTNSwk`。

---

## 6. 原始 LongCat Worker 的当前状态

- **Job ID**：`cli-053bc69d7ace49e28808bcb88674d451`
- **Session ID**：`ses_e1d7c664dffeDCyi43wWRTNSwk`
- **持久化记录**：
  - `data/literature_cache/10_1002_adma_75543/translation/sections/chunks_manifest.json` 中 `state="outcome_unknown"`。
  - `data/autonomous_runs/2026-11-16/20261116T114213-3bffe7d0/worker_jobs.jsonl` 中记录 `remote_job_state="running"`（时间戳 `2026-11-16T12:01:53.412998+08:00`）。
- **只读 CLI 核实**：执行 `opencode session list` 可见 `ses_e1d7c664dffeDCyi43wWRTNSwk`（标题 `BaTiO₃ 应变调控电光响应翻译`，最后更新 `2026/11/16 12:03:03`），表明该后台会话在 Controller 于 `12:01:08` 报错退出后继续运行并更新至 `12:03:03`。

---

## 7. 翻译校验的本地实现（`scripts/translation_validator.py`）

- `_extract_dois_with_wrap_variants`（L235）与 `_extract_dois`（L254）：提取 DOI 及其换行变体。
- `validate_translation_chunk`（L418）：
  - L436-462：DOI 提取与 `DOI_MISMATCH` 判定（L685-687）。
  - 百分比校验与 `PERCENTAGE_MISMATCH` 判定（L692）。
  - 数字提取与 `NUMERIC_MISMATCH` 判定（L701）。
  - 输出 `mismatch_classification`、`mismatch_locations` 与诊断摘要。

---

## 8. Worker 调度与恢复的本地实现

- `scripts/worker_orchestrator.py`：
  - `_execute_translation_attempt`（L1154 抛出非终态 Job 保护异常，防止重复派发）。
- `scripts/opencode_cli_runner.py`：
  - Job ID 生成 `cli-<uuid>`（L996）。
  - `outcome_unknown` 状态写入与保护（L1185, L1219, L1227, L1279-1280, L1347-1368）。
- `scripts/run_autonomous.py`：
  - `controller_manifest.json` 持久化（L565, L573, L1428-1675）。
  - `worker_jobs.jsonl` 追加（L1118）。
  - `RECOVERY_REQUIRED` 状态判定与账号级恢复（L1407, L1540, L1593, L1613）。
- `scripts/run_daily_draft.py`：
  - `resume_run` 入口（L563, L580-581, L1353）与 `RECOVERY_REQUIRED` 标记（L891）。

---

## 9. 已有测试及覆盖缺口

`tests/` 目录下共有 46 个测试文件，相关覆盖包括：
- **DOI / 数字 / 科学数值 / 换行**：`test_chunk9_validator_and_scheduler.py`、`test_pid_and_validator_fixes.py`、`test_caption_scientific_formatting.py`、`test_render_wechat_formulas.py`。
- **Worker 超时恢复 / 同 Job 复用 / 块断点恢复**：`test_opencode_cli_runner.py`、`test_chunk9_full_recovery.py`、`test_diagnostics_recovery.py`、`test_worker_artifacts.py`、`test_worker_recovery_and_run_id_isolation.py`。
- **Pipeline / Controller 恢复 / 账号隔离**：`test_pipeline_resume.py`、`test_autonomous_controller.py`、`test_controller_recovery_state.py`。

**明显覆盖缺口**：
1. DOI 正则紧邻中文标点或 PDF URL 路径（如 `10.1021/jacs.6c17635/69179937/jacs.6c17635.pdf，由univ`）时的边界截断测试。
2. 英文文本中负号百分比（如 `-1%`）与正号百分比（`1%`）在分块边界或修饰语下的正则提取一致性测试。
3. 化学命名数字（如 `1,2-双(硼鎓)`）与 PDF 页眉/水印数字在跨模型翻译后的容差测试。

---

## 10. 本地与 GitHub 的版本差异

- **A. 本地已提交并领先 `origin/main`**：459 个提交，涵盖独立 OpenCode CLI Launcher、两阶段 initial/repair 状态机、Run ID 隔离、WebVPN 心跳服务等。
- **B. 本地未提交修改**：6 个已修改文件（`Run_WeChat_Drafts.bat`、`config/topics_taxonomy.json`、`scripts/literature_harvester.py`、`scripts/native_collection_assigner.py`、`scripts/run_autonomous.py`、`scripts/windows_launcher.py`）+ 4 个未跟踪文件。
- **C. 已提交但尚未推送**：0 个提交（与 `origin/feat/standalone-opencode-cli-launcher-20261113` 同步）。
- **D. 远端存在但本地没有**：0 个提交。

---

## 11. 初步原因判断

### 1. 已通过代码和真实文件证据确认的事实
- **国科低碳视界 (`body_0001_5df4e8d362`)**：4 次尝试均在远端 `completed`，但全部被 `translation_validator.py` 拦截（`NUMERIC_MISMATCH` 或 `DOI_MISMATCH`），原因包括化学名称/编号拆分（`1,2-`）、PDF 页眉/DOI 路径数字缺失，以及 `longcat-2.5-free` 译文中 DOI 连带中文标点被误判为额外 DOI。
- **成核生长 (`body_0002_2af61a0a1a`)**：前期多次尝试因 `-1%` vs `1%`（`PERCENTAGE_MISMATCH`）及公式/角标数字（`NUMERIC_MISMATCH`）失败；最后一次 `longcat-2.5-free`（`cli-053bc69d7ace49e28808bcb88674d451`）因超时进入 `outcome_unknown`，触发 `worker_orchestrator.py:1154` 的防重复派发保护而中止。`opencode session list` 证实其会话 `ses_e1d7c664dffeDCyi43wWRTNSwk` 在后台持续运行至 `12:03:03`。

### 2. 目前只有可能性、尚未确认的推测
- `body_0001_5df4e8d362` 中 `1,2-双(硼鎓)` 与 PDF 首页页眉/DOI 水印在 `source_chunk.txt` 与译文中的数字提取规则差异，可能是导致所有模型均无法通过 `NUMERIC_MISMATCH` 的根本原因。
- `cli-053bc69d7ace49e28808bcb88674d451` 在 `12:03:03` 可能已经完成输出，恢复运行时有望直接回收结果。

### 3. 需要进一步检查才能确认的问题
- `translation_validator.py` 中数字提取正则与 DOI 提取正则的具体边界条件（为何 `10.1021/jacs.6c17635/69179937/jacs.6c17635.pdf，由univ` 会被完整匹配为 DOI，以及 `-1%` 在原文与译文中的提取差异）。
- `ses_e1d7c664dffeDCyi43wWRTNSwk` 的最终会话导出内容是否已包含完整译文且能通过校验。
