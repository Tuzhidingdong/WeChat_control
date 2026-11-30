# Issue #24｜Research BAT 时间成本精算（run 20261130T214221-223fa2a1）

> 只读回溯分析，依据 stdout、execution_events、cli_jobs/job.json、translation manifests、controller events/final_report。时区 +08:00；job.json UTC 已换算。

## 1. 墙钟校正

| 事件 | 时间 | 证据 |
|---|---|---|
| BAT/Launcher 启动 | **21:41:51** | launcher log:1；stdout:5（原写 21:41:50，精确为 21:41:51） |
| 控制器启动 | 21:42:22.734 | controller events.jsonl:1 |
| 预检通过 / Run 创建 | 21:42:38.259 / 21:42:38.991 | events.jsonl:2；execution_events.jsonl:1 |
| 阶段 1–5 完成 | 21:43:49–21:44:12 | execution_events.jsonl:3–7 |
| 双通道生成开始 | 21:44:12 | stdout:778；execution_events.jsonl:8,9 |
| 最后一个 Worker 结束 | **00:35:10** | reviewer r3 job `cli-0b1027d9…` |
| 账号失败 / 报告落盘 | 00:35:12.326 / **00:35:19.228** | events.jsonl:4；final_report.json:14 |

**全程 = 10408.2s = 2h53m28.2s**（原估 2h53m30s 在 ±2s 内成立；9h57m 是旧状态误算，不适用）。

| 阶段 | 原估 | 精算 | 结论 |
|---|---|---|---|
| 正文首轮 | 21:50–23:33 (~1h43m) | **21:44:28–23:28:23 = 6235s (1h43m55s)** | 起止各晚约 5–6 分钟 |
| 图注首轮 | 23:33–23:42 (~9m) | **23:28:28–23:40:51 = 743s (12m23s)** | 低估约 3 分钟 |
| Reviewer/修复 | 23:42–00:35 (~53m) | **23:42:39–00:35:10 = 3151s (52m31s)** | 成立 |
| 67 调用成功/0 恢复 | — | **确认**：total_calls=completed=67，failed_or_recovered=0，四类 recoveries 全 0 | 成立 |

## 2. 正文 22 块首轮：严格串行 + 与 Writer 短暂并发

job 秒数合计 4135s，墙钟 6235s，**块间间隔 2100s（35m）**。22 块区间互不重叠，严格串行。唯一并发窗口：writer slot2 105s + slot3 116s + slot4 130s = 351s，与正文块 1–2 重叠，此后 Writer 全部完成。

逐块耗时（节选，完整清单见 job.json）：块1 142s、块2 108s、块3 111s、块4 85s、块5 240s、块6 257s、块7 296s、**块8 1025s（最长）**、块9 351s、块10 622s、块11 175s、块12 82s、块13 83s、块14 69s、块15 79s、块16 69s、块17 65s、块18 70s、块19 71s、块20 66s、块21 58s、块22 11s。

已打印节流共 **37.0s**（stdout:783/858/861/864/884；代码仅打印 ≥1.0s 等待，故为下限）。

图注 10 块：job 合计 223s，墙钟 743s，间隔 520s（多为 provenance 视觉取证）。

## 3. 重复计算根因：targeted repair 为何重跑 body 1–20

**日志事实**：第 2 轮定向修复只定位 `body_0020` 与 `figure_captions_0001`（stdout:888），但 stdout:889–948 显示 body 1–20 全部再次“开始翻译/校验通过”；body_0021/0022 与图注 2–10 显示 `Reusing verified chunk`（:949–951, :955–963）。

**job 实证**：定向修复期新增 20 个 translator job（body_0002…body_0020 共 19 个 + figure_captions_0001_r1），**body_0001 无新 job**。body_0020 强制修复 job `cli-857fd294`（00:20:22–00:22:49，147s，input_signature 变为 "avoid" 签名）；图注修复 job `cli-60b79bd5`（83s）。

**代码级原因链**：`worker_orchestrator.py:8470–8638`（逐句修复 → chunk 目标抽取 → `_translate_text_asset(forced_chunk_ids=…)` → manifest 回写）；复用判定 `:4321–4383` 要求 `old.output_sha256 == 实际文件 sha256`。`chunks_manifest.json` 中 **body_0001…body_0020 的 output_sha256 与实际 .zh.md 哈希全部不等**（如 body_0002 记录 3a017767… vs 文件 84465a82…），而 body_0021/0022 与全部图注相等。因此 1–20 跳过复用被重跑，21–22 与图注 2–10 复用。

body_0001 无新 job 却打印翻译：`opencode_cli_runner.py:1091–1134` 的 `_find_active_worker` 重连同 slot/签名/会话的已完成 job `cli-66c0f1ec…`（产物 mtime 23:52:51 佐证）。此项为代码+文件时间推断，日志无显式行，置信度中等。

