# PR #50 / Issue #49 — Windows 原生环境验收报告

- 验收对象 PR：#50 — `feat: remember quality-verified model preference per task scope`
- 固定 PR HEAD SHA：`d05d37166bd06f32835f5ba91f22e217ede840f8`（与任务评论要求完全一致；任务创建后 HEAD 未变化）
- PR base（PR #48 head）：`9e0275e033b337632a36178bba148c16de7d2900`
- 验收日期：2026-12-02（Windows 10 Enterprise G，本机 SC-202207011221）
- 证据分支：`evidence/pr50-windows-lock-acceptance-20261202`
- 复现脚本与原始日志：`evidence/pr50_windows_lock_acceptance_20261202/`

---

## 1. 环境与检出

### 1.1 Windows / Python 环境（全部实际记录，非替代值）

| 项 | 值 |
|---|---|
| OS | Microsoft Windows 10 企业版 G，10.0.19044，UBR 7725（x64） |
| `os.name` | `nt`（确认走 `msvcrt.locking` 分支，非 WSL/Linux/CI 替代结果） |
| Python | `D:\Anaconda\python.exe`，CPython **3.12.4**（MSC v.1929, 64-bit） |
| `msvcrt.locking` | 可调用（`True`） |
| 其他 3.10–3.13 版本 | 无。本机仅 `C:\Python34`（3.4，过老，未使用）；`py` launcher 无版本列表。因此**本机唯一可用的 3.10–3.13 解释器即生产版本 3.12.4**，覆盖要求满足 |
| git / 网络 | `github.com` 直连被重置（Connection reset）；`api.github.com` 与 `codeload.github.com` 可达 |

### 1.2 固定 SHA 的真实检出方式

本机 `git fetch github.com` 不可用，因此采用等价且可验证的检出路径（未改动任何既有分支/worktree）：

1. 只读检查对象库来源 `E:\Agent\WeChat_issue24_validation_20261130`：含 base `9e0275e`，**不含** PR HEAD（符合预期，未做任何修复/reset）。
2. `git clone --no-checkout --no-hardlinks` 至 `%TEMP%\WeChat_pr50_windows_qa_20261202`（C/TEMP 与 E 盘跨卷，硬链接失败属预期，已改用完整复制）。
3. 本地缺少 `d05d371`，仅按任务允许从 GitHub 取 PR 内容：经 `codeload` 下载该 SHA 的 tar.gz，解包入临时仓库；3 个被 `.gitignore` 覆盖但被跟踪的文件（`config/collections.json`、`data/autonomous_runs/.gitkeep`、`.agents/skills/wechat-control/.env.example`）用 `add -f` 补齐。
4. **树 SHA 校验**：`git write-tree` = `af6f1c421a0a48d9936e5bc14cef5712c6c1def6`，与 GitHub API 记录的 PR HEAD `commit.tree.sha` **完全一致**。
5. **commit 对象重建**：经 API 获取 15 个提交的元数据，逐 commit 重建对象（修正了 API 的 UTC 归一化时区偏移为 `+0800`），全部 15 个重建 commit SHA 与 GitHub 真值逐一匹配；`update-ref` 后 `git rev-parse HEAD` = `d05d37166bd06f32835f5ba91f22e217ede840f8`，detached，`git status` 干净。
6. 结论：临时验收仓库的**文件内容与 PR HEAD 逐字节等价**（树 SHA 相同），可代表 PR HEAD 验收。

临时验收仓库：`C:\Users\Administrator\AppData\Local\Temp\WeChat_pr50_windows_qa_20261202`（detached @ `d05d371`）。

### 1.3 工作区保护核验

| 要求 | 核验结果 |
|---|---|
| 不改 `E:\Agent\WeChat`（77 项未提交修改） | 全程未 checkout/reset/clean/切分支；终态复检仍为 **77 项**、分支仍为 `fix/numeric-mismatch-pdf-vision-recovery-20261129` |
| 不触碰 `E:\Agent\WeChat_issue26_qa` | 仅确认目录存在，未枚举、未停止/重启其任何进程 |
| 不使用 `E:\Agent\WeChat_issue24_validation_20261130` 之外的既有目录跑测试 | 测试只在两个 TEMP 检出（head/base）中进行 |
| 压力数据不写入项目真实 `data/runtime` | 全部压力测试根目录：`%TEMP%\WeChat_pr50_stress_20261202\*` |
| 不清理任何既有用户目录 | 未删除/清理任何既有目录、worktree、文件、分支 |

---

## 2. 基础专项测试（PR #50 必需验收对象）

在 `%TEMP%\WeChat_pr50_windows_qa_20261202`（detached @ d05d371）执行：

```
python -m compileall -q scripts tests          → exit 0（日志 logs/compileall.log）
python -m unittest discover -s tests -p "test_dynamic_model_success_preference_issue49.py" -v
```

