# Agent Context Index

Use this index to select context. Do not load every guide or recursively scan the repository.

## Read order

1. Read root AGENTS.md.
2. For WeChat tasks, read .agents/skills/wechat-control/SKILL.md.
3. Read only the one or two guides relevant to the task below.
4. For implementation, locate the specific root-level module and matching test. Do not read all of scripts/, tests/ or config/.

## Task routing

| Task | Read |
|---|---|
| Topic selection, source freshness, article originality, dedupe, account separation, article length | CONTENT_GOVERNANCE.md and, when useful, ../EDITORIAL_GROWTH_STRATEGY.md |
| Slot 1 paper deep-read, PDF evidence, figure extraction, caption fidelity | LITERATURE_WORKFLOW.md |
| Formula rendering, Chinese typography, figure captions, cover/media naming | FORMATTING_AND_MEDIA.md |
| Writer/reviewer roles, topic scoring, model routing | WORKER_AND_TOPIC_ROUTING.md |
| Browser draft creation, session handling, publish/schedule/mass-send safety | DRAFT_AND_DELIVERY_SAFETY.md, plus the relevant ../BROWSER_AUTOMATION.md or ../WECHAT_OPERATIONS.md |
| System structure or project phase/status | ../ARCHITECTURE.md or ../ROADMAP.md |

## Context and source-of-truth rules

- Root-level code, configuration and tests are authoritative. .agents/skills/wechat-control/ contains only the discoverable Skill entrypoint; it is not a vendored runtime.
- Treat data/, work/, browser profiles, cookies, local ledgers and generated artifacts as task data, not general context. Open only the exact run/account artifact needed.
- Existing docs/ files are task references, not a requirement to load all of them.
- Before relying on a script name, endpoint, model ID, file layout or claimed runtime guard, verify it against current root code and configuration.
- For context-usage diagnosis, compare the agent's actual context snapshot before and after the change. File counts and byte counts are useful diagnostics, not proof of tokens loaded.
