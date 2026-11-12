# WeChat_control Skill — Compatibility Entry

The canonical Skill specification is maintained at:

- .agents/skills/wechat-control/SKILL.md

This root file is retained for tools that discover SKILL.md at the repository root. Do not maintain a second independent set of workflow or model rules here. Read the canonical Skill and the linked documents under docs/ for the current project behavior.

Key project contracts:
- Global OpenCode Go calls use the shared live model catalogue, last-good cache, free-first routing, paid-call policy and usage ledger.
- Academic deep-read tasks preserve the deterministic literature acquisition/PDF extraction path and require a separate full-text Translation Worker.
- Writer and Reviewer are separate roles. Exactly one explicit Reviewer PASS is required before article assembly.
- Public publishing and mass-send remain separately authorized.

Detailed documents:
- docs/ARCHITECTURE.md
- docs/RESEARCH_ENGINE.md
- docs/MODEL_GOVERNANCE.md
- docs/PIPELINE_RECOVERY.md
- docs/ROADMAP.md
