# Pipeline Recovery and Delivery Safety

## Purpose and guarantee boundary

The daily draft workflow uses an explicit, account-scoped run directory and hash-verified checkpoints. A restart must identify the exact run with `--resume-run`; the program must never guess the latest run or mix two Official Accounts.

A checkpoint is reusable only when its input signature matches and every recorded output artifact still exists with the same size and SHA-256. A status string alone is not proof of completion.

The system distinguishes three kinds of state:

- **Local deterministic state:** source PDF, extraction bundle, generated covers, manifests, article Markdown/HTML and QC reports.
- **OpenCode Worker state:** role, model, job ID, input signature, terminal state and output artifact hash.
- **Remote WeChat state:** the delivery ledger and the actual saved `appmsgid`. Local checkpoints never override the remote delivery ledger.

The workflow does not publish or mass-send. Publication remains an explicit manual action.

## Run layout

Each invocation creates a unique run:

```text
data/daily_runs/YYYY-MM-DD/<account_key>/<run_id>/
  run_manifest.json
  run_state.json
  execution_events.jsonl
  bundle_plan.json
  source_context.json
  pdf_extraction_manifest.json
  uploaded_assets_manifest.json
  worker_summary.json
  slot1.md ... slot4.md
  slotN.manifest.json
  review_report.md
  review_report.manifest.json
  prepared_articles.json
  preflight_report.json
  delivery_result.json
  pipeline_run_summary.json
```

The `run_manifest.json` freezes the run ID, account and invocation settings. `run_state.json` is the current state snapshot. `execution_events.jsonl` is append-only. Do not hand-edit these files to make a failed stage appear complete.

An exclusive `.run-lease.json` is held for the entire process lifetime. A second invocation cannot resume the same run concurrently. After a process crash, a same-host lease is reclaimed only after the recorded PID is confirmed gone; a lease from another host or an unreadable lease fails closed and requires operator inspection.

## Stage sequence and reuse rules

| Stage | Durable output / signature | Resume behavior |
|---|---|---|
| SOURCE_ACQUISITION | Topic plan, DOI, PDF path and PDF SHA-256 | Reuse the exact saved plan and paper context. Reject a changed PDF. |
| PDF_EXTRACTION | Bundle, extracted full text, figure artifacts and manifest | Reuse only when PDF SHA-256, extractor contract and all output hashes match. |
| ASSET_GENERATION_UPLOAD | Cover files and CDN/file-ID manifest | Reuse the manifest only when all recorded output hashes match. If interrupted during upload, the uploader reconciles the media library by deterministic asset filename before uploading again. |
| WRITER_AND_REVIEW | Translation manifest/chunks, four Writer outputs/manifests, Reviewer report/manifest | Translation chunks and article slots resume independently. Reviewer PASS is reusable only for the exact slot and translation inputs. |
| ARTICLE_ASSEMBLY | The prepared four-article HTML payload | Reuse only when slot Markdown, cover/media manifest, collection config and renderer contract match. |
| DEDUPE_AND_PREFLIGHT | Preflight report | Always rerun against the current history ledger immediately before delivery. |
| DRAFT_DELIVERY | Delivery fingerprint, delivery ledger, appmsgid and saved-editor collection read-back | Reuse a confirmed draft; retry only the post-save collection operation when its saved appmsgid is known. An unknown create outcome is never blindly retried. |

When a stage's inputs change, that stage and its dependent downstream stages must be regenerated. Unrelated completed stages remain reusable.

## Worker job recovery

Every long-running Worker task follows this order:

1. Atomically persist a `starting` intent with the input signature and selected model before dispatch.
2. After dispatch returns, persist the exact `job_id` and `running` state.
3. Poll that same job. Do not create a replacement because a local timeout or process interruption occurred.
4. Persist the output hash and terminal state before marking the higher-level stage complete.
5. On resume, reattach to the same job when its signature still matches.

The rules apply to translation chunks, the translation Reviewer, individual Writer slots and the final article Reviewer.

