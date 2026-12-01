---
name: wechat-control
description: "Use for source-backed Chinese science/technology editorial work, WeChat article drafting, formatting, browser draft preparation, and separately authorized publication or mass-send. Read only the task-specific guide needed."
---

# WeChat Control

Work from the repository root. The root contains the only authoritative application code, configuration, tests, and operational docs. This directory is a skill entrypoint, not a second application checkout.

Do not ingest the whole repository or all guides. Start with the task index at ../../../docs/agent/INDEX.md, then read only the relevant guide:

- Topic selection and article policy: ../../../docs/agent/CONTENT_GOVERNANCE.md
- Paper-focused articles: ../../../docs/agent/LITERATURE_WORKFLOW.md
- Formulas, captions, covers and media: ../../../docs/agent/FORMATTING_AND_MEDIA.md
- Worker roles and model routing: ../../../docs/agent/WORKER_AND_TOPIC_ROUTING.md
- Draft creation and delivery safety: ../../../docs/agent/DRAFT_AND_DELIVERY_SAFETY.md

For implementation work, inspect only the current root-level source files and their relevant tests. Never assume historical script names or model IDs remain valid. Draft creation does not authorize publication, scheduled publication, or fan mass-send; obtain explicit approval for the exact action and current run.
