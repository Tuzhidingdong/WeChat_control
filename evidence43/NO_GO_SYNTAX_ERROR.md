# Issue #43 结果：NO-GO —— 指定组合 SHA 自身存在语法错误，BAT 无法启动（未产生草稿）

## 结论
在指定分支 `test/issue-39-41-combined-20261201` @ **`dc98da0fe3383aa254179e3a4b82db0570e484af`** 上启动原 BAT，**在阶段 1/8 环境检查即失败**，未能进入任何流程，未新建 run、未派发 Worker、未创建草稿、未发布。

- BAT 启动命令：`.\Run_WeChat_Drafts_Research.bat`（在 worktree 根目录，manual 默认模式，未改写 BAT）
- 开始：`2026-12-01T16:11:35+08:00`；结束：`2026-12-01T16:11:46+08:00`；退出码 **2**
- 明确错误：`RuntimeError: OpenCode CLI/model preflight failed: invalid syntax (worker_orchestrator.py, line 1367)`
- Controller status：`NOT_STARTED`；`worker_dispatch_performed=false`；`draft_creation_performed=false`；无新 run（`data/daily_runs/2026-12-01/research_subscription/` 仍只有 `20261201T093908-523ab243`）。
- `DRAFT_SAVED=false`、`verified_draft=false`、无 AppMsgId、未发布、未群发；旧草稿 `100001054`/`100001070` 未触碰。

## 通过的前置核对（全部满足，才启动 BAT）
1. **HEAD 精确匹配**：worktree `E:\Agent\WeChat_issue26_qa` 检出 `dc98da0fe3383aa254179e3a4b82db0570e484af`（`git rev-parse HEAD` 一致）；该 SHA 是 BAT 基线 `c5a30b9` 与集成分支 `bd8c819` 的共同后代。
2. **BAT 身份未变**：`Run_WeChat_Drafts_Research.bat` = `84AC0AC6…47AF4`，`scripts\Run_WeChat_Drafts.ps1` = `26E312C5…3FD7DF0C`（与原件一致）。
3. **只读调用 `_discover_recoverable_controller("research_subscription")`**：
   - `DECISION=resume`
   - `PIPELINE_RUN_ID=20261201T093908-523ab243`（精确等于目标 run）
   - 当日唯一 controller manifest（`20261201T093908-a0f3579e`），无 `.controller-lease*.json`、无 `controller.lock`、无存活 PID
4. **阶段 1–5 checkpoint 与产物仍在且哈希全对**：SOURCE_ACQUISITION 3/3、PDF_EXTRACTION 7/7、ASSET_GENERATION_UPLOAD 9/9（SHA-256 逐条一致）；run 数据、浏览器/微信 profile、`cli_jobs` 历史均在 worktree 内。
5. **运行环境复用**：Worktree `E:\Agent\WeChat_issue26_qa` 复用本机 Windows runtime 配置、真实 config/凭据、OpenCode CLI、Edge/微信会话与历史 run 数据，读写同一条历史 run；原工作区 `E:\Agent\WeChat` 只读，仍 77 项改动、分支/HEAD 未变。

## 阻断根因（需产品侧修复）
指定组合提交 `dc98da0` 自身是一次**错误的冲突解决**：

- `scripts/worker_orchestrator.py` 第 **1367** 行为 `project_root=root,,`（双逗号，语法错误）。
- 该错误由合并提交 `dc98da0` 引入（`git log -S 'project_root=root,,'` 唯一切入点为 `dc98da0`）；diff 显示它把三处 `api_url=cat_cfg.get("api_url", …)` 误替换为 `project_root=root,,`。
- 影响范围仅此一处：`python -m compileall -q scripts` 在该 HEAD 下**只有 1 个编译错误**。
- 三个父提交均编译通过（`bd8c819`、`72af57f`、`6a6cc81` 各自 `py_compile scripts/worker_orchestrator.py` exit=0），即这是 combine 步骤引入，而不是上游累积问题。
- 后果：`scripts.worker_orchestrator` 无法 import → BAT 阶段 1/8 的 OpenCode CLI/model preflight 直接失败，全部后续流程（Vision、Worker 恢复、草稿）都不可能执行。

**未做任何修复**：issue 明确「不要开发或修改代码」「不得为了让任务通过而改配置、改代码、删除旧 Job、释放未知任务锁或清理历史状态」，因此没有改动那一个字符。

## 建议
修正 `dc98da0` 中 `scripts/worker_orchestrator.py` 的三处误替换（恢复为 `api_url=cat_cfg.get("api_url", …)` 或按预期传入 `project_root=root` 单逗号），并跑一次 `python -m compileall -q scripts`；随后在同一 worktree 重跑 `.\Run_WeChat_Drafts_Research.bat` 即可自动恢复同一 run（身份核对逻辑已本篇验证可用）。

## 证据（本分支 `evidence43/`）
`artifacts/research_bat_stdout.log`、`artifacts/research_bat_stderr.log`、`artifacts/launcher.log`、`artifacts/latest_error.txt`、`artifacts/preflight_last.json`、`artifacts/bat_meta.json`、`artifacts/controller_manifest.json`、`artifacts/run_run_state.json`。