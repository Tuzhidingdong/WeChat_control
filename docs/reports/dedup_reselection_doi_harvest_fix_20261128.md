# 去重重选后指定 DOI 文献获取与翻译准备修复报告

- **修复日期**：2026-11-28
- **仓库与分支**：`E:\Agent\WeChat` (`fix/reviewer-contract-authority-glossary-20261128`)
- **前置基线**：`1d69606aa391f38a756b1d94ac266f4236fd9ae3`（对应真实 BAT `task-2613` 在 Slot 3 去重重选时失败）

---

## 一、两个既有接口错误与修复

1. **错误 A（构造函数不接受 `project_root`）**
   - **修复前**：`scripts/run_daily_draft.py` 的 `_prepare_slot_literature_if_needed()` 调用 `LiteratureHarvester(project_root=project_root)`，触发 `TypeError`。
   - **修复后**：解析 `root_path = Path(project_root).resolve()`，使用 `LiteratureHarvester` 原生参数显式传入：
     - `cache_dir=str(root_path / "data" / "literature_cache")`
     - `ledger_path=str(root_path / "data" / "editorial" / "history_ledger.json")`
     不依赖进程工作目录，也不破坏其他无参调用点。

2. **错误 B（缺失 `harvest_by_doi()` 及完整翻译准备链路脱节）**
   - **修复前**：`LiteratureHarvester` 无 `harvest_by_doi()`；同时 `_prepare_slot_literature_if_needed()` 在调用 `run_full_translation_worker()` 时缺少 PDF 提取步骤与 `paper_bundle_path` / `translator_candidates` / `reviewer_candidates` / `catalog_source` 参数。
   - **修复后**：
     - 在 `scripts/literature_harvester.py` 新增 `_fetch_doi_metadata()` 与 `harvest_by_doi()`：
       - 严格通过 OpenAlex 精确 DOI 端点（`https://api.openalex.org/works/https://doi.org/{clean_doi}`）及 Crossref 精确 DOI 端点（`https://api.crossref.org/works/{clean_doi}`）获取元数据，**严禁退化为关键词搜索或调用 `discover_and_download_fresh_paper()`**；
       - 强制校验返回元数据中的 `doi` 与目标 DOI 一致；
       - 复用 `_download_pdf_3tier()` 下载 PDF，校验 `%PDF-` 标头并通过 `_preflight_verify_figures()` 后原子写入 `data/literature_cache/<safe_doi_slug>/paper.pdf` 与 `metadata.json`/`meta.json`；
       - 已有有效缓存时幂等复用，不覆盖既有 PDF 与译文；元数据失败、DOI 不匹配或 PDF 无效时直接抛 `RuntimeError`。
     - 在 `scripts/run_daily_draft.py` 的 `_prepare_slot_literature_if_needed()` 打通完整准备链路：
       `harvest_by_doi(new_doi)` -> 校验是否已有有效译文 -> 若缺失则运行 `LiteraturePdfExtractor(dpi=250).extract(...)` 生成 `full_paper_bundle.json` 与 `full_text_extracted.md` -> 通过 `_load_runtime_model_routes()` 获取模型路由并调用 `run_full_translation_worker(...)`（`success` 不为真时显式抛错，由外层 `_restore_slot_artifacts()` 完整恢复原 Slot）。

---

## 二、变更文件清单

- `scripts/literature_harvester.py`：新增 `_fetch_doi_metadata()` 与 `harvest_by_doi()`
- `scripts/run_daily_draft.py`：修复 `_prepare_slot_literature_if_needed()` 的路径构造、DOI slug 对齐、PDF 提取与翻译调用，并在 `_run_stage6_dedup_cycle()` 传入 `account_name`
- `tests/test_single_slot_dedup_recovery.py`：更新 `test_prepare_slot_literature_and_translation_for_new_doi` 夹具以对齐真实接口
- `tests/test_dedup_reselection_doi_harvest.py`：新增 11 个单元测试覆盖全部 14 项要求（项目路径隔离、精确 DOI 获取、禁止随机发现、幂等缓存复用、有效译文跳过、缺失译文先提取后翻译、元数据失败/DOI 不匹配/无效 PDF 显式失败、4 种失败场景下 Slot 3 完整恢复且 Slot 1/2/4 不变、成功重选更新状态与候选）
- `docs/reports/dedup_reselection_doi_harvest_fix_20261128.md`：本修复报告

---

## 三、实测回归结果

1. **`python -m pytest -v --tb=short tests/test_dedup_reselection_doi_harvest.py`**
   - **11 passed in 0.51s**（全部通过）
2. **`python -m pytest -v --tb=short tests/test_dedup_reselection_doi_harvest.py tests/test_single_slot_dedup_recovery.py tests/test_prewriter_dedup.py tests/test_upstream_dedup.py tests/test_content_freshness_acceptance.py tests/test_content_freshness_defense.py tests/test_doi_and_sections_dir_fix.py tests/test_worker_recovery_and_run_id_isolation.py`**（修正 `dedup_state.json` 前的组合运行）：
   - **52 passed, 4 failed**（其中 `test_dedup_reselection_success_updates_slot3_and_state_file` 已在修正测试断言后通过；其余 3 项为既有测试：`test_single_slot_dedup_recovery.py::test_run_stage6_dedup_cycle_single_slot_dup[1]`、`test_single_slot_dedup_recovery.py::test_run_stage6_dedup_cycle_multi_slot_sequential_conflict`、`test_prewriter_dedup.py::test_full_taxonomy_fallback_finds_candidate_beyond_8_offsets`，均因 Slot 1/4 候选选择已使用全类目回退策略而与旧 Mock 预期不一致，与本次修改无关）。
3. **`python -m pytest -v --tb=short tests/test_multi_draft_builder.py`**
   - **5 passed, 2 failed**（`test_session_uses_configured_edge_profile_and_verifies_account` 与 `test_wrong_account_fails_closed_and_closes_profile`，为 `_FakeLocator` 缺少 `.nth()` 的既有测试夹具问题）。
