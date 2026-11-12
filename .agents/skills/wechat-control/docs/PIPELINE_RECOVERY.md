# Pipeline Recovery and Delivery Safety

## Scope

This document defines the operating contract for merging the feed-first and literature-intensive paths. It distinguishes current safeguards from the full target Pipeline Orchestrator, which is not yet implemented.

## Run and article isolation

A run contains account tasks; each account task contains independent article tasks. A failure in one account or one article must not invalidate other articles that passed their gates.

The target run record contains run ID, account key, start/end time and overall state; source/config/code versions and relevant hashes; model catalogue hash/source, selected model IDs and OpenCode job IDs; stage states, attempts, errors, repair actions and artifact paths; draft IDs and final delivery reconciliation.

A successful stage is reusable only when its input hashes and relevant configuration/prompt versions still match.

## Target article state machine

    DISCOVERED
      -> SELECTED
      -> SOURCE_ACQUIRED
      -> EXTRACTED
      -> TRANSLATED                 [academic deep-read only]
      -> TRANSLATION_QC_PASSED      [academic deep-read only]
      -> WRITTEN
      -> REVIEW_PASSED
      -> RENDERED
      -> PREFLIGHT_PASSED
      -> DRAFT_DELIVERED

Failure states include RETRY_PENDING, MODEL_FALLBACK, TARGETED_REPAIR, SOURCE_REPLACEMENT, ACCESS_BLOCKED and FAILED.

News/tool/policy articles do not pass through PDF extraction or paper translation. Academic deep-read articles must pass both extraction and complete translation gates.

## Fault classes

| Class | Example | Recovery |
|---|---|---|
| F1 transient network | Timeout or temporary server error | Bounded retry with backoff and partial-file hash verification |
| F2 access route unavailable | Institutional WebVPN expired or gateway unavailable | Retry configured authorized access route; otherwise mark access_blocked and replace the paper |
| F3 invalid source artifact | HTML response saved as PDF, corrupt PDF, extraction gap | Quarantine and reacquire; never use an abstract as a substitute for full text |
| F4 Worker/content failure | Model timeout, truncated translation, Reviewer FAIL | Use shared model routing; retry only the failed chunk or targeted article section |
| F5 unsafe/ambiguous recovery | Conflicting evidence, changed source hash, fallback exhausted | Stop that article, preserve artifacts/diagnostics and trigger replacement |

Retries are bounded. Global credential/provider failures are not model-specific and must not cause the system to cycle through every model.

## Checkpoint and resume rules

- Save successful stage outputs immediately with input/output hashes.
- Reuse a stage only when source hash, prompt/config version and output validation remain valid.
- Resume translation by stable section/chunk IDs; do not resend successful chunks after an isolated failure.
- A changed PDF invalidates its dependent extraction and translation outputs.
- A changed translation prompt invalidates translation artifacts tied to that prompt version.
- A changed article prompt invalidates the article and its later review/render stages, not source acquisition or PDF extraction.
- Never overwrite the original PDF or raw extraction outputs with repaired or translated artifacts.

The target state files are run_state.json and append-only execution_events.jsonl under gitignored data paths.

## Review and draft gates

A draft may be assembled only if:
1. required source and extraction checks pass;
2. academic translation and translation QA pass for paper deep-read tasks;
3. the Writer output exists and passes structural checks;
4. the report contains exactly one unambiguous AUDIT_STATUS: PASS;
5. deterministic preflight and all media/cover checks pass.

Missing Reviewer output, malformed verdict, duplicate verdicts, both PASS and FAIL, or explicit FAIL are blocking conditions. The legacy daily draft path now requires exactly one explicit PASS before article assembly.

## Non-idempotent delivery

Draft creation can create duplicate records when the remote service accepted the request but the response was lost. Therefore:
- record a delivery intent before submitting;
- record account, article hash, cover/body media hashes and adapter;
- on timeout or unknown result, query the draft list and reconcile before retry;
- never blindly retry an ambiguous create operation;
- make adapter selection explicit and account-scoped;
- keep public publication and fan mass-send behind separate authorization.

## Partial success

- Prefer 1 Header + 3 Secondary Articles when four articles pass all gates.
- Three valid articles may be delivered as 1 + 2 when account policy allows.
- Fewer valid articles are handled only by explicit account policy; never invent filler.
- Zero valid articles means no empty draft.
- One account's failed task must not stop another account's valid delivery.
- Model fallback must follow the shared catalogue, free-first ordering, paid allowlists/cost caps, and the over-limit switch.


## Current implementation update — 2026-11-12

The legacy draft adapter now persists a fingerprinted delivery intent before calling WeChat, blocks blind retries after ambiguous outcomes, and records confirmed draft IDs. Cover CDN resources/file IDs are checked against body image tags before submission. Per-account `run_state.json` and append-only `execution_events.jsonl` record stage progress and identify a stage interrupted by process exit. Writer slot reuse now requires a matching input signature, prompt/model route, translation/caption/figure inputs, and output hash; an old markdown file alone is not reusable.

Important boundaries:
- The run journal detects and records interruption but does not yet skip all completed stages on restart. Full stage-by-stage resume remains outstanding.
- After a confirmed save, the pipeline assigns each article's native collection through the authenticated multi-article editor, saves, reopens the same draft and reads every selection back. Verified draft selections are marked `DRAFT_CREATED_COLLECTION_CONFIGURED`; selector/config/read-back failures remain `DRAFT_CREATED_COLLECTION_PENDING`. Repair uses `python scripts/native_collection_assigner.py --account <account-key> --appmsgid <saved-appmsgid> --headed` and never calls draft creation again. Public album visibility remains pending publication and a separate album-list read-back.
- Draft-box screenshot and local history-ledger updates are secondary to a confirmed remote save and must not cause duplicate create attempts.
- See [DELIVERY_SAFETY.md](DELIVERY_SAFETY.md) for the complete contracts and remaining qualification tests.
