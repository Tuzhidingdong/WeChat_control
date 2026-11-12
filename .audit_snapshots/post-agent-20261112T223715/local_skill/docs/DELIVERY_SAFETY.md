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

## 3. Native draft collection selection is separate from public album membership

`collections.py` resolves each account's `biz_id`, `pillar_id`, public album URL, album ID and collection name. The article footer remains a reader-facing link only; it does not assign a draft.

After the multi-article draft is saved and an `appmsgid` is known, `native_collection_assigner.py` opens that exact saved multi-article draft in the authenticated account's Edge profile. It switches each article by its exact title, opens the editor's collection selector, searches for the configured collection, selects the exact matching result, confirms, and saves the draft. It then reopens the same `appmsgid`, switches through every article again, and requires the selected collection name to match exactly.

This workflow deliberately uses the authenticated editor UI. The repository does not send guessed `album_id` fields to the `operate_appmsg` create request and does not assume an undocumented native album-add API. All selectors are local, account-specific values learned from the live editor; missing selectors, multiple matches, account mismatch, a pre-existing different collection, save-marker ambiguity or failed read-back leave the already-saved draft in `NATIVE_ASSIGNMENT_PENDING`. The draft is not recreated.

### Required local browser configuration

Copy `config/browser.example.json` to the ignored `config/browser.json`. Run `browser_control.py inspect-editor` on the target account and identify the exact live selectors for:

- `collection_article_item`: one article row/tab, filtered by exact article title;
- `collection_open`: the collection selector trigger;
- `collection_search`: the collection search input;
- `collection_option`: result rows whose visible text is exactly the collection name;
- `collection_confirm`: the selector confirmation control;
- `collection_selected`: an element exposing only the selected collection name;
- existing `title`, `account_name`, and `save_draft` selectors.

Set `collection_unassigned_text` to the exact unassigned label shown by that account. Do not copy CSS selectors from another account or third-party tutorials. The adapter refuses to proceed if a selector is missing or ambiguous.

Inspect the exact saved multi-article editor first (read-only; it does not save or change content):

```powershell
python scripts/native_collection_assigner.py inspect --account <account-key> --appmsgid <saved-appmsgid> --headed
```

The output lists visible editor control candidates and indicates whether a generated CSS selector is unique. If the collection search/result/confirm controls are hidden, open the collection picker manually in the visible editor, inspect again, and then write the verified selectors to local `config/browser.json`.

A saved draft can be repaired without rerunning content generation or creating a second draft:

```powershell
python scripts/native_collection_assigner.py --account <account-key> --appmsgid <saved-appmsgid> --headed
```

The command finds the matching account-scoped delivery ledger record and uses its ordered article titles and pillar IDs. The existing multi-draft pipeline also invokes this same assignment function immediately after a confirmed draft save. The operation clicks only the configured **save draft** control; it never publishes, schedules or mass-sends.

### Status semantics

- `DRAFT_CREATED_COLLECTION_PENDING`: WeChat draft save is confirmed, but the native editor selection is not yet verified.
- `DRAFT_CREATED_COLLECTION_CONFIGURED`: each article's intended collection was saved and read back after reopening the same draft.
- `native_album_membership=PENDING_PUBLICATION`: expected until the draft is actually published. A draft editor selection is not proof that the article is publicly visible in the album.
- Public album membership may be marked verified only after publication and a separate read-back of the actual album listing.

Private runtime mapping belongs in `config/collections.json`; copy `config/collections.example.json` and replace every placeholder with that account's real `biz_id` and album ID. Never commit the populated file, credentials, browser config or browser profile.

## 4. Idempotent draft delivery

Before the non-idempotent WeChat create request, the adapter writes a fingerprinted intent to `data/runtime/draft_delivery_ledger.json`. The fingerprint includes account, update target, ordered article titles, body hashes, cover file IDs/URLs, collection pillar IDs, and DOI.

Ledger transitions:
- `SUBMITTING`: intent persisted before request;
- `OUTCOME_UNKNOWN`: timeout, transport failure, non-object response, or success-like response without `appMsgId`; do not retry until the draft box is reconciled;
- `REJECTED`: WeChat explicitly rejected the request; a corrected/retried attempt may proceed;
- `COLLECTION_PENDING`: WeChat returned an `appMsgId`, and the draft is saved, but native draft-editor collection selection is not yet verified;
- `COLLECTION_CONFIGURED`: every article's mapped collection was saved in the draft editor and read back after reopening the same draft;
- `DELIVERY_COMPLETE`: reserved for a future implementation that verifies every required delivery condition, including any public-delivery checks required by policy.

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
4. configure and qualify the account-specific collection selectors on both real accounts; test save/reopen read-back for each article, then separately verify public album listing after a later approved publication;
5. kill the process at each pipeline stage and prove safe restart behavior;
6. simulate a lost response after WeChat accepted a draft and reconcile without duplicates;
7. test both accounts independently with real browser profiles and actual local configuration.

The system must never publish or mass-send as part of these tests.