**16 / 16 全部通过，`Ran 16 tests in 0.203s`，`OK`，exit 0**。逐项：

| # | 测试 | 结果 |
|---|---|---|
| 1 | test_missing_state_preserves_the_existing_order | ok |
| 2 | test_last_success_is_first_within_free_tier_and_keeps_fallback_order | ok |
| 3 | test_paid_success_never_moves_a_paid_model_ahead_of_free_models | ok |
| 4 | test_role_and_task_scopes_are_isolated | ok |
| 5 | test_profile_scope_isolated | ok |
| 6 | test_unknown_fields_in_existing_state_are_not_carried_forward | ok |
| 7 | test_expired_records_are_ignored | ok |
| 8 | test_corrupt_and_unknown_schema_files_fall_back_to_static_order | ok |
| 9 | test_model_removed_from_current_route_is_never_reintroduced | ok |
| 10 | test_unavailable_or_unpriced_candidate_is_not_promoted | ok |
| 11 | test_cooldown_blocks_dynamic_promotion | ok |
| 12 | test_active_job_bypasses_dynamic_preference_and_keeps_original_candidate_list | ok |
| 13 | test_disabled_feature_toggle_keeps_static_order | ok |
| 14 | test_unverified_or_unsupported_success_cannot_be_written | ok |
| 15 | test_success_count_and_audit_fingerprints_are_persisted | ok |
| 16 | test_cross_process_writes_do_not_lose_independent_scopes | ok |

对应验收清单：实时授权候选内提升/不重入移除模型/层级内提升且免费在前/静态 preferred 与 fallback 次序/unavailable·unpriced·cooldown 不提升/过期·损坏·未知 schema 回退/toggle=false/未过门禁不写入/active Job 绕过/`selection_reason`（含 `last_success`、`static_preferred`、`catalog_order`、`cost_order`、`cooldown_skip`）均有专项测试覆盖并通过。

---

## 3. Windows 跨进程锁压力测试（本次重点）

框架（可复现，见证据目录）：`stress_run.py`（编排）+ `stress_worker.py`（写入子进程）+ `stress_reader.py`（原子性 reader 子进程）。所有 state 落在 `%TEMP%\WeChat_pr50_stress_20261202\runs_*\`，**未写入任何项目真实 `data/runtime`**。

### 3.1 对照组（writer↔writer，无并发 reader）—— 1 轮，全部 PASS

`python stress_run.py --worktree <qa> --rounds 1 --skip-reader`，exit 0：

| 场景 | 进程数 | 总写入 | 成功 | 耗时 | 结论 |
|---|---|---|---|---|---|
| A 不同 scope 并发 | 8 × 5 | 40 | 40 | 0.365s | 8 个 scope 全部保留，模型与计数精确 |
| B 同一 scope 并发 | 4 × 10 | 40 | 40 | 0.287s | `success_count=40`，精确无丢失；追加写入成功（锁已释放） |
| C profile 隔离 | 2+2 × 5 | 20 | 20 | 0.251s | research/guoke 各自模型正确 |
| D 原子完整性 | — | — | — | — | 无 `*.tmp` 残留；reader checks 不适用（未启动 reader） |

### 3.2 带并发 reader（A/B/C/D 同时压力）—— 3 轮完整数据

命令：`python stress_run.py --worktree <qa> --rounds 3`（reader 全程并发解析 state JSON）。

| 轮 | 场景 | 进程 | 总写入 | 成功 | 失败 | 耗时 | `torn_reads`（半截JSON/解码/坏schema） | reader 自身 open 失败（WinErr 5 共享违例） |
|---|---|---|---|---|---|---|---|---|
| 1 | A | 8 | 40 | 28 | 12 | 0.434s | **0** | 21 |
| 1 | B | 4 | 40 | 34 | 6 | 0.397s | **0** | 45 |
| 1 | C | 4 | 20 | 18 | 2 | 0.254s | **0** | 22 |
| 2 | A | 8 | 40 | 17 | 23 | 0.273s | **0** | 9 |
| 2 | B | 4 | 40 | 31 | 9 | 0.297s | **0** | 30 |
| 2 | C | 4 | 20 | 13 | 7 | 0.256s | **0** | 9 |
| 3 | A | 8 | 40 | 27 | 13 | 0.376s | **0** | 17 |
| 3 | B | 4 | 40 | 31 | 9 | 0.397s | **0** | 35 |
| 3 | C | 4 | 20 | 16 | 4 | 0.255s | **0** | 9 |

合计 **300 次写入：215 成功 / 85 失败（28.3%）**。reader 三轮共约 48,000 次解析：**JSON 解码错误 0、Unicode 错误 0、schema 异常 0**。

关键判读：

- **B 的 `success_count` = 34 / 31 / 31，与各自成功写入数逐一相等** —— 没有丢失增量、没有重复计数、没有半提交；失败均为整次写入被丢弃。
- **C 的 profile 零串号**：三轮读取结果均为 `research_subscription → provider/stress-research`、`guoke_lowcarbon → provider/stress-guoke`（失败检查仅因计数期望值 10 未达，非串号）。
- **锁行为**：所有进程 exit 0、无挂起；单次写入最大耗时 256ms（锁 deadline 20s 远未触及）；每轮 B 结束后追加写入均成功，证明锁正常释放。
- **原子写入**：三轮均无 `*.tmp` 残留；reader 从未读到半截 JSON。
- **85 次失败的根因（见 §4）**：`os.replace` 在并发 reader 持有该文件时抛 `WinError 5 (ERROR_ACCESS_DENIED)`，被 `record_model_success` 按“advisory 持久化失败”吞掉返回 `False`（不影响后续流程，符合“写入失败不阻断 Worker”的设计）。

---

## 4. 失败项：最小复现与根因证据（未 hot-fix，未改 PR #50 代码）

### 4.1 最小复现 A —— PR #50 真实代码路径（`repro_instrumented.py`）

monkeypatch `os.replace` 捕获异常后运行 `record_model_success` 200 次，同时 reader 并发解析：

- **65 / 200 次失败（32.5%）**，全部同一异常：

```
[WinError 5] 拒绝访问。: '<root>/data/runtime/opencode/.model_selection_state.json.<rand>.tmp'
                  -> '<root>/data/runtime/opencode/model_selection_state.json'
  winerror=5, errno=13 (EACCES), strerror='拒绝访问。'
