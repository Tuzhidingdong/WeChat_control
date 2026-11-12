# Draft Delivery Safety and Cross-Account Consistency

## Scope

This document records the delivery safeguards added to the legacy multi-article path. It distinguishes a saved draft, a public collection link, and native WeChat album membership; these are separate outcomes.

## 1. One shared article renderer

Both accounts use `scripts/render_wechat.py` and the same inline `STYLE` rules. Account-specific content is limited to the configured collection link and native profile-card component. The profile-card templates remain account-scoped and are not allowed to change the shared body renderer.

A future renderer change must include a two-account Golden HTML comparison using the same Markdown input. Compare the body before the account-specific footer; separately validate each account's footer and profile-card template.

## 2. Cover/body asset isolation

Every article cover is passed separately to the WeChat cover fields (`file_id` and `cdn_url`). Before draft submission, `validate_cover_is_not_in_body` rejects:
- a body `<img>` whose normalized CDN host/path equals the cover CDN resource, including query-string changes;
- a body `<img>` whose attributes reference the cover's WeChat file ID;
- missing or invalid cover identifiers.

File names are not treated as identity. The upload manifest remains the source of cover and figure asset identifiers. The deterministic check is performed after the account-specific footer has been assembled and before the remote draft request.

## 3. Native album membership is not the same as a footer link

`collections.py` resolves the account-scoped `biz_id`, `pillar_id`, public album URL, and profile-card template. It adds a reader-facing link; it does not add the draft to the native WeChat album.

The multi-draft adapter now records `collection_state=NATIVE_ASSIGNMENT_NOT_IMPLEMENTED` and `delivery_state=DRAFT_CREATED_COLLECTION_PENDING` after a successful draft save. It does not claim `DELIVERY_COMPLETE`. The delivery ledger records the intended `pillar_id` and collection URL for every article.

Native membership must be implemented through the logged-in WeChat editor's supported collection selector and then verified against the album contents. The repository does not currently contain a verified native album-add request contract. Do not invent request fields or treat a public album URL as proof of membership. Until the browser adapter is implemented and qualified, the operator must treat this as a pending/manual step.

Private runtime mapping belongs in `config/collections.json`; copy `config/collections.example.json` and replace every placeholder with the real account `biz_id` and album ID. Never commit the populated file or account credentials.

## 4. Idempotent draft delivery

Before the non-idempotent WeChat create request, the adapter writes a fingerprinted intent to `data/runtime/draft_delivery_ledger.json`. The fingerprint includes account, update target, ordered article titles, body hashes, cover file IDs/URLs, collection pillar IDs, and DOI.

Ledger transitions:
- `SUBMITTING`: intent persisted before request;
- `OUTCOME_UNKNOWN`: timeout, transport failure, non-object response, or success-like response without `appMsgId`; do not retry until the draft box is reconciled;
- `REJECTED`: WeChat explicitly rejected the request; a corrected/retried attempt may proceed;
- `COLLECTION_PENDING`: WeChat returned an `appMsgId`, and the draft is saved, but native album membership is not yet verified;
- `DELIVERY_COMPLETE`: reserved for a future implementation that verifies every required delivery condition.

The ledger uses atomic replacement and a short exclusive lock around read/modify/write. A repeated fingerprint with a known saved draft returns the existing record rather than creating a second draft. A repeated ambiguous fingerprint is blocked.

Draft-box navigation, screenshots, and local history-ledger updates are diagnostics/secondary records. Their failure must not convert a confirmed WeChat save into a failed create operation.

## 5. Run journal and stage checkpoints

Each account run writes:
- `run_state.json`: current stage, per-stage state, timestamps and artifact details;
- `execution_events.jsonl`: append-only stage transition events.

The journal records source acquisition, PDF extraction, asset generation/upload, Writer/Reviewer, deduplication, and draft delivery. If a process exits while a stage is `RUNNING`, the next invocation records that stage as `INTERRUPTED`.

This is progress observability and interruption detection, not yet a full resume engine. The current daily pipeline still re-enters its earlier stages on a new invocation; only translation chunks and Writer slots with matching verified fingerprints are reusable. Full stage-by-stage skipping/recovery remains a separate qualification item.

## 6. Writer slot cache validity

A previous `slotN.md` is no longer reusable merely because it exists and meets a character threshold. Reuse requires a matching `slotN.manifest.json` with:
- current plan/slot input signature;
- paper bundle hash (where applicable);
- full translation and translated-caption hashes (Slot 1);
- figure CDN mapping;
- authorized Writer model route;
- Writer prompt version;
- matching output SHA-256;
- valid structural/length status.

