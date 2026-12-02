# Issue #43 — PR #48 本地集成 + 原 Controller 恢复验收报告（2026-12-02）

## 0. 结论（先说结果）

- **`DRAFT_SAVED = false`，`verified_draft = false`**，未生成草稿、无 AppMsgId、无微信后台回读。
- 未发布、未群发、未定时发布；`publication_performed = false`（Controller manifest 与 final_report 均确认）。
- **未创建任何新 run**：Pipeline run 仍为 `20261201T093908-523ab243`，Controller 仍为 `20261201T093908-a0f3579e`。
- 本次恢复在阶段 6/8 被两个 fail-closed 阻塞点挡住（Channel A / Channel B），**根因已 100% 定位**。
- 另有一起**需要决策的数据损失**：本次恢复运行删除了昨天已完成的 `body_0006` 正式产物（详见第 5 节）。

## 1. 版本 / 运行 / 时间 / 退出码

| 项 | 值 |
|---|---|
| QA worktree | `E:\Agent\WeChat_issue26_qa` |
| 集成分支 | `fix/issue43-pr48-integration-20261202` |
| 最终 HEAD | `80b2d3a3158ad06052b565ff8226d723c5aced77` |
| 合并双亲 | 本地 `2c9a29f422d6578533146f49b3bb621c3d845a39`（3 项本地修复） + PR#48 `9e0275e033b337632a36178bba148c16de7d2900` |
| 基线 PR#46 | `423af05dd64054c433f5796ee558527f8665887b`（共同祖先，已核验） |
| 原工作区 `E:\Agent\WeChat` | **只读未被触碰**：仍 77 项改动，HEAD `4966166c…`，分支 `fix/numeric-mismatch-pdf-vision-recovery-20261129` 未变 |
| 启动命令 | `D:\Anaconda\python.exe -X utf8 .\scripts\run_autonomous.py --resume-run 20261201T093908-a0f3579e --accounts research_subscription`（按用户指示**不使用** BAT，不用日期自动发现，不用 `run_daily_draft.py` standalone） |
| 开始 / 结束（本地） | `2026-12-02T08:22:33+08:00` → `2026-12-02T08:30:50+08:00`（约 8 分 17 秒） |
| 退出码 | **2**（失败） |
| 环境变量 | `OPENCODE_CLI_PATH=C:\Users\Administrator\AppData\Roaming\npm\opencode.cmd`、`WECHAT_PROVENANCE_GATE_V1=1`、`WECHAT_DRAFTS_CONFIRM=YES`、以及 Research BAT 全部 Worker 节流变量（INTERVAL=15.0 / MAX_RPM=3 / MAX_TPM=2000000 / TPM_SAFETY=0.80 / MODEL_MAX_RPM=3 / MODEL_MAX_TPM=1600000 / COOLDOWN=30.0 / ACCOUNT_PACE=5.0） |
| Python / CLI | `D:\Anaconda\python.exe`（3.12.4）/ opencode v2.2.6，均取自 `config/windows_runtime.json` |

## 2. 代码集成（A 阶段，已完成）

- 建立 `fix/issue43-pr48-integration-20261202`，未 reset/clean/stash 原有 `fix/issue43-body0006-slot-reconcile` 分支与 3 个本地 commit。
- `scripts/opencode_cli_runner.py` 两处手工融合：
  1. sidecar 校验：保留 PR#48 的 v2 兼容规则（只有 schema 2 允许缺 token）+ 身份交叉校验（role/worker_slot/model_id/input_signature/task_sha256/agent_policy_sha256 不一致即 fail-closed），同时保留本地"缺 token 归一为 None → 强制 Job 专属命令行归属证明"的处理。
  2. `_find_active_worker` 的 `COMPLETED_RESULT_RECOVERED` 分支：同身份走 PR#48 的"先持久化 Job-local 拷贝 + receipt，再按 ready 决定复用/不可消费"；不同身份走"先保存证据、后按路径冲突 fail-closed"，并保留本地"同块同输入不同授权模型 → 隔离副本"处理。
- 双向 diff 证明两侧修复无一丢失（本地 `_listed_process_*` PID 归一化、WinError 87/OSError 处理、`_promote_matching_ready_artifact` 同身份 ready 产物提升全部保留）。
- 合并后 PR#48 专项测试出现 2 个失败，定位为本地"legacy Job-local 文本恢复"分支绕过了 PR#48 的严格校验；**收紧该分支**（`or not recorded_hashes` 移除，改为必须有 `final_text_sha256` 且完全一致，且 `events_error`/`final_event_invalid` 必须为假）后全部通过。
- 补齐了原本缺失的本地三项修复回归测试 `tests/test_local_slot_reconcile_fixes_issue43_local.py`（10 项）。

### 测试结果（Python 3.12.4）