| Worker state | Recovery action |
|---|---|
| `completed` + valid output hash | Reuse the output; do not call the model again. |
| `running` / `outcome_unknown` + job ID | Reattach to that exact job and wait for its terminal state. |
| `starting` without job ID | Stop for bridge reconciliation. The request may have been accepted before the process lost its response. |
| `failed` / `interrupted` | Record the terminal result, then use the authorized fallback route or retry policy. |
| Input signature or authorized model route changed while a job is active | Stop; do not redirect the active task to a different input/model. |

A completed output is reusable only with a matching input signature, a matching output SHA-256, and the deterministic content checks. Writer slot caches do not rely on file length alone. Reviewer PASS caches additionally require exactly one explicit PASS verdict.

## Remote WeChat draft recovery

Draft creation is non-idempotent. The existing `DraftDeliveryLedger` remains authoritative:

- Persist the intent and content fingerprint before the create request.
- Persist a reliable `appmsgid` immediately after a confirmed response.
- If the request result is ambiguous, preserve `OUTCOME_UNKNOWN` and block another create request.
- If a saved `appmsgid` is known, resume only the post-save collection assignment against that same draft.
- Never infer remote success from a local run checkpoint, screenshot attempt, exception text or missing response.

**Operator reconciliation is still required** when the WeChat create response was lost and the ledger is `SUBMITTING` / `OUTCOME_UNKNOWN`. Inspect the correct account's draft box, determine whether the exact delivery exists, and reconcile the ledger before retrying. Automatic exact-match search/reconciliation of ambiguous drafts is not yet claimed by this version.

Native collection selection remains a separate post-save step. `DRAFT_SELECTION_VERIFIED` means the saved draft editor was reopened and every configured selection read back. It does not prove public album visibility. Public membership remains pending until a later authorized publication and a separate public album-list read-back.

## CLI

Create a new run (default behavior):

```powershell
python scripts/run_daily_draft.py --account guoke_lowcarbon
```

Resume the exact run printed by the first invocation:

```powershell
python scripts/run_daily_draft.py --account guoke_lowcarbon --resume-run 20261112T145000-a1b2c3d4
```

Equivalent unified entry point:

```powershell
python scripts/run_daily.py --workflow drafts --accounts guoke_lowcarbon --resume-run 20261112T145000-a1b2c3d4
```

The dual-account entry point also accepts `--resume-run`, but only with one explicit account:

```powershell
python scripts/run_dual_account_pipeline.py --accounts research_subscription --resume-run <run_id-or-exact-run-directory>
```

Do not use `--accounts all` with `--resume-run`: one run belongs to one account. Starting a new run and resuming an existing run are distinct operations. The resume command restores saved invocation settings; an `update_appmsgid` mismatch is rejected.

## Operational sequence for interruption testing

1. Run one account and record the emitted run ID.
2. Interrupt during a deterministic local stage, then resume the exact run. Verify prior hash-valid stages are reported as reused.
3. Interrupt while one Writer/Translator/Reviewer job is running. Verify the next invocation reattaches to the same job ID and does not dispatch a duplicate.
4. Interrupt during media upload. Verify the media-library filename reconciliation reuses uploaded objects.
5. Test delivery only after local stages pass. Do not simulate a lost WeChat response against a production account unless the operator is prepared to reconcile the remote draft manually.
6. Confirm no workflow stage publishes or mass-sends.

## Remaining qualification limits

- Unit tests and live Windows/Edge/OpenCode/WeChat qualification must run in the deployed local environment; a repository commit alone does not qualify real account behavior.
- OpenCode bridge APIs must retain job history and allow `wait_result` / `job_result` for the saved job ID after process restart. If the bridge has purged that job, stop and reconcile instead of silently starting a replacement.
- The source harvester is resumed from a persisted plan and completed source context. If the process stops before the harvester has returned and the source context was written, source acquisition must run again; deterministic DOI pinning across an interruption inside the harvester is a future enhancement.
- Unknown WeChat draft creation outcomes still require operator reconciliation as described above.
- Public album membership is not proven until publication and subsequent public-list verification.

See [DELIVERY_SAFETY.md](DELIVERY_SAFETY.md) and the Skill's local deployment checklist for the complete delivery and browser configuration contracts.
