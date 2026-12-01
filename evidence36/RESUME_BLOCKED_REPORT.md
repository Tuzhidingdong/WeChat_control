# Issue #36 恢复结果：被「非终态 Worker Job」fail-closed 死锁阻断（无草稿）

## 结论
在集成分支 `integrate/issue-35-dynamic-routing-bat-20261201` @ `bd8c819aec32cc3e4ae89a64e421532e461f46ed` 上，用项目既有入口对同一 run 执行恢复；连续 5 次在同一位置确定性失败。**未产生草稿、未发布、未群发。**

- 启动时间：第 1 次恢复 `2026-12-01T13:20:51+08:00`（run_daily_draft.py `--resume-run`），后续 4 次分别 13:22:41 / 13:54:08 / 13:54:53 / 13:55:40。
- 实际分支/HEAD：`integrate/issue-35-dynamic-routing-bat-20261201` @ `bd8c819aec32cc3e4ae89a64e421532e461f46ed`（基于 BAT 基线 `c5a30b9`，3 commits ahead / 0 behind）。
- 恢复 run_id：`20261201T093908-523ab243`（manifest 唯一，`account_key=research_subscription`，controller `20261201T093908-a0f3579e`）。
- 当前阶段：**阶段 6/8 文章审核与排版**（翻译），`run_state.json` = `RUNNING`，`WRITER_AND_REVIEW.attempt=4`。
- `DRAFT_SAVED=false`、`verified_draft=false`、无 AppMsgId、`publication_performed=false`。旧草稿 `100001054`/`100001070` 未触碰。

## 前置核验（全部通过）
- 原工作区 `E:\Agent\WeChat`：分支/HEAD 未变，改动仍 77 项。
- 阶段 1–5 checkpoint 全部存在且 SHA-256 逐条校验通过（含 PDF、4 图、4 封面、上传清单）。
- 安全门：`publication_enabled=false`、`paid_fallback_enabled=false`、`allow_api_publish=false`、`allow_api_mass_send=false`、`allow_scheduled_publish=false`、`require_manual_approval=true`、`use_api_draft=false`；会话 `SESSION_READY_ACCOUNT_VERIFIED`。
- 无并发 BAT/Pipeline/Worker、无 run lease。

## 恢复过程与观察
1. 第 1 次恢复（13:20:51）：正确复用阶段 3–5；在 Worker 派发前因**动态模型目录刷新瞬时回落缓存**而 fail-closed（`ModelCatalogError`，`snapshot.source != live`）。当时未派发任何 Worker。网络直连复测 200，属瞬时失败。
2. 第 2 次恢复（13:22:41）：目录刷新通过，进入翻译。集成版 Vision 修复**已生效**（日志出现 `[强制视觉恢复]`/`[视觉回退]`，此前不存在）；动态路由**已生效**（模型为 provider-qualified `opencode/seaglass-alpha-free`，CLI 授权走同一动态路由）。但该次运行被我用于承接的 30 分钟 shell 超时终止（PID 被 SIGTERM），在 `body_0006_a8422ce52b` 处留下状态为 `outcome_unknown` 的未终态 Job。
3. 第 3–5 次恢复（13:54:08/13:54:53/13:55:40）：全部在同一处确定性失败，日志逐字相同：
   - `[Translator] Reconciled body_0006_a8422ce52b -> retry new attempt (reason=DEAD_PID_READONLY_NO_TEXT_OUTPUT, evidence=job cli-e36c80bb2b1c4362b19c4569fb153695 dead pid, 1 completed read/glob calls, 0 text)`
   - `[翻译进度] body 块 6/8 ... | 模型=opencode/seaglass-alpha-free | 状态=开始翻译`
   - `RuntimeError: Translation chunk body_0006_a8422ce52b still has non-terminal Worker job cli-e36c80bb2b1c4362b19c4569fb153695; the job ID is saved and a later run must resume this exact job, not dispatch a duplicate.`

## 死锁根因（代码级，只读定位）
- `scripts/worker_orchestrator.py` 约 4537–4572：块级对账 `reconcile_chunk_intent` 走 `reconcile_dead_no_output_attempt`，判定「死 PID + 仅 read/glob + 0 文本」→ `ACTION_RETRY_NEW_ATTEMPT`，于是清空 `active_resume`、准备重试。
- 但重试会重新调用 `scripts/opencode_cli_runner.py::_find_active_worker`（约 L853–919）：**任何** state ∈ {`starting`,`running`,`outcome_unknown`} 的 job 都进入 `unresolved` 并被原样重接，随后回到 `worker_orchestrator.py` 约 L3768：`if state not in ("completed","failed","interrupted")` → 直接 raise。
- 该 job（`cli-e36c80bb2b1c4362b19c4569fb153695`）`state=outcome_unknown`、`pid=16680`（已不存在）、`finished_at` 为空、events 仅 2 `step_start` + 1 `tool_use` + 1 `step_finish`、无任何 `text` 事件。进程已死，**它自己永远不会到达终态**，因此每一次恢复都会在同一点失败。
- `reconcile_dead_no_output_attempt`（`scripts/worker_lifecycle.py` L290 起）按设计**不写 job.json**（docstring: "Never mutates job.json or events.jsonl"），`docs/PIPELINE_RECOVERY.md` 只给出「reattach to that exact job and wait for its terminal state」，没有把已证明死掉的 job 转为终态的受支持路径。
- 该 `unresolved` 集合含 `outcome_unknown` 的逻辑在**基线 `c5a30b9` 同样存在**（`git show c5a30b9:scripts/opencode_cli_runner.py` L1027–1028 相同），集成分支只是重构（该文件 −177/+15 行），**非本次集成引入**。属既有产品缺陷。

## 并行的第二个阻断因素（次要，但已实测）
在死锁之前，当次翻译中 `body_0002/0003/0004/0005` 在集成版 Vision 强制恢复后**仍** `NUMERIC_MISMATCH`，细粒度子块恢复后子块失败并保存 `SOURCE_RECOVERY_REQUIRED`。这与 issue #28 报告的失败模式同类（恢复后的译文数值不达标）。即使清掉死锁，阶段 6 末仍可能以「N 个块需要 PDF 源恢复」收场——但这一点本次**未能实测到终点**，不作断言。

## 已归档证据（本分支 `evidence36/`）
- `logs/resume_meta.json`、`logs/resume_stdout{,2,3,4,5}.log`、`logs/resume_stderr{3,4,5}.log`
- `artifacts/run_run_state.json`、`run_run_manifest.json`、`run_execution_events.jsonl`
- `artifacts/blocking_job.json`、`blocking_job_events.jsonl`
- `artifacts/preflight_last.json`

## 建议（需产品侧修复，本地不改代码）
1. 让 `_find_active_worker` / 块级重试路径尊重块级对账结论：当 `reconcile_dead_no_output_attempt` 已证明「死 PID + 0 文本 + 仅 read/glob」时，允许该 slot 的**新尝试**绕过重接（或由项目提供显式的 Operator/CLI 对账入口把该 job 转为 `failed` 并留痕），而不是无限互锁。
2. 顺带处理 Vision 恢复后仍 `NUMERIC_MISMATCH` → `SOURCE_RECOVERY_REQUIRED` 的门槛，否则即便解锁也走不到草稿。