强制修复后 `:8608–8638` 回写 full_translation.md、manifest body_chunks、full_translation_sha256、figure_captions_zh.md 与 identity map；最终 reviewer 输入签名固化为 `translation_review_job.json`（`5c3585fb…`, review_round=3）。

## 4. 67 次调用分布

| 角色 | 调用 | job 时间戳合计 | final_report duration | tokens (in/out) |
|---|---:|---:|---:|---:|
| translator | 59 | 5951.0s | 5831.847s | 637232 / 91629 |
| reviewer | 5 | 1016.0s | 1044.516s | 572591 / 14665 |
| writer | 3 | 351.0s | 354.766s | 45629 / 8812 |
| 合计 | **67** | **7318.0s** | 7231.129s | 1255452 / 115106 |

全部 `iceman-contributor-free`、`state=completed`、`exit_code=0`、估算费用 $0。口径差异（reviewer +28.5s、translator −119.2s）精确边界不可从现有文件确定，以 job 时间戳为主口径。

## 5. Reviewer 4 轮 + 1 次证据分类

| 轮次 | job | 区间 | 秒 | 结果/动作 |
|---|---|---|---:|---|
| 第1轮 r0 | cli-2f610047… | 23:42:39–23:46:59 | 260 | FAIL → 逐句修复 6 替 2 删（body_0002/0015/0019） |
| 第2轮 r1 | cli-8d3310bd… | 23:49:52–23:52:47 | 175 | FAIL → 逐句修复 4 删（body_0001/0003）+ 定向修复目标 body_0020 / caption_0001 |
| 第3轮 r2 | cli-d925fbb2… | 00:24:39–00:28:09 | 210 | FAIL → 最终修复后复审（1 替 4 删） |
| 证据分类 r3_a1 | cli-f9d200ff… | 00:28:09–00:28:34 | 25 | iss_004 CONFIRMED |
| 第4轮 r3 | cli-0b1027d9… | 00:29:24–00:35:10 | 346 | **FAIL**，触发 RuntimeError |

逐句修改 vs chunk 级目标不同的原因：逐句修复（`_apply_sentence_level_review_repairs`）只在有精确引文+行号时做外科修改；chunk 级目标（`_extract_translation_review_issues`）按 chunk id/图号/唯一引文把剩余 finding 映射到整块，作为 `forced_chunk_ids`。两者输入不同，故修改块不同。r0/r1 原始报告被覆盖，无法恢复逐条 issue 原文。

## 6. 53 分钟评审窗口拆分（3151s）

| 组成 | 秒 | 占比 |
|---|---:|---:|
| 有效 Worker 调用墙钟 | **2609** | 82.8% |
| ├ Reviewer 4 轮 + 证据分类 | 1016 | 32.2% |
| ├ 定向修复 Translator（19 body + 1 caption） | 1389 | 44.1% |
| ├ 第1轮逐句修复（6 job） | 160 | 5.1% |
| └ 第3轮逐句修复（1 job） | 44 | 1.4% |
| 调度/进程/溯源间隔 | 542 | 17.2% |
| 窗口内已打印节流 | 1.5 | 0.05% |

“有效模型调用时间”为 Worker 作业墙钟（含进程启动/CLI 会话/轮询），不等于纯推理时间；无法进一步拆分。2100s 正文块间与 520s 图注块间中，provenance 视觉取证 vs 纯调度空闲无法精确拆分。

## 7. 时间账本总表

| 阶段 | 区间 | 墙钟秒 | 主 Worker 秒 | 其它/间隔 |
|---|---|---:|---:|---:|
| 启动/预检/下载/PDF/上传 | 21:41:51–21:44:14 | 143 | 0 | 143 |
| 正文首轮（与 3 Writer 并发） | 21:44:14–23:28:23 | 6249 | body 4135 + writer 351（并发不叠加） | 2100 |
| 间隔 | 23:28:23–23:28:28 | 5 | 0 | 5 |
| 图注首轮 | 23:28:28–23:40:51 | 743 | 223 | 520 |
| 复审准备 | 23:40:51–23:42:39 | 108 | 0 | 108（含节流 1.5） |
| Reviewer/修复闭环 | 23:42:39–00:35:10 | 3151 | 2609 | 542 |
| 收尾落盘 | 00:35:10–00:35:19.228 | 9 | 0 | 9 |
| **合计** | | **10408** | **7318** | — |

## 8. 不确定性

1. job.json 时间戳仅到秒；`final_report.duration_seconds` 与时间戳合计口径不一致，精确边界不可确定。
2. 节流 ≥1.0s 才打印，37.0s 为下限。
3. body_0001 第二次翻译为重连旧 job 的推断，无显式日志。
4. r0/r1 原始报告被覆盖，无法恢复逐条 issue。
5. provenance 视觉取证调用不在 67 个 CLI job 内，无法精确计入。
6. 本分析基于 HEAD `ce5bef7`（含证据提交），`d4adde1` 为其祖先，代码状态一致。
