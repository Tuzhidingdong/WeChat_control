---
name: wechat-control
description: "Source-backed AI/science editorial research, Chinese WeChat article drafting, formatting, multi-article draft preparation, and OpenCode Worker orchestration. Use for repository development, diagnostics, and draft-only WeChat workflows. Never publish, schedule publication, or mass-send."
---

# WeChat_control — task router

This Skill is an entrypoint, not a request to read the whole repository.

## Load strategy
1. Read repository AGENTS.md and docs/REPO_MAP.md.
2. Select only the task-specific document(s) below.
3. Search for the relevant function/symbol, then inspect its implementation and the matching test. Do not load a large module or the entire test tree by default.
4. When working inside this repository, use root scripts/, tests/, config/, and docs/ as the active implementation. The copies under this Skill bundle are packaging snapshots and may be stale.

## Task routing
| Task | Read first |
|---|---|
| Overall system boundaries and flow | docs/ARCHITECTURE.md |
| New run, resume, checkpoints, Job recovery | docs/PIPELINE_RECOVERY.md |
| Windows BAT/PowerShell entrypoints | docs/WINDOWS_ONE_CLICK_CDP.md |
| OpenCode catalogue, role routing, paid-call guard | docs/MODEL_GOVERNANCE.md |
| Literature discovery, PDF extraction, full-text translation | docs/RESEARCH_ENGINE.md |
| WeChat editor/browser automation | docs/BROWSER_AUTOMATION.md |
| Draft save, idempotency, collection and media correctness | docs/DELIVERY_SAFETY.md |
| Editorial selection and channel strategy | docs/EDITORIAL_GROWTH_STRATEGY.md |
| Operational procedures | docs/WECHAT_OPERATIONS.md |

For a local recovery/acceptance task, use the exact run ID and follow the read-only inventory and stop conditions in docs/PIPELINE_RECOVERY.md before any execution.

## Non-negotiable boundaries
- Draft preparation and verified draft read-back are distinct from public publication. This Skill supports draft-only workflows.
- Never publish, mass-send, or schedule publication. Do not trigger real account operations unless the user explicitly authorizes the exact run/action and all required confirmation gates are satisfied.
- Never silently replace a failed resume with a fresh run or infer a target from the date/latest record.
- Keep Writer, Translator, Reviewer, deterministic extraction, and validation responsibilities separate. Do not weaken evidence, hash, identity, numeric, source, or Reviewer gates to make a run appear successful.
- Protect live account state, browser profiles, credentials, checkpoints, and user worktrees.