| 测试集 | 结果 |
|---|---|
| Issue #47 + Issue #45 + Issue #41（PR#48 专项） | **50 passed** |
| 本地新回归测试（10 项） | **10 passed** |
| `python -m compileall -q scripts` | **exit 0** |
| `tests/test_opencode_cli_runner.py` | 8 failed / 23 passed —— **与本地 2c9a29f 基线逐条一致**（用 `git archive` 导出基线实测证实集成零新增失败；这 8 项是 PR#48 已如实报告的既有失败） |

## 3. 恢复身份核对（启动前只读闸门，全部通过）

- 无 BAT / Controller / Worker / Pipeline 进程存活；无 lease / controller.lock。
- `_discover`/`_resolve_resume_run_arg("20261201T093908-a0f3579e")` → `…\data\autonomous_runs\2026-12-01\20261201T093908-a0f3579e`（精确解析到原 Controller 目录；已实测用 Pipeline ID 会报 "Controller run ID was not found"）。
- Controller manifest：`controller_run_id=20261201T093908-a0f3579e`、`target_accounts=['research_subscription']`、`accounts.research_subscription.pipeline_run_id=20261201T093908-523ab243` —— 均精确匹配。
- 阶段 1–5 checkpoint 与产物均在。

## 4. 本次实际运行结果

### 4.1 复用了什么
- 阶段 3（选题）：`Reusing verified source-acquisition checkpoint`
- 阶段 4（PDF/素材）：`Reusing hash-verified PDF extraction` + `Reusing hash-verified cover/figure files and uploaded WeChat CDN manifest (no duplicate upload)`
- 阶段 5（上传）：复用，已校验素材 8 项
- 正文块：`Reusing verified chunk body_0001…body_0005`（1/8–5/8）

### 4.2 阻塞点一（Channel A，translator，body_0006）
- 8 个整块翻译模型尝试全部在**提交前**被拒绝：
  `Completed CLI Job cli-770465b46f6c44459d16e32c3115d6f2 has a verified result for a different identity, but its output path overlaps this request. The Job-local evidence was preserved; no output was overwritten.`
- 逐字段比对（只读，见 `diag_blocker.py`）——**唯一不同的身份字段是 `task_sha256`**：

| 字段 | 历史 Job `cli-770465b4…` | 当前请求 | 一致 |
|---|---|---|---|
| role | translator | translator | ✔ |
| worker_slot | translator_body_6_d5cad2c1 | translator_body_6_d5cad2c1 | ✔ |
| model_id | opencode/seaglass-alpha-free | opencode/seaglass-alpha-free | ✔ |
| input_signature | a8422ce52bc86e7624db462f913b45b54120d0c880bfc9a6df4cad6ca7710f42 | 同值（chunks_manifest 实测） | ✔ |
| task_sha256 | 9ea60b93cdf22506… | 不同 | **✘** |
| agent_policy_sha256 | 47bb7281bdce04f6… | 47bb7281bdce04f6…（从当前 `.opencode/agents/wechat-translator.md` 重算，完全一致） | ✔ |

  即：**同一文本块、同一模型、同一 agent 策略，只有任务提示词（上下文）哈希不同**——因为 body_0002–0005 的译文在昨天 21:11–21:38 被重写（晚于该历史 Job 的 18:46），翻译上下文已刷新。当前 fail-closed 语义把这种情况判为"不同身份 + 输出路径重叠"而拒绝派发。
- 随后进入细粒度恢复（拆 5 个子块），子块 `body_0006_a8422ce52b__sub_01_3dfa1cb5` 逐个模型升级，最后命中 **`opencode-go/beam-free` 不在 catalogue 授权名单**（路由表与 catalogue 不一致），`ValueError` 在取得 `job_id` 前抛出 → 整个 Channel A 中止。

### 4.3 阻塞点二（Channel B，writer slot 2）
- `slot2.md.job.json`（昨天 21:09 留下）仍为 `state=outcome_unknown`、`input_signature=e10a946b…`；当前 writer 请求的 `resume_signature` 不同 → `worker_orchestrator.py:9137` 抛 `Writer slot 2 has an in-flight job for different inputs; reconcile/cancel that exact job before changing the slot.`
- 底层 CLI Job `cli-67d7cd4908544bfb8b0c5cb228c32d1b`（sidecar v2 缺 token）在**集成后的代码**下已被安全归类为 **`COMPLETED_RESULT_RECOVERED` / `job_bound_terminal_result_and_sha_verified`**（此前正是它造成 `supervisor_sidecar_fields_missing` 阻塞）——即 CLI 层已可回收，但 orchestrator 的 slot 检查点层仍按 `outcome_unknown` 硬失败。
- slot3 的 `slot3.md.job.json` 记录的是另一个问题：`Model 'opencode/crouton-alpha-free' is not authorized…`（同类模型授权数据不一致）。
- slot4：`COMPLETED` / `ARTIFACT_READY_CONFIRMED` / `WRITER_OUTPUT_VALID`（28206 bytes，sha256 `9b1865be…`）。

