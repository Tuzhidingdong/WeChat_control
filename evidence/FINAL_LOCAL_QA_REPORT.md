# Issue #28 本地真实回归报告：目标 HEAD Research BAT 被模型可用性阻断（未产生草稿）

## 0. 结论

**本次回归未能完成到草稿交付。** 目标版本代码正确启动、会话与安全预检全部通过、全新选题与阶段 1–5 均成功；失败发生在阶段 6/8 翻译环节，根因为**授权免费模型不可用/被内容过滤**（非本次修复的产品代码缺陷），随后按既有恢复机制精确恢复同一 run 时又出现 6 个数值不匹配块需 PDF 源恢复。

- `DRAFT_SAVED = false`
- `verified_draft = false`
- 新 AppMsgId：**无**（`result: null`）
- `publication_performed = false`
- 三轮 Translation Reviewer 分支：**未命中**（Reviewer 调用 0 次，未进入审核阶段）
- 未发布、未群发、未定时；旧草稿 `100001054`、`100001070` 未触碰

## 1. 被测代码（精确）

| 项 | 值 |
|---|---|
| repo | `Tuzhidingdong/WeChat_control` |
| 目标分支 | `fix/issue-26-no-citation-markers-three-repair-handoff` |
| 目标 HEAD | `c5a30b9954ed8090fde38bca596b5966535ebeef` |
| 基于 | PR25 HEAD `d4adde129e8cf0f67967485cf903cea9402f9dd6`（`merge-base --is-ancestor` = 0） |
| 对应 PR | #27（Draft，未合并） |
| 测试 worktree | `E:\Agent\WeChat_issue26_qa`（创建前确认不存在，clean checkout） |
| 启动脚本 | 仅 `Run_WeChat_Drafts_Research.bat`（与原件哈希一致 `84AC0AC6…47AF4`；PS1 `26E312C5…3FD7DF0C`） |

BAT 使用 `cd /d "%~dp0"`，实际执行代码来自 worktree 自身；预检报告 `project_root` 明确为 `E:\Agent\WeChat_issue26_qa`，证明不是旧版本或跳回原工作区。

## 2. 原工作区保护

- 启动前记录：分支 `fix/numeric-mismatch-pdf-vision-recovery-20261129`、HEAD `4966166c5a696fb15bee5d0c28c084b8fdbdc11a`、`git status --short` 77 项。
- 全程未 reset / clean / stash / 覆盖 / 删除 / 批量格式化；配置、profile、忽略文件只读复制，未移动。
- 为展示登录二维码曾在原工作区临时新建 `_issue26_qr_tmp/`，任务中已删除；最终复核仍为 **77 项**，HEAD/分支未变。
- 启动前检查无同账号 BAT / pipeline / Worker / 未决草稿保存进程或租约。

## 3. 测试环境准备

从原工作区**只复制**到 worktree：`config/{accounts,browser,collections,editorial,opencode_models_policy,schedule,sources,vpn_heartbeat,windows_runtime}.json`、`data/browser-profiles/research_subscription/`（645 MB）、`data/runtime/opencode/*`、`data/editorial/*`、`data/profile-cards/*`。所有凭据/Cookie/Profile 仅留本机，未上传 GitHub。

会话首次预检为 `SESSION_EXPIRED`（复制的 profile 已失效）；在 worktree profile 上用有界面 Edge 重新登录，检测到账号「成核生长」，之后预检通过。

## 4. 启动前安全预检（实际加载生效的配置）

| 检查项 | 实测值 |
|---|---|
| `status` | `PREFLIGHT_PASSED` |
| 会话 | `SESSION_READY_ACCOUNT_VERIFIED` |
| 账号 | `research_subscription` / 「成核生长」 |
| `publication_enabled` | `false` |
| `paid_fallback_enabled` | `false` |
| `allow_api_publish` | `false` |
| `allow_api_mass_send` | `false` |
| `allow_scheduled_publish` | `false` |
| `require_manual_approval` | `true` |
| `use_api_draft` | `false` |
| 模型路由 | translator/writer/reviewer 均为零成本免费模型 |
| `project_root` | `E:\Agent\WeChat_issue26_qa` |

## 5. 真实 BAT 运行

- 启动：`2026-12-01T09:38:55+08:00`，PID 12084，日志 `artifacts/research_bat_stdout.log`
- Pipeline run id：`20261201T093908-523ab243`
- Controller run id：`20261201T093908-a0f3579e`
- 全新选题：`10.1038/s41467-026-79383-y`，Nature Communications（2026-11-11），Tier1_Direct_OA WebVPN；与上次 `10.1002/aenm.71872` 不同，未指定旧论文、未复用上次 visual_prompt/译文/Writer/草稿包。
- 阶段 1–5 成功：源获取 09:39:22–09:44:31；PDF 解构 09:44:31–09:45:04（4 图、7760 词）；素材生成与上传 09:45:04–09:46:04（4 封面、4 图）。
- Writer 并行产出 slot2/3/4.md（9833/10968/9429 bytes），均成功。

### 失败现场

