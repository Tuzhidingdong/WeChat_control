# Issue #24 — Research BAT 真实草稿验收：翻译审核闸门 FAIL（证据报告）

- 日期：2026-11-30 ~ 2026-12-01（Asia/Shanghai）
- 结论：**验收未通过。Research BAT 正常结束（退出码 2），但未保存任何草稿、未发布、未群发。**
- 失败点：阶段 6/8「文章审核与排版」——翻译审核闭环第 4 轮后 Translator Reviewer 仍判 FAIL，闸门 fail-closed 主动阻断。

## 1. 受控范围与不变量

| 项 | 值 |
|---|---|
| 产品 HEAD（PR25 fixed） | `d4adde129e8cf0f67967485cf903cea9402f9dd6` |
| 运行位置 | 隔离检出 `E:\Agent\WeChat_issue24_validation_20261130`（detached HEAD，not dirty original） |
| 原始工作区 | `E:\Agent\WeChat`，分支 `fix/numeric-mismatch-pdf-vision-recovery-20261129`，HEAD `4966166c…`，**77 项未提交改动保持不变、全程未触碰** |
| 运行账号 | `research_subscription`（成核生长） |
| 执行脚本 | 仅 `Run_WeChat_Drafts_Research.bat`（与原件哈希一致：`84AC0AC6…47AF4`）；PS1 哈希 `26E312C5…3FD7DF0C` |
| BAT PID | 27840，启动 `2026-11-30T21:41:50+08:00`，结束 `2026-12-01T00:35:20+08:00` |
| 流水线 run id | `20261130T214221-223fa2a1` |
| Controller run id | `20261130T214221-8f6bd826` |
| 会话 | 复用既有会话，未重建；preflight 状态 `SESSION_READY_ACCOUNT_VERIFIED` |
| 发表/群发/定时 | 全部未发生；见 `final_report.json` / `latest_error` 中 `publication_performed: false` |
| 历史草稿 | 未触碰 AppMsgId `100001054`；本次 `AppMsgId=无` |

运行前安全配置核验（preflight）：`publication_enabled=false`、`paid_fallback_enabled=false`、`allow_api_publish=false`、`allow_api_mass_send=false`、`allow_scheduled_publish=false`、`require_manual_approval=true`、`use_api_draft=false`。Worker 全部为零成本免费模型（67 次调用全部成功，估算费用 $0.0000），未启用付费回退。

## 2. 命令与测试结果（运行前）

- `python --version` → 3.12.4
- `python -m compileall -q scripts tests` → 退出码 0
- ownership discover → 退出码 0
- contract discover → 退出码 1：19 项测试，1 项断言消息失败（`test_assembly_requires_hash_bound_completed_reviewer_report_and_caption_shards`：期望 `both source and translated caption shards`，实际 `The Translation Reviewer shard hashes do not match the manifest's PASS provenance.`）
- 完整测试套件 → 退出码 1，仅上述及既有无关失败

按 issue #24 评论 `issuecomment-7279952816` 的明确覆盖：该**单个契约断言失败仅为诊断信息，不阻断 BAT**；本次未修改任何产品代码、测试、断言、BAT、配置或依赖来「修好」它。

## 3. 运行时间线与阶段结果

| 时间（+08:00） | 事件 |
|---|---|
| 21:41:50 | BAT 启动；会话 preflight 通过 |
| ~21:50 | 阶段 1–5 完成：文献获取（DOI `10.1002/aenm.71872`、Tier2_UCAS_WebVPN）、PDF 校验、PyMuPDF 抽取、_slot 2/3/4 Writer 文章已生成（12196/9812/6412 bytes） |
| 21:50–23:33 | 正文 body 22/22 块全文翻译完成，质量门禁 `allow_draft=True | uncertain=0/22` |
| 23:33–23:42 | 图注 figure_captions 10/10 块翻译完成，质量门禁 `allow_draft=True | uncertain=0/10` |
| 23:42–00:35 | 翻译审核闭环 4 轮 + 定向修复，最终 FAIL |
| 00:35:19 | Controller 失败收尾：`status=NEEDS_RECOVERY`，账号 `RECOVERY_REQUIRED` |
| 00:35:20 | BAT 退出，退出码 2 |

审核闭环日志标记（stdout L883–L982）：
- L883 第 1 轮 Reviewer → L885 逐句修复：替换 6 句、删除不确定 2 句
- L886 第 2 轮 Reviewer → L887 逐句修复：替换 0 句、删除不确定 4 句
- L888 第 2 轮发现具体问题，定位 body_0020 / figure_captions_0001，定向修复
- L952/L964 修复后两个质量门禁再次 `allow_draft=True | uncertain=0`
- L965 第 3 轮 Reviewer → L966 最终修复后复审：替换 1 句、删除 4 句，重建分片
- L967 第 4 轮 Reviewer → L982 仍 FAIL，抛出阻断错误

