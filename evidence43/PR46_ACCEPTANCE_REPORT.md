# Issue #43（评论 #46 HEAD）本地真实 BAT 验收报告：PR #46 部分生效，仍被产物丢失的历史 Job 阻塞

## 结论
在 PR #46 修复 HEAD `423af05dd64054c433f5796ee558527f8665887b` 上完成一次真实 BAT 恢复运行。**`DRAFT_SAVED=false`、`verified_draft=false`，无草稿、无 AppMsgId、未发布、未群发。**

PR #46 的修复**真实生效并有实测效果**（下文 3.1），但暴露出一个剩余边界：**产物已丢失的旧「成功」Job 仍被永久占槽**，导致 body_0006 无法派发。

---

## 1. 固定版本与运行事实
| 项 | 值 |
|---|---|
| repo | `Tuzhidingdong/WeChat_control` |
| 本地 QA 分支 | `qa/issue-43-pr46-acceptance`（基于 PR #46 分支新建，未推送、未改远端） |
| 实际 HEAD | **`423af05dd64054c433f5796ee558527f8665887b`**（与要求一致；基线 `4dec40a…` 为其祖先，ahead 10 / behind 0） |
| worktree | `E:\Agent\WeChat_issue26_qa`（BAT 哈希 `84AC0AC6…47AF4`，未被修改） |
| 启动命令 | `.\Run_WeChat_Drafts_Research.bat`（默认 manual 模式） |
| 开始 / 结束 | `2026-12-01T21:08:35+08:00` → `21:57:58+08:00`，**退出码 2** |
| 目标 run | `20261201T093908-523ab243`（**未新建 run**，目录仅此一个） |
| Controller | `20261201T093908-a0f3579e`，状态 `NEEDS_RECOVERY`，账号 `RECOVERY_REQUIRED`，`result=null` |
| 发布 | `publication_performed=false`；旧草稿 `100001054`/`100001070` 未触碰 |

切换前的合规前置：上一次 BAT 已退出、无 lease/lock、tracked 干净、`_discover_recoverable_controller` 返回 `resume` 且 `pipeline_run_id` 精确匹配、阶段 1–5 COMPLETED。切换只用 `checkout -b`（无 reset/clean/stash），run/profile/cli_jobs/config 全部保留。原工作区 `E:\Agent\WeChat` 只读，仍 77 项改动、HEAD 未变。

## 2. 阶段与 checkpoint 复用
- 阶段 1–5 全部复用既有 checkpoint（日志明确 `[Resume] Reusing …`），未重复选题、未重跑上传。
- 阶段 6 内：`body_0001`～`body_0005` **全部 `state=complete`**（最终模型 `opencode/seaglass-alpha-free`），`body_0006` failed。
- 累计 238 次 Worker 调用、79 成功、$0 费用（付费回退保持关闭）。

## 3. PR #46 的实际效果与残留缺陷

### 3.1 已实证生效（正面）
- 旧「同槽位不同身份」Job 不再笼统报错，而是被显式识别：
  `Historical CLI Job cli-34198c0e…/cli-099b7899…/cli-78094153… in worker slot 'translator_body_N_d5cad2c1' cannot be verified: supervisor_sidecar_fields_missing. No process was touched and no Worker was dispatched.`
  —— 全轮共 **42 次**该拒绝记录；**没有杀任何进程、没有重复派发 Worker**，符合 PR #46 方案 B。
- 已完成子块按 SHA 核对后**直接复用**：全轮 **9 次** `[子块复用] … 证据与输出 SHA 已核对，直接复用。`（例如 body_0004 的 sub_01–sub_04）。
- 翻译进度因此前进：本轮 body_0001–0005 从「失败/待恢复」变为 `complete`（此前数轮均卡在 body_0004）。

### 3.2 剩余缺陷（需要后续修复，本次未改代码）
最终阻塞：`Translation chunk body_0006_a8422ce52b failed after attempting ['opencode/seaglass-alpha-free', …] (recovery_attempts=8)`，每个候选的失败原因都是同一个历史 Job 占槽：
`Historical CLI Job cli-78094153c67444b9bc9f2f0cedaaa92b in worker slot 'translator_body_6_d5cad2c1' cannot be verified: supervisor_sidecar_fields_missing.`

对该 Job 的只读取证（快照见 `artifacts_pr46/blocking_job_cli-78094153/`）：
| 字段 | 值 |
|---|---|
| job_id / state | `cli-78094153c67444b9bc9f2f0cedaaa92b` / **`completed`** |
| role / worker_slot | `translator` / `translator_body_6_d5cad2c1` |
| model_id | `iceman-contributor-free`（旧模型，与当前路由不同） |
| exit_code | **0**；error 空；finished=`2026-12-01T02:01:57+00:00` |
| supervisor sidecar | `remote_state=completed`、**`local_state=result_collected`**、`child_exit_code=0`、`sessionID=ses_dd0aa7f3dffePNqJuyu02AdOOv` |
| events.jsonl | `step_start 2 / tool_use 2 / step_finish 2 / **text 1**` —— 真实产出过文本 |
| pid / supervisor_pid | 2244 / 2244（**均已不存在**） |
| artifact_path | `…/sections/body_0006_a8422ce52b.zh.md`（**文件不存在**） |
| result_path | **空（未记录）** |

即：这是一个**曾经成功、但译文产物已不在磁盘、result_path 未记录**的历史 Job。PR #46 的对账要求 `result_path`/sidecar 完整字段，因 `supervisor_sidecar_fields_missing` 判为「不可验证」并持续 fail-closed 占槽。

**建议的最小后续修复（不在本次执行）**：对已证明「进程已死 + sidecar `local_state=result_collected` + 有 text 事件」但产物缺失的 Job，允许按「产物丢失的历史成功 Job」单独分类（`DEAD_COMPLETED_ARTIFACT_MISSING`），在只读记录后释放槽位给新 attempt，而不是与「身份不可验证」混为同类永久阻塞。

Channel B 同时失败：`Writer dispatch for Slot 2 raised before returning a job_id`，同属残留 Job 阻塞。

## 4. 验收判定
- `DRAFT_SAVED` = **false**
- `verified_draft` = **false**
- 新 AppMsgId = **无**
- 微信后台回读 = **未创建草稿，故无回读证据**
- 发布 / 群发 / 定时 = **均未发生**

## 5. 证据（本分支 `evidence43/`）
- `artifacts_pr46/pr46_bat_stdout.log`（6530 行完整 BAT 输出）、`pr46_bat_stderr.log`、`pr46_launcher.log`
- `artifacts_pr46/pr46_latest_error.txt`（失败汇总）、`pr46_final_report.json`、`pr46_run_state.json`
- `artifacts_pr46/blocking_job_cli-78094153/`（job.json 全字段、supervisor sidecar、events 尾部）
- `artifacts_pr46/pr46_preflight_last.json`、`pr46_bat_meta.json`（HEAD/run_id/启动时间）