A legacy slot file without a matching manifest is regenerated. Reviewer still runs for the current article bundle.

## 7. Scheduled execution

The daily batch:
- honors an explicit `WECHAT_PYTHON` executable path;
- otherwise uses `py -3`, then falls back to `python`;
- captures the actual process exit code in the scheduler log.

The Windows Scheduled Task is configured for up to three restarts at 15-minute intervals, a six-hour execution limit, and `IgnoreNew` for overlapping instances. These settings reduce silent failures but do not replace monitoring/alert delivery or a complete resume engine.

## 8. Qualification still required

Before treating the system as unattended-ready:
1. run the full Python test matrix on an allocated CI runner;
2. compare rendered body HTML for both real account configurations and inspect on mobile/desktop WeChat;
3. test cover/body collision using actual uploaded WeChat assets;
4. implement the native album assignment UI workflow and verify each article appears in the intended album;
5. kill the process at each pipeline stage and prove safe restart behavior;
6. simulate a lost response after WeChat accepted a draft and reconcile without duplicates;
7. test both accounts independently with real browser profiles and actual local configuration.

The system must never publish or mass-send as part of these tests.
## 4. Idempotent draft delivery

Before the non-idempotent WeChat create request, the adapter writes a fingerprinted intent to `data/runtime/draft_delivery_ledger.json`. The fingerprint includes account, update target, ordered article titles, body hashes, cover file IDs/URLs, collection pillar IDs, and DOI.

Ledger transitions:
- `SUBMITTING`: intent persisted before request;
- `OUTCOME_UNKNOWN`: timeout, transport failure, non-object response, or success-like response without `appMsgId`; do not retry until the draft box is reconciled;
- `REJECTED`: WeChat explicitly rejected the request; a corrected/retried attempt may proceed;
- `COLLECTION_PENDING`: WeChat returned an `appMsgId`, and the draft is saved, but native album membership is not yet verified;
- `DELIVERY_COMPLETE`: reserved for a future implementation that verifies every required delivery condition.

The ledger uses atomic replacement and a short exclusive lock around read/modify/write. A repeated fingerprint with a known saved draft returns the existing record rather than creating a second draft. A repeated ambiguous fingerprint is blocked.

Draft-box navigation, screenshots, and local history-ledger updates are diagnostics/secondary records. Their failure must not convert a confirmed WeChat save into a failed create operation.

## 5. Run journal and stage checkpoints

Each account run writes:
- `run_state.json`: current stage, per-stage state, timestamps and artifact details;
- `execution_events.jsonl`: append-only stage transition events.

The journal records source acquisition, PDF extraction, asset generation/upload, Writer/Reviewer, deduplication, and draft delivery. If a process exits while a stage is `RUNNING`, the next invocation records that stage as `INTERRUPTED`.

This is progress observability and interruption detection, not yet a full resume engine. The current daily pipeline still re-enters its earlier stages on a new invocation; only translation chunks and Writer slots with matching verified fingerprints are reusable. Full stage-by-stage skipping/recovery remains a separate qualification item.

## 6. Writer slot cache validity

A previous `slotN.md` is no longer reusable merely because it exists and meets a character threshold. Reuse requires a matching `slotN.manifest.json` with:
- current plan/slot input signature;
- paper bundle hash (where applicable);
- full translation and translated-caption hashes (Slot 1);
- figure CDN mapping;
- authorized Writer model route;
- Writer prompt version;
- matching output SHA-256;
- valid structural/length status.

A legacy slot file without a matching manifest is regenerated. Reviewer still runs for the current article bundle.

## 7. Scheduled execution

The daily batch:
- honors an explicit `WECHAT_PYTHON` executable path;
- otherwise uses `py -3`, then falls back to `python`;
- captures the actual process exit code in the scheduler log.

The Windows Scheduled Task is configured for up to three restarts at 15-minute intervals, a six-hour execution limit, and `IgnoreNew` for overlapping instances. These settings reduce silent failures but do not replace monitoring/alert delivery or a complete resume engine.

## 8. Qualification still required

Before treating the system as unattended-ready:
1. run the full Python test matrix on an allocated CI runner;
2. compare rendered body HTML for both real account configurations and inspect on mobile/desktop WeChat;
3. test cover/body collision using actual uploaded WeChat assets;
4. implement the native album assignment UI workflow and verify each article appears in the intended album;
5. kill the process at each pipeline stage and prove safe restart behavior;
6. simulate a lost response after WeChat accepted a draft and reconcile without duplicates;
7. test both accounts independently with real browser profiles and actual local configuration.

The system must never publish or mass-send as part of these tests.
