# Issue #34 NO-GO 报告：缺少兼容集成工作树，未启动恢复

## 结论

**立即 NO-GO，未执行任何恢复，未启动 BAT，未创建/修改任何文件或配置。** 按 issue 要求的前置门，本地不存在同时包含下列三项的兼容集成工作树/分支：

1. 上次 BAT 基线 `c5a30b9954ed8090fde38bca596b5966535ebeef`（Issue #26 / PR #27 流程修复）；
2. PR #30 项目级动态模型目录 / 完整 Provider ID 路由（HEAD `047b7f2422eed3b5f70ab3f78ecaaa4139461883`）；
3. PR #33 的 `capabilities.input` / legacy `modalities.input` 识别、Provider-qualified registry 匹配与动态视觉候选选择（HEAD `f9be6131b0cbe286a7fc539305ab9bcada4cdb0f`）。

未 checkout PR #33、未 cherry-pick / merge / 复制代码、未自行开发、未回退运行旧版。

---

## 1. 原工作区保护（只读核实）

| 项 | 值 |
|---|---|
| 路径 | `E:\Agent\WeChat` |
| 分支 | `fix/numeric-mismatch-pdf-vision-recovery-20261129` |
| HEAD | `4966166c5a696fb15bee5d0c28c084b8fdbdc11a` |
| `git status --short` 计数 | **77**（与 issue #28 收尾时一致，未 reset/clean/stash/覆盖/删除/批量格式化） |

## 2. 旧 run 核实（唯一匹配，归属正确）

run_id `20261201T093908-523ab243`：

- 运行目录唯一：`E:\Agent\WeChat_issue26_qa\data\daily_runs\2026-12-01\research_subscription\20261201T093908-523ab243`
  （在 worktree 的 `data/daily_runs` 全量递归检索，仅此一处）。
- `run_manifest.json`：`schema_version=1`、`run_id=20261201T093908-523ab243`、`account_key=research_subscription`、`controller_run_id=20261201T093908-a0f3579e`、`update_appmsgid=null`、`force_fresh_harvest=false`。
- `run_state.json`：`run_id` 一致、`status=FAILED`，`WRITER_AND_REVIEW.status=FAILED`（attempt=2）、阶段 1–5 checkpoint 为 `COMPLETED` 且各自记录 SHA。
- 无同账号运行的 BAT / Pipeline / Worker / run lease / 未决草稿保存进程（进程与 lease 检索均为空，唯一命中的 powershell 进程是本次只读核验自身）。
- 原运行产物未被修改。

## 3. 兼容集成前置门：失败（核心证据）

### 3.1 全量分支血缘矩阵

对仓库内全部 **43 个** ref（本地 heads + remotes）做 `merge-base --is-ancestor` 判定，含目标基线的分支共 4 个，**没有一个同时含 PR #30 与 PR #33**：

| ref/分支 | SHA | 含 c5a30b9 | 含 PR30 | 含 PR33 |
|---|---|---|---|---|
| `fix/issue-26-no-citation-markers-three-repair-handoff` | `c5a30b9` | Y | N | N |
| `origin/fix/issue-26-no-citation-markers-three-repair-handoff` | `c5a30b9` | Y | N | N |
| `diagnostics/issue28-research-bat-20261201` | `e938f2e` | Y | N | N |
| `origin/diagnostics/issue28-research-bat-20261201` | `e938f2e` | Y | N | N |
| `origin/fix/issue-29-opencode-project-model-catalog-20261201` | `047b7f2` | N | Y | N |
| `origin/diagnose/issue31-local-model-routing-20261201` | `971ffb4` | N | Y | N |
| `origin/fix/issue-32-dynamic-vision-candidates-20261201` | `f9be613` | N | Y | **Y** |
| 其余 36 个 ref | — | N | N | N |

`COMPATIBLE_FULL = 0 个`。仓库 tags 为 0，未 fetch 到 pull refs，不存在隐藏的集成版本。

### 3.2 分叉规模（与 issue 描述一致）

- `merge-base(c5a30b9, f9be613)` = `953f84d6bcf0a7fbd1f9cc42f309c313e251fbc7`
- BAT 基线侧领先 **134** commits；PR #33 侧领先 **10** commits（PR #33 = PR #30 的 6 commits + 4 个 Vision commits）。
- 结论：PR #33 分支**不能**直接替代上次 BAT 运行分支，issue 的告警成立。

### 3.3 代码级依赖缺口（只读比对）

- 基线 `c5a30b9` 的 `scripts/opencode_model_router.py` 仍是静态 allowlist/preference 排序（`allowed_model_ids` / `preferred_model_ids` / `model.get("id")`），**没有** PR #30 的项目级动态目录与 Provider-qualified 路由字段。
- 基线 `c5a30b9` 的 `scripts/pdf_vision_fallback.py` 只读 `model.get("modalities")["input"]`（docstring 与 L93/L94）。PR #33 在该文件新增 `capabilities.input` 判定 + legacy `modalities.input` 回退（L106–L111）+ 动态视觉候选选择与 outcome 历史；连带 `tests/test_pdf_vision_model_selection.py`。
- `git diff c5a30b9 f9be6131 -- scripts/opencode_model_router.py scripts/pdf_vision_fallback.py` = 2 文件、+305/−28 行。即：直接跑 PR #33 会丢掉 issue #26/PR #27 的全部后续流程提交；在基线上跑则会缺少 Vision 修复。

## 4. 因此未做的事（合规性）

- 未启动 `Run_WeChat_Drafts_Research.bat`，未调用任何精确恢复入口，未新建 run、未重跑已完成阶段。
- 未 checkout PR #33、未 cherry-pick / merge / 复制代码、未自行开发、未修改产品代码/测试/BAT/配置/Agent Prompt、未合并 PR、未发布。
- 未修改原工作区，未修改原 run 产物，未生成草稿（旧草稿 `100001054`、`100001070` 未触碰）。
- 未修改模型策略/用户配置/历史注册表。

## 5. 各验收项状态（因 NO-GO 无法完成）

| 验收项 | 状态 |
|---|---|
| `DRAFT_SAVED` + `verified_draft` | **未执行**（不能声称） |
| 新 AppMsgId | 无 |
| Reviewer 实际调用次数/结果 | 未知（未运行），不得声称 |
| Vision selector 分阶段候选计数 | 未知（未运行），不得声称 |
| 引用编号审计 / 化学方括号保留 | 未执行（沿用 issue #28 部分证据，非本次结论） |
| 发布/群发/定时 | 未发生 |

## 6. 建议（需授权，非本地 Agent 可执行）

由维护者创建一个兼容集成分支，使同一棵树同时包含 `c5a30b9`（或其后代）的 Issue #26/PR #27 流程修复、PR #30 `047b7f2`、PR #33 `f9be613`，在 PR #33 基础上解决 134 commits 的分叉（例如把 PR #33 的 `pdf_vision_fallback.py` / Vision 选择逻辑移植/重做到 BAT 基线之上，并让 Vision 种子匹配更新后的 router 输出）。分支就绪后，可用本 issue 的同一 run 做恢复验收。

## 7. 证据清单（本分支 `evidence_issue34/`）

`NO_GO_REPORT_20261201.md`（本文件）、`git_ref_containment_matrix.txt`（43 ref 血缘矩阵）、`run_manifest.research_subscription.json`（旧 run manifest 副本）。