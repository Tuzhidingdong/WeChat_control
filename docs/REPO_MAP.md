# Repository map and context-loading guide

This file is the navigation layer for agents. It describes where to look; it is not a replacement for the source code or task-specific contracts.

## Canonical sources

| Concern | Canonical location | Notes |
|---|---|---|
| Agent-wide constraints | AGENTS.md | Short, always-loaded rules only |
| Skill instructions | .agents/skills/wechat-control/SKILL.md | Task router; do not read the bundle recursively |
| Project landing page | README.md | Human-facing summary |
| Runtime implementation | root scripts/ | Active code for this repository |
| Tests | root tests/ | Active regression coverage |
| Runtime/config examples | root config/ and pyproject.toml | Never expose local secrets |
| Current technical/operational docs | root docs/*.md | Select by task using the table below |
| Historical snapshots | docs/archive/, docs/reports/ | Not current policy or implementation truth |
| Portable Skill bundle | .agents/skills/wechat-control/ | Copied distribution snapshot; may lag root code |

The root SKILL.md is a compatibility pointer. The canonical Skill entry is under .agents/skills/wechat-control/.

## Read by task — not by repository

| Task | Minimum first reads | Then inspect |
|---|---|---|
| Understand the system | docs/ARCHITECTURE.md | Only the entrypoint/module involved |
| Start or resume an autonomous run | docs/PIPELINE_RECOVERY.md, docs/WINDOWS_ONE_CLICK_CDP.md when Windows is involved | scripts/run_autonomous.py, scripts/windows_launcher.py, or the exact owning module |
| Worker dispatch, process/session state, recovery | docs/PIPELINE_RECOVERY.md, docs/MODEL_GOVERNANCE.md | scripts/worker_orchestrator.py, scripts/opencode_cli_runner.py; inspect only named functions |
| Model discovery, role routing, cost/paid-call controls | docs/MODEL_GOVERNANCE.md | Search root scripts/ for the specific route/API symbol |
| Literature acquisition, PDF extraction, translation | docs/RESEARCH_ENGINE.md | scripts/prepare_full_articles.py, scripts/literature_harvester.py, scripts/literature_pdf_extractor.py, and the relevant tests |
| Browser/editor interaction | docs/BROWSER_AUTOMATION.md | scripts/browser_control.py and the matching browser tests |
| Draft save, media, collection, idempotency | docs/DELIVERY_SAFETY.md, then docs/PIPELINE_RECOVERY.md for interrupted saves | The exact delivery adapter and its tests |
| Topic selection and analytics | docs/EDITORIAL_GROWTH_STRATEGY.md | Relevant configuration and the selected script/test |
| Windows BAT/PowerShell parameter path | docs/WINDOWS_ONE_CLICK_CDP.md | The relevant BAT, PowerShell bridge, launcher, and focused tests |

Do not read every document in a row if only one concern is being changed. A task should normally begin with one operational document, one or two implementation modules, and the matching test file(s).

## Large-file handling

Several modules and test files are intentionally substantial because they contain mature orchestration or regression evidence. Their size is not a reason to ingest them wholesale.

At the PR #58 baseline, the largest modules include:

- scripts/worker_orchestrator.py — about 584 KB
- scripts/prepare_full_articles.py — about 148 KB
- scripts/opencode_cli_runner.py — about 132 KB
- scripts/run_autonomous.py — about 112 KB
- scripts/run_daily_draft.py — about 111 KB
- scripts/pdf_vision_fallback.py — about 82 KB
- scripts/build_and_ingest_fresh_drafts.py — about 74 KB
- scripts/browser_control.py — about 66 KB

For these files:
1. Search first (for example, rg -n "function_or_class|error text" scripts tests).
2. Read the definition and immediate callers in bounded line ranges.
3. Read only the corresponding test(s), not the entire test directory.
4. Expand scope only when the call graph or failing test demonstrates a dependency.

Do not confuse documentation with implementation. Verify behavior in the active root code and tests; a comment or historical report alone does not prove current behavior.

## Reports and package copies

- LOCAL_SOURCE_SYNC_MANIFEST_20261129.md is a dated inventory, not a current source manifest or setup guide. Its archived copy is under docs/reports/archive/.
- Files under docs/reports/ are evidence/report artifacts. Read one only when the task references that report or needs its specific evidence.
- The .agents/skills/wechat-control/ subtree contains 40 bundled files copied from an earlier project snapshot. Root and bundle copies have diverged. For repository runtime changes, edit/test root files; update the bundle only for a deliberate Skill packaging/release.
- Do not perform broad synchronization of the bundle to root or root to bundle as a cleanup shortcut. Select the canonical file and preserve the runtime behavior.
