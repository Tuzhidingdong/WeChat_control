# WeChat_control Skill — Compatibility Entry

The canonical Skill specification is maintained at:

- .agents/skills/wechat-control/SKILL.md

This root file is retained for tools that discover SKILL.md at the repository root. Do not maintain a second independent set of workflow or model rules here. Read the canonical Skill and the linked documents under docs/ for the current project behavior.

Key project contracts:
- Global OpenCode Go calls use the shared live model catalogue, last-good cache, free-first routing, paid-call policy and usage ledger.
- Academic deep-read tasks preserve the deterministic literature acquisition/PDF extraction path and require a separate full-text Translation Worker.
- Writer and Reviewer are separate roles. Exactly one explicit Reviewer PASS is required before article assembly.
- Public publication, scheduled publication and fan mass-send are prohibited in the supported workflow.

Detailed documents:
- docs/ARCHITECTURE.md
- docs/RESEARCH_ENGINE.md
- docs/MODEL_GOVERNANCE.md
- docs/PIPELINE_RECOVERY.md
- docs/ROADMAP.md


Current execution boundary:
- The supported autonomous entry point is `python scripts/run_autonomous.py`.
- It runs both accounts sequentially and creates drafts only.
- Never invoke publication, scheduled publication, fan mass-send, or external scheduling code.
- Worker artifact readiness and remote Job completion are separate states; never infer remote completion from a local file.
- Native collection assignment follows `下一步` → `更多设置` → `合集` → exact choice → confirm and read-back.
