# Working Copy Baseline & Numeric Vision Recovery Gap Report (2026-11-29)

## 1. Git Branch, HEAD & Remote Sync

- **Repository**: `Tuzhidingdong/WeChat_control` (`E:\Agent\WeChat`)
- **Current Branch**: `fix/reviewer-contract-authority-glossary-20261128`
- **Local `HEAD`**: `fb83d69a6108420acabb6b0e4a580e4db1afa9e3`
- **`origin/fix/reviewer-contract-authority-glossary-20261128`**: `fb83d69a6108420acabb6b0e4a580e4db1afa9e3` (in sync at commit `fb83d69`)
- **Recent Commits**:
  - `fb83d69` `fix(dedup): enforce full translation_worker cache gate and document provenance`
  - `abdbce6` `fix(dedup): implement exact harvest_by_doi and fix slot literature preparation`
  - `1d69606` `fix(authority): require job_id to be a non-empty string in translation_review_job.json`

## 2. Local Working Copy vs GitHub Differences (Preserved Intact)

No `git reset`, `git clean`, or destructive overwrite was performed.

- **Tracked Modified Files (17 files, +4950 / -627)**:
  - `Run_WeChat_Drafts.bat`, `config/topics_taxonomy.json`, `scripts/Run_WeChat_Drafts.ps1`, `scripts/analytics_collector.py`, `scripts/browser_control.py`, `scripts/collections.py`, `scripts/dedup_checker.py`, `scripts/literature_pdf_extractor.py`, `scripts/multi_draft_builder.py`, `scripts/native_collection_assigner.py`, `scripts/pipeline_resume.py`, `scripts/render_wechat.py`, `scripts/run_autonomous.py`, `scripts/topic_rotator.py`, `scripts/translation_validator.py`, `scripts/windows_launcher.py`, `tests/test_autonomous_controller.py`.
- **Untracked Local Modules & Artifacts**:
  - Includes `scripts/worker_lifecycle.py`, `scripts/scientific_protection.py`, `scripts/attempt_ledger.py`, `scripts/document_ir.py`, `scripts/provenance_gate.py`, `scripts/local_worker_supervisor.py`, `config/pipeline_features.json`, `docs/reports/...`, `outputs/`, `reports/`, and local test files.
- **Target Orchestration & Vision Modules**:
  - `scripts/worker_orchestrator.py` and `scripts/pdf_vision_fallback.py` have **zero uncommitted diff** against `fb83d69a6108420acabb6b0e4a580e4db1afa9e3`.

## 3. Required Modules & Interfaces Verification

- `scripts/worker_lifecycle.py`: **Present** (`Test-Path` = `True`)
  - Verified interfaces: `new_attempt_id`, `ReconciliationDecision`, `is_proven_pre_submission_error`, `reconcile_chunk_intent`, `reconcile_dead_no_output_attempt`, `_scan_local_cli_jobs_with_status`, `_scan_local_cli_jobs`, `_scan_diagnostics_pre_submission`.
- `scripts/scientific_protection.py`: **Present** (`Test-Path` = `True`)
  - Verified interfaces: `MatchResult`, `ProtectedItem`, `ProtectionManifest`, `PlaceholderCheckResult`, `protect_high_risk_identifiers`, `restore_and_verify_placeholders`, `normalize_scientific_token`, `compare_scientific_entities`.
- `scripts/translation_validator.py`:
  - `validate_translation_chunk_v2` **Present** (`L634-655`): verifies/restores L1 placeholders via `restore_and_verify_placeholders` and delegates to `validate_translation_chunk`.
  - Numeric validation failure codes emitted by `validate_translation_chunk`: `NUMERIC_MISMATCH`, `PERCENTAGE_MISMATCH`, `SCIENTIFIC_NOTATION_MISMATCH`, `UNIT_MISMATCH`.

## 4. Confirmed Root Gap Before Fix

1. **Sub-chunk path (`scripts/worker_orchestrator.py`)**: `_try_vision_recovery` is only invoked when `is_corrupt_src` (`detect_pdf_extraction_corruption(sub_text)`) returns `True` (`L1865`), or on retry if `is_corrupt_src` was true (`L2040`). Numeric failures (`NUMERIC_MISMATCH`, `PERCENTAGE_MISMATCH`, `SCIENTIFIC_NOTATION_MISMATCH`, `UNIT_MISMATCH`) on clean-looking PyMuPDF text with sticky citations/subscripts (e.g. `cm−2.20`, `water.21`) bypass PDF vision recovery completely.
2. **Initial & repair chunk paths (`scripts/worker_orchestrator.py`)**: When `_run_candidate_pass` (`L2822`) and the chunk/repair validation loops (`L4011+`) fail with a numeric mismatch code, there is no mandatory PDF vision recovery trigger, no unified `SOURCE_RECOVERY_REQUIRED` fail-closed state, and no idempotent chunk-level visual source reuse.
3. **Branching Plan**: Create a new independent branch `fix/numeric-mismatch-pdf-vision-recovery-20261129` from the current local baseline without modifying `main` or `fix/reviewer-contract-authority-glossary-20261128`.
