# DOI 重选译文缓存门禁修复、混合提交来源追溯与失败归因报告

- **日期**：2026-11-28
- **分支**：`fix/reviewer-contract-authority-glossary-20261128`
- **前置提交**：`abdbce63e07fc12ad155aa0ec9f226bba627f264`

---

## 一、译文缓存审核绕过修复（Part A & B）

1. **原缺陷**：`_prepare_slot_literature_if_needed()`（`scripts/run_daily_draft.py`）曾以 `tm.get("review_status") != "FAIL"` 直接判定缓存有效并提前 `return`，可能放行 `pending`、`in_progress`、`complete=False`、缺失 `review_status` 或 SHA 不匹配的未审核译文。
2. **修复方式**：
   - 删除 `_prepare_slot_literature_if_needed()` 中自定义的 `has_valid_translation` 旁路判断；
   - 仅保留：`harvest_by_doi(new_doi)` → 校验/提取 `full_paper_bundle.json`（含 DOI 一致性校验）与 `full_text_extracted.md` → 加载运行时模型路由 → **始终调用正式 `run_full_translation_worker()`**，由 `worker_orchestrator.py` 现有完整缓存判据决定是否复用或继续翻译与 Reviewer 审核；
   - 仅当 `tr_res.get("success")` 为真时继续撰稿，否则显式抛错触发 `_restore_slot_artifacts()`。
3. **新增测试**：`tests/test_dedup_reselection_doi_harvest.py`（16 项全部通过），覆盖 `pending/in_progress`、缺失 `review_status`、`PASS/complete=True`、`FAIL`、正文/图注 SHA 不匹配、`success=False` 恢复及 `success=True` 正常完成。

---

## 二、`abdbce6` 混合提交中额外修改的来源追溯（Part C）

在执行上次定向修复前（`2026-11-28T21:21:30`），对 `953f84d` / `1d69606` 工作区执行 `git diff --stat` 已实测存在 19 个预存未提交修改文件，其中包括：
- `scripts/run_daily_draft.py | 1089 ++++++++++++++++++++++++++---`（磁盘修改时间 `2026/11/24 18:24:23`）
- `scripts/literature_harvester.py | 90 +++`

在提交 `abdbce6` 时因 `git add` 整文件暂存，上述预存本地修改被一并纳入提交（`1089 + 81 = 1170` 行、`90 + 177 = 267` 行）。逐项来源核验如下：

| 额外改动项 | 是否修复前已存在于本地工作区 | `task-2613` 是否实际执行 | 证据 |
|---|---|---|---|
| **Writer 后去重与重选** (`_run_stage6_dedup_cycle`, `[Writer 后去重校验]`, `[Dedup 重选]`) | **是**（`2026/11/24` 预存） | **是，已实际执行** | `logs/launcher/20261128T212436-research_subscription-14088.log` 第 103–104 行 |
| **Candidate pool 统计与 `TopicRotator v3.0`** | **是**（`2026/11/24` 预存） | **是，已实际执行** | 同上日志第 105–106 行（`[TopicRotator v3.0]`, `[Candidate Pool Stats]`） |
| **全分类选题回退** (`full-taxonomy fallback`) | **是**（`2026/11/24` 预存，见 `1089` 行 diff） | **未触发**（`task-2613` 在 `offset=0` 命中候选） | 日志第 106 行 `offset=0, accepted=1`；代码已在工作区但无法从 git 历史逐行还原 pre-`abdbce6` 细节（**预存来源已证，未执行分支按未运行记录**） |
| **Candidate reservation / run lease** (`reserve_bundle_candidates`) | **是**（`2026/11/24` 预存，见 `1089` 行 diff） | **来源/触发未在日志直接打印**（`task-2613` 在 `_prepare_slot_literature_if_needed` 抛错终止于 `reserve_bundle_candidates` 之前） | `run_daily_draft.py:1925` 位于失败点 `1905` 之后；精确 pre-`abdbce6` 行级演化**来源未能证明** |
| **RSS/OpenAlex 二级来源增强** (`_fetch_rss_source_pool`, `_fetch_openalex_secondary_items`) | **是**（`2026/11/24` 预存，见 `1089` 行 diff） | **未在日志独立打印** | 预存存在于 `run_daily_draft.py`；精确 pre-`abdbce6` 行级演化**来源未能证明** |
| **WebVPN heartbeat 状态复用、401/403 与认证失效** | **是**（`90` 行预存 diff 于 `literature_harvester.py`） | **未触发**（`task-2613` 复用了阶段 3 `SOURCE_ACQUISITION` 检查点） | 日志第 18 行 `Reusing verified source-acquisition checkpoint` |

---

## 三、三项去重测试失败与两项 Browser 测试失败归因（Part D）

1. **`tests/test_single_slot_dedup_recovery.py::test_run_stage6_dedup_cycle_single_slot_dup[1]`**
   - **Traceback**：`tests/test_single_slot_dedup_recovery.py:233: AssertionError: assert '_New' in '最新相关文献翻译与精读 — 绿氢与水电解制氢'`
   - **归因**：**旧测试 Mock 未适配预存的新版候选校验/回退逻辑**。测试中的 `fake_select` 返回 `{"slot": 1, "topic_name": "Topic_1_New", "doi": "10.1000/init", "pillar_id": "p1"}`（缺少 `literature_translation` 栏目或 `domain_tag` 等字段），导致 `offset 0..7` 均未通过 `_validate_slot_candidate(1, chosen)`，最终落入预存的 `full-taxonomy fallback` 选出真实分类主题。
2. **`tests/test_single_slot_dedup_recovery.py::test_run_stage6_dedup_cycle_multi_slot_sequential_conflict`**
   - **Traceback**：`tests/test_single_slot_dedup_recovery.py:256: AssertionError: assert '_Fresh' in '最新相关文献翻译与精读 — 绿氢与水电解制氢'`
   - **归因**：**同上**。Slot 1 在 `fake_select` 中缺少字段而触发 `full-taxonomy fallback`（Slot 3 则在 `offset=0` 正常接受）。
3. **`tests/test_prewriter_dedup.py::test_full_taxonomy_fallback_finds_candidate_beyond_8_offsets`**
   - **Traceback**：`tests/test_prewriter_dedup.py:87: KeyError: 'domain_tag'`
   - **归因**：**旧测试 Mock 与当前去重调用路径未对齐**。测试仅 monkeypatch 了 `rdd.check_upstream_candidate_duplicate`，而 `_select_candidate_for_slot()`（`run_daily_draft.py:1505`）实际调用 `_call_upstream_dedup()`（且在此前先经过 `_enrich_secondary_slot_with_source()`），导致 `offset=0` 即接受了 `DupPillar — DupDom`（`ACCEPTED: 1`），未触发 `full-taxonomy fallback`，返回的字典不含 `domain_tag`。
4. **`tests/test_multi_draft_builder.py` 两项 `.nth()` 失败**：
   - `test_session_uses_configured_edge_profile_and_verifies_account` 与 `test_wrong_account_fails_closed_and_closes_profile` 报错 `account_name_selector_invalid_or_unreadable`，因 `_FakeLocator` 缺少 Playwright 标准方法 `.nth(idx)`，**不影响真实 Browser / Playwright 生产路径**。