## 5. ⚠️ 数据损失：body_0006 已确认产物被本次运行删除

- 恢复前（只读闸门时实测）：`sections/body_0006_a8422ce52b.zh.md` 存在，**7652 bytes，sha256 `ce20fd4113845dfee13e2c1ebec2fefd9f32fc4cae29fb54bfcc6d373fa4430d`**，与 `.worker.ready.json`、`.worker.tmp` 三者哈希一致，身份匹配。
- 恢复后（同一目录实测）：**正式 `.zh.md`、`.worker.ready.json`、`.worker.tmp` 均已不存在**，仅剩 `.uncertain_segments.json`。
- 删除代码路径：`scripts/worker_orchestrator.py:3779-3785`
  ```python
  # Isolate failed candidate output away from official cache and clean up staging artifacts.
  if base_draft_for_patch:
      _atomic_write_text(output_path, base_draft_for_patch)
  else:
      output_path.unlink(missing_ok=True)          # ← 删除正式产物
  for artifact_path in artifact_paths.values():     # ← 删除 .worker.tmp / .worker.ready.json / receipt
      artifact_path.unlink(missing_ok=True)
  ```
  每次翻译尝试以"非 completed 终态"结束（本例是提交前被拒）都会执行该清理，**它不会区分"本次尝试自己写的产物"与"此前已验证并提升的既有产物"**——昨天本地提升出来的 body_0006 产物因此被销毁。写入器路径 `worker_orchestrator.py:9344-9348` 有同类逻辑（每次 writer 尝试前先 unlink 正式产物与 sidecar）。
- 可恢复性：`body_0006_a8422ce52b.zh.md` 在整个 `E:\Agent` 下无其它副本（原工作区只有另一个 chunk id `body_0006_379e4eaca5`，非同一 run 内容）；Job 目录内仅存 `cli-770465b4/recovered_result.md`（7629 bytes，sha256 `33ab85c7…`）——那是**另一个**结果，不能冒充被删除的产物。**该 7652 字节译文目前无法还原。**

## 6. 关键产物与证据路径

| 内容 | 路径 |
|---|---|
| 本次恢复完整日志 | `evidence43/pr48_integration_20261202/resume_run_autonomous_0842.log` |
| Controller final_report | `data\autonomous_runs\2026-12-01\20261201T093908-a0f3579e\final_report.json` |
| Controller manifest | `data\autonomous_runs\2026-12-01\20261201T093908-a0f3579e\controller_manifest.json` |
| Pipeline run_state | `data\daily_runs\2026-12-01\research_subscription\20261201T093908-523ab243\run_state.json` |
| 只读闸门/诊断脚本 | `evidence43/pr48_integration_20261202/{gate_c4_c5.py, gate_c4_slot2.py, verify_body_chunks.py, diag_blocker.py}` |
| 正文块目录 | `data\literature_cache\10_1038_s41467-026-79383-y\translation\sections\` |

## 7. 需要产品侧决策后才能继续的 4 个点

1. **上下文刷新的重译是否允许覆盖已验证产物**：同一 input_signature/model/agent_policy，仅 `task_sha256`（任务提示词/上下文）不同的情况，是否应"Job-local 归档旧答案后放行新请求"？（改动点：`opencode_cli_runner.py` `_find_active_worker` 的 identity 判定）
2. **writer slot2 检查点回收**：CLI Job 已被安全归类为 COMPLETED_RESULT_RECOVERED 时，orchestrator 是否应据此回收 `slot2.md.job.json`（而不是按不同 input_signature 硬失败）？（改动点：`worker_orchestrator.py:9128-9146`）
3. **模型池数据不一致**：路由表把 `opencode-go/beam-free`、`opencode/crouton-alpha-free` 列为候选，但 catalogue 拒绝授权，且该 `ValueError` 未被捕获导致整个 Channel 中止。（数据/配置问题，未按"不为通过而改配置"的纪律擅自修改）
4. **body_0006 产物处置**：重译，或接受 Job-local 的 7629 字节 `recovered_result.md` 作为正式译文（两者内容不同，需人工判断）。

## 8. 提交记录

- `80b2d3a` — test: cover the three local Issue #43 slot-reconcile fixes（含 PR#48 事件校验收紧 + 10 项新回归测试）
- `5c24b27` — Merge PR #48 (legacy sidecar v2 recovery) into local body_0006 fixes
- 上游：`2c9a29f` / `dc87063` / `1b1d927`（本地三项修复）、`423af05d`（PR#46）、`9e0275e0`（PR#48）
- 未推送、未合并任何线上 PR，未触碰 `main` / PR#46 / PR#48。
- 原工作区 `E:\Agent\WeChat`：77 项改动、HEAD、分支均保持原样。