```

- reader 20,012 次解析：`json_decode_errors=0, unicode_decode_errors=0, odd_content=0`（内容原子性成立），reader 自身 open 被拒 129 次（同为 WinError 5 共享违例）。

### 4.2 最小复现 B —— 纯 Python 标准库对照组（`repro_stdlib.py` + `stdlib_reader.py`）

不引用任何仓库代码，仅 `mkstemp → 写入 → fsync → os.replace`，200 次中 **32 次 WinError 5**（16%）；reader 28,831 次读取中 140 次 open 被拒。

### 4.3 根因结论

- 根因是 **Windows 文件替换共享语义**：当另一进程持有目标文件读句柄时，`os.replace`（MoveFileEx 替换）在替换窗口内返回 `ERROR_ACCESS_DENIED`。这与 PR #50 的业务逻辑无关（对照组 B 证明）。
- PR #50 的行为：`record_model_success` 捕获 OSError 并返回 `False`（源码 341-343 行注释 "Preference persistence is advisory and must never block the Worker flow"）——**不阻断、不崩溃、不产生坏数据，但该次偏好记录被静默丢弃**。
- 触发条件：存在**外部进程持续读取 state 文件**（或 reader 与 writer 高频交叉）。纯 writer 并发（进程内 msvcrt.locking 串行化）无此问题。
- 影响评估：偏好持久化是路由优化提示，丢失仅导致动态提升不发生，回退静态排序，不影响正确性；但在“外部并发 reader”场景下，动态偏好可能长期无法落盘（每次替换都被拒）。

### 4.4 是否阻断合并

**不阻断 PR #50 合并。** 理由：
1. 验收判据中的明文要求（多进程 writer 锁、同 scope 计数不丢失、profile 不串、JSON 原子写入稳定、锁可释放/无挂起）在 writer↔writer 语义下全部满足；
2. 该缺陷是 Windows 通用文件语义 + advisory 设计的已知取舍，非本 PR 引入的新逻辑错误（stdlib 对照组复现同现象）。

### 4.5 后续 hardening 建议（本任务不改代码，仅建议）

1. `os.replace` 对 `WinError 5` 做有限次数重试（带抖动）；
2. 或让 `load_success_preference` 的读取也走同一跨进程锁/或读取失败时静默回退默认排序（当前读取未持锁，reader 不阻塞 writer 替换亦不可行，属 Windows 语义）；
3. 或在文档中明示：外部进程不应长时间持有 state 文件句柄。

---

## 5. 路由 / Worker 兼容性回归（HEAD vs base 9e0275e）

方法：11 个与 `opencode_model_router` / Worker 候选排序 / active-resumed Job 最相关的测试文件，**在 PR HEAD 与 PR base 两个 TEMP 检出上分别用相同命令运行**，结果逐字节对比。

文件清单：`test_opencode_model_governance.py`、`test_pdf_vision_model_selection.py`、`test_problem_b_efficiency_fixes.py`、`test_dispatch_model_whitelist.py`、`test_worker_restart_recovery_issue41.py`、`test_worker_recovery_and_run_id_isolation.py`、`test_p0_lifecycle_closure.py`、`test_followup_20261124_fixes.py`、`test_cross_run_reliability_fixes_20261125.py`、`test_20261120_orchestrator_fixes.py`、`test_free_model_pool.py`。

### 5.1 unittest 口径（`discover -p <file>`）

**HEAD 与 base 的退出码、`Ran N` 数量、失败项名称全部一致**：

| 文件 | HEAD=base 退出码 | 说明 |
|---|---|---|
| test_opencode_model_governance | 1 | 21 tests：2 failures + 3 errors（既有基线） |
| test_pdf_vision_model_selection | 0 | 10 tests OK |
| test_problem_b_efficiency_fixes | 5 | pytest 风格函数，unittest 无法发现（0 tests） |
| test_dispatch_model_whitelist | 1 | 9 errors（既有基线，subtest 场景） |
| test_worker_restart_recovery_issue41 | 0 | 12 tests OK（active/resumed Job 恢复） |
| test_worker_recovery_and_run_id_isolation | 5 | 同上，pytest 风格 |
| test_p0_lifecycle_closure | 5 | 同上 |
| test_followup_20261124_fixes | 5 | 同上 |
| test_cross_run_reliability_fixes_20261125 | 5 | 同上 |
| test_20261120_orchestrator_fixes | 5 | 同上 |
| test_free_model_pool | 0 | 11 tests OK |

### 5.2 pytest 口径（同一 11 文件，同时覆盖 pytest 风格文件）

| 运行对象 | 结果 |
|---|---|
| PR HEAD `d05d371` | **16 failed, 75 passed, 3 subtests passed** |
| PR base `9e0275e` | **16 failed, 75 passed, 3 subtests passed** |

**失败列表逐字节一致**（governance 5、dispatch subtests 9、cross_run 1、orchestrator_fixes 1）。结论：**PR #50 未引入任何新的目标回归失败**；上述失败均为仓库既有基线（与 PR 描述中 47 errors/9 failures 的全仓基线口径一致，本任务按纪律未重跑全仓）。

---

## 6. 纪律事件记录（操作失误，如实报告）

1. 首次执行 `compileall` 与专项 unittest 时未设置工作目录，两条命令实际运行于被保护的 `E:\Agent\WeChat`。**已核验影响为零**：该工作区无 `test_dynamic_model_success_preference_issue49.py`（unittest 输出 `Ran 0 tests / NO TESTS RAN`），未写其 `data/runtime`；事后复检其 `git status` 仍为 77 项、分支未变。已在正确的 TEMP worktree 内以 `Set-Location` 内联锁定目录重跑全部测试。
2. 该失误发生在**测试类命令**上，未触碰受保护工作区的版本库状态；本报告所有引用数据均来自修正后的 worktree 内运行。

---

## 7. 结论

**`PASS_WITH_LIMITATIONS`**

- 通过项：Windows 原生 `msvcrt.locking` 多进程语义（writer↔writer）全部正确；同 scope 成功计数精确、无丢失无重复；Research/Guoke profile 零串号；JSON 原子写入在并发读写下从未出现半截 JSON / 解码错误 / schema 损坏（三轮约 4.8 万次并发读取为证）；无 `*.tmp` 残留；锁等待最大 256ms、无超时无挂起、可再次获取；专项 16/16 通过；路由/Worker 回归 HEAD 与 base 完全一致。
- 限制项（不阻断合并）：存在**外部进程持续读取 state 文件**时，Windows 上 `os.replace` 间歇性返回 `WinError 5`，导致偏好记录被 advisory 吞掉（实测丢弃率 16%–33%，取决于并发强度）；根因为 Windows 文件替换共享语义（纯 stdlib 对照组复现），非 PR #50 逻辑缺陷。建议后续按 §4.5 hardening。

### 交付物位置

- 本报告：`docs/reports/pr50_windows_lock_acceptance_20261202.md`
- 可复现脚本：`evidence/pr50_windows_lock_acceptance_20261202/`（`stress_run.py`、`stress_worker.py`、`stress_reader.py`、`repro_instrumented.py`、`repro_stdlib.py`、`stdlib_reader.py`）
- 原始日志与压力报告 JSON：`evidence/pr50_windows_lock_acceptance_20261202/logs/`、`stress_report_with_reader_final.json`
- 复现命令（在任意含 PR HEAD 代码的检出中）：
  ```
  python stress_run.py   --worktree <qa-worktree> --rounds 3          # 带 reader 三轮
  python stress_run.py   --worktree <qa-worktree> --rounds 1 --skip-reader   # 对照组
  python repro_instrumented.py --worktree <qa-worktree> --root <tmp> --attempts 200
  python repro_stdlib.py --root <tmp> --attempts 200
  ```