- 阶段 6/8 失败，结束时间 `2026-12-01T09:54:00.555+08:00`，退出码 2。
- 错误：`Translation chunk body_0004_3869667323 failed across all authorized models (recovery_attempts=4)`：
  - `iceman-contributor-free`：`EMPTY_OUTPUT — Request blocked by content filter: Request blocked by safety: Blocked`
  - `beam-free`：`EMPTY_OUTPUT — This model is not available in your country`
  - 两模型各重试一次仍同样失败；细粒度恢复拆为 5 个子块，sub_01 成功，sub_02 两模型均失败，流程终止。
- 13 次 Worker 调用：7 成功、6 失败/重调度；4 次翻译恢复；估算费用 $0。
- 诊断目录：`artifacts/body_0004_diagnostics/`（4 份 validation.json、source_chunk.txt、subchunks_progress.json、子块产物）。
- **Reviewer 调用 0 次**，未进入三轮修复/定稿；无 `translation_review.md`，无 `full_translation.md`，无 `figure_captions_zh.md`；`translation_manifest.json` 显示 `complete=false`、`status=SOURCE_RECOVERY_REQUIRED`。

### 现有恢复机制尝试（同一 run，未新建 run）

按项目文档执行 `python scripts/run_daily_draft.py --account research_subscription --resume-run 20261201T093908-523ab243`（日志 `artifacts/resume_attempt1.log`，退出码 1）。恢复后阶段 6 重新开始翻译，但 6 个块（body_0002/0003/0004/0005/0007 等）触发 `NUMERIC_MISMATCH`，进入强制 PDF 视觉恢复后保存为 `SOURCE_RECOVERY_REQUIRED`，最终错误：`6 translation chunk(s) require PDF source recovery`。`run_state.json` 中 `WRITER_AND_REVIEW.status=FAILED`、`attempt=2`。仍未产生草稿。

## 6. 重点验收结论

### A. 正文引用标记策略（部分可核）
- Writer 输出 slot2/3/4.md 中形如 `[57]`、`[12, 13]`、`[57–60]` 的文献引用标记命中数均为 **0**。
- 科学方括号保留样例：部分译文保留 `[UO2(CO3)3]4−`（铀酰碳酸络离子），未被宽泛正则误删；`(UO2)3(OH)5+`、`TAM-DTDA-AMM` 等数值/样品编号亦保留。
- 限制：头条 slot1 与 `full_translation.md` 未生成（翻译阶段失败），因此无法完成对最终送入微信草稿的全部 4 篇正文的完整引用标记审计；不得声称已全量通过。

### B. Translation Reviewer 三轮交接
- 本次真实 Reviewer 调用数 **0**；未出现 PASS 或 3 次 FAIL，未执行第三轮修复。
- 未命中 `FINALIZED_AFTER_3_REPAIR_ROUNDS`，无 `repair_rounds_completed=3` / `post_repair_reviewer_run=false` / `draft_delivery_eligible=true` proof。
- 明确结论：**不能声称生产环境已命中三轮定稿分支**；PR #27 的隔离 fixture 测试证据属于代码侧证据，本报告不作此主张。

### C. 微信草稿真实交付
- `DRAFT_SAVED=false`、`verified_draft=false`、无新 AppMsgId。
- `final_report.json`：`account.result=null`、`status=RECOVERY_REQUIRED`、`publication_performed=false`；`worker_jobs=[]`、`unresolved_worker_job_count=0`。
- 没有草稿截图（因未创建草稿）；绝不以 BAT exit code 或“准备保存”日志替代验收。

## 7. 安全与纪律

- 未修改产品代码、算法、提示词、BAT、配置或依赖；未改 `opencode_models_policy.json` 来“修绿”。
- 未合并 PR #27/#25/#23，未改 main，未动原工作区现有用户修改。
- 未向 GitHub 上传凭据、Cookie、浏览器 profile 或带 token URL。

## 8. 结论与建议

本次失败是外部模型服务能力问题（`iceman-contributor-free` 对该块内容过滤拦截、`beam-free` 在该地区不可用），加上恢复时出现的数值不匹配/PDF 源恢复门槛，属于需要授权模型侧解决的阻断；本任务纪律禁止改配置或代码，因此按失败现场如实交付。

建议：在明确授权下，为 translator 角色配置一个可用且不被内容过滤拦截的零成本模型（或修复数值校验/源恢复阈值）后，对同一 run 使用 `--resume-run 20261201T093908-523ab243` 精确恢复，或重新启动一次全新 BAT 做完整回归。

## 9. 证据清单（`evidence/`）

`FINAL_LOCAL_QA_REPORT.md`、`artifacts/`：research_bat_stdout.log、research_bat_stderr.log、research_bat_meta.json、launcher.log、latest_error.research_subscription.txt、preflight_last.json、final_report.json、resume_attempt1.log、run_run_state.json、run_execution_events.jsonl、run_slot2.md、run_slot3.md、run_slot4.md、run_uploaded_assets_manifest.json、run_bundle_plan.json、run_source_context.json、translation_manifest.json、body_0004_diagnostics/。