## 4. 失败根因（内容质量，非基础设施）

最终 Reviewer 报告 `translation_review.md`：`TRANSLATION_STATUS: FAIL`，共 7 项具体问题，均为真实译文缺陷，闸门按设计 fail-closed：

1. `zh_body_02.md` L40 REPLACE：条目「4. 质量比容量有限。尽管单个」为不完整片段，后续内容重复/拼接混乱。
2. `zh_body_02.md` L41 DELETE：以「与」结尾的截断残缺片段，与同段后续重复。
3. `zh_body_02.md` L44 DELETE：孤立重复片段「从根本上受到巨大分子量的限制」。
4. `zh_body_02.md` L45 DELETE：重复段落中的残缺片段「（例如，Keggin型H3 PW12 O40的分子量」。
5. `zh_body_02.md` L51 DELETE：重复残留「成为商业化的主要瓶颈[57]。」
6. `zh_body_07.md` L67 REPLACE：表5 CoCoW12/NCP 行性能数值错配——来源 `src_body_13.md` L221 为 `1009 Wh kg−1`，译文写成 `Peak power density 55 mW cm−2`。
7. `zh_body_07.md` L68 REPLACE：同表电流密度来源为 `20 mA cm−2`，译文写成 `100 mA cm−2`。

另有第 3 轮证据修正文件 `translation_review_evidence_correction_r3_a1.txt`：确认 `iss_004`——译文引入来源不存在的对比「与商业化电极材料相比，POMs的质量比容量并不具备竞争力」，并遗漏 Keggin H3PW12O40 分子量约 2880 g mol−1、POM 本征绝缘、增加活性材料负载导致电荷转移电阻激增、轻量化高能量密度器件商业化瓶颈等关键来源细节，要求 REPLACE。

结论：Reviewer 判定的是**译文事实性与完整性缺陷**（重复/断裂句、数值错配、增译、漏译），不是测试门禁、不是网络/WebVPN、不是 Worker 基础设施故障。全部 67 次 Worker 调用成功、0 次恢复、0 次重调度；`recovery_summary` 全为 0。

## 5. 无草稿 / 无发布的可核验证据

- `final_report.json`：账号 `result: null`、`status: RECOVERY_REQUIRED`、`failed_stage: 阶段 6/8：文章审核与排版`、`publication_performed: false`。
- `latest_error.research_subscription.txt`：`总体状态: FAILED (NEEDS_RECOVERY)`、`AppMsgId=无`、`账号统计: 成功 0 / 失败 1`、`publication_performed: false`。
- 运行目录**没有** `delivery_result.json`；controller `worker_jobs: []`、`unresolved_worker_job_count: 0`，不存在待补的/wechat 草稿保存副作用。
- stderr 末行：任务失败（退出码 2），诊断文件指向上述 error 文件。
- 阶段 7/8（草稿保存/回读）从未执行，故不存在 `DRAFT_SAVED` / `verified_draft` / 新 AppMsgId，也不存在对 `100001054` 的任何写入。

## 6. 本报告的处置说明

- **未修改**产品代码、测试、断言、BAT、配置或依赖；原始工作区 77 项改动未触碰。
- **未重跑**：失败为内容质量闸门判定，重跑同一模型/同一素材会重现相同 FAIL；按「失败先对账、不盲目重跑」原则停止，等待授权决策。
- **未发布 / 未群发 / 未定时 / 未删除 / 未覆盖历史草稿**。
- 未上传任何 cookie/token/密码/浏览器 profile/带 token URL；证据中 `token=` 命中均为 `[REDACTED]`，仅含哈希与用量统计。

## 7. 建议的后续（需另行授权）

1. 由模型/提示词或翻译质量层面修复 7 项译文缺陷后，再进行一次受控验收；或在明确授权下调整审核阈值/模型路由。
2. 单独处理已知的契约断言消息不一致（诊断项），不在本次验收中改动。
3. 若决定重试，使用 `python scripts/run_daily_draft.py --account research_subscription --resume-run 20261130T214221-223fa2a1` 精确恢复；不得隐式取最新 run，不得 `--accounts all` 配合 `--resume-run`。

## 8. 证据清单（本分支 evidence2/）

- `logs/research_bat_stdout.log`、`logs/research_bat_stderr.log`、`logs/research_bat_meta.json`
- `logs/launcher_error.research_subscription.txt`、`logs/launcher_research_subscription.log`
- `final_report.json`、`run_state.json`、`execution_events.jsonl`
- `translation_review.md`、`preflight_last.research_subscription.json`
