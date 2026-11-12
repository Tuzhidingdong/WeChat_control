# WeChat_control

An agent skill and deterministic toolkit for discovering relevant AI/science developments, preparing original Chinese WeChat articles, and managing WeChat Official Account drafts and delivery.

**Status:** Phase 1 foundation plus a selector-driven Phase 2 browser draft workflow. Actual account selectors, credentials, API capabilities, and live save/upload behavior still require verification in the user's account. No real account operation has been claimed in this repository update.

## Growth objective

The WeChat channel is designed to bring qualified researchers and R&D decision-makers to [Aequo](https://www.aequoai.com/). Editorial selection prioritizes scientific agents, computational chemistry, multiscale simulation, scientific machine learning, research data workflows, literature synthesis, and industrial R&D. Generic AI trends are included only when they connect credibly to these audiences. See [EDITORIAL_GROWTH_STRATEGY.md](docs/EDITORIAL_GROWTH_STRATEGY.md).

## Design principles

- **Qualified traffic over vanity reach:** score topics by Aequo relevance and target-audience fit; do not fill quotas with unrelated trending stories.
- **Research before rewriting:** aggregate RSS/Atom/JSON Feed sources, preserve canonical URLs and publication dates, deduplicate, score, and prepare a source-backed editorial brief.
- **No wholesale republication:** explain verified facts in original prose, preserve attribution, and separate reported facts from analysis.
- **Draft is not publish:** draft creation, public publication, and fan mass-send are separate operations with different permissions and safety gates.
- **Per-account policy:** each account has its own intended delivery mode and permissions.
- **Headless first, headed for human verification:** use an isolated persistent profile; never bypass QR/2FA/CAPTCHA.
- **Auditable artifacts:** preserve sources, selection rationale, article Markdown, rendered HTML, preflight results, and publication state.

## Quick start

1. Install Python 3.10+.
2. Copy the example configurations:

   ```powershell
   Copy-Item config/sources.example.json config/sources.json
   Copy-Item config/editorial.example.json config/editorial.json
   Copy-Item config/accounts.example.json config/accounts.json
   Copy-Item config/schedule.example.json config/schedule.json
   Copy-Item config/browser.example.json config/browser.json
   Copy-Item config/opencode_models_policy.example.json config/opencode_models_policy.json
   ```

3. Set account-specific environment variable names in config/accounts.json, then set those environment variables. Never commit credentials, account configuration, access tokens, or browser profile data.
4. Run a collection and selection dry run:

   ```powershell
   python scripts/run_daily.py --prepare-only
   ```

5. The unified entry point also supports the legacy automated draft workflow:

   ~~~powershell
   # Run both accounts using the legacy full draft pipeline
   python scripts/run_daily.py --workflow drafts --accounts all

   # Run one account only
   python scripts/run_daily.py --workflow drafts --accounts guoke_lowcarbon
   ~~~

   The default --workflow prepare keeps the feed-first workspace flow; --workflow drafts dispatches the literature-intensive multi-article draft workflow. The old run_dual_account_pipeline.py entry remains available for compatibility.

6. Configure the OpenCode Go bridge location through the environment variable OPENCODE_GO_BRIDGE_DIR when the bridge module is not already importable by Python. Do not hard-code machine-specific bridge paths in repository scripts.

5. Review the generated work/YYYY-MM-DD/ directory. The agent reads editorial_brief.md and sources.json, writes article.md, and then renders and validates it:

   ```powershell
   python scripts/render_wechat.py work/YYYY-MM-DD/article.md
   python scripts/preflight.py work/YYYY-MM-DD/article.html --metadata work/YYYY-MM-DD/metadata.json
   ```

6. The two-account album mapping is committed in config/collections.json. The article metadata must include account_key and pillar_id; the renderer appends the correct album URL and the locally captured native account card. First capture one card per account as described in SKILL.md.
7. Create a draft with the WeChat API adapter when the account has the relevant API permission:

   ```powershell
   python scripts/wechat_api.py doctor --account <account-key>
   python scripts/wechat_api.py draft --account <account-key> --article work/YYYY-MM-DD/article.html --metadata work/YYYY-MM-DD/metadata.json
   ```

## Browser editor workflow

Install the optional dependency with python -m pip install -e ".[browser]". First inspect the live editor page; do not guess or copy selectors from third-party tutorials:

```powershell
python scripts/browser_control.py inspect-editor --account <account-key> --browser-config config/browser.json
```

Set the exact observed editor URL and selectors in the local ignored config/browser.json, including the visible account-name selector, and replace the example account display_name with the real name. Configure a save-success marker observed on the real account. Then create a UI draft:

```powershell
python scripts/browser_control.py draft --account <account-key> --browser-config config/browser.json --article work/YYYY-MM-DD/article.html --metadata work/YYYY-MM-DD/metadata.json
```

The browser command uses native HTML clipboard paste, focus and read-back assertions, configured direct file-input upload for local body images, a guarded save click, and a diagnostic screenshot on failure. It does not publish or mass-send. A UI save-success marker is not an API media_id or proof of public delivery. See [BROWSER_AUTOMATION.md](docs/BROWSER_AUTOMATION.md).

## Account modes

publish_mode is selected per account and accepts publish or mass_send. It describes the intended final action; it does not grant permission. Effective permission is the intersection of actual platform permissions, account config allow flags, and explicit current-run approval. Scheduled delivery remains disabled by default. When explicitly enabled, it requires a matching per-account permission, a signed one-run approval bound to the exact draft/source hashes, and an external scheduler invocation; this repository does not install the OS/cloud scheduler. No mode silently falls back to a different action.

## Scheduled delivery

The default schedule remains disabled. After reviewing an API-created draft, a user can issue a time-limited, HMAC-signed one-run approval:

```powershell
python scripts/scheduled_dispatch.py issue --account <account-key> --expected-account <account-key> --action publish --media-id <media-id> --article work/YYYY-MM-DD/article.html --metadata work/YYYY-MM-DD/metadata.json --execute-at 2026-11-10T08:00:00+08:00 --expires-at 2026-11-10T12:00:00+08:00 --confirm-publish-scheduled
```

Set a 32-byte-or-longer WECHAT_SCHEDULE_APPROVAL_KEY, enable config/schedule.json, set mode to the approved action, and enable the matching per-account flags only after verifying the account's actual permissions. A scheduler external to this repository can invoke the generated artifact at its due time with scheduled_dispatch.py execute. The approval is one-use, expires, and binds the account, media_id, source HTML, metadata, cover image, and body-image hashes. No operating-system scheduled task is installed automatically. See [WECHAT_OPERATIONS.md](docs/WECHAT_OPERATIONS.md).

## OpenCode model governance

Existing Translator/Writer/Reviewer Worker calls use the shared OpenCode Go model catalogue and router. The catalogue refreshes once per process/project run and falls back to the last valid snapshot if the API is unavailable. Eligible free models are tried first; paid fallback remains disabled until exact model IDs and per-task cost ceilings are explicitly configured in the local, gitignored config/opencode_models_policy.json. The academic Translator runs before the Slot 1 Writer, saves hash-checked paragraph chunks and a full translation manifest, and requires a translation Reviewer PASS. Model usage is recorded in data/runtime/opencode/model_usage.jsonl.

Set OPENCODE_GO_BRIDGE_DIR if needed. See docs/MODEL_GOVERNANCE.md and docs/PIPELINE_RECOVERY.md.

## Tests

```powershell
python -m compileall -q scripts tests
python -m unittest discover -s tests -v
```

See [SKILL.md](SKILL.md), [docs/ROADMAP.md](docs/ROADMAP.md), [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), [docs/MODEL_GOVERNANCE.md](docs/MODEL_GOVERNANCE.md), [docs/PIPELINE_RECOVERY.md](docs/PIPELINE_RECOVERY.md), [docs/WECHAT_OPERATIONS.md](docs/WECHAT_OPERATIONS.md), and [docs/EDITORIAL_GROWTH_STRATEGY.md](docs/EDITORIAL_GROWTH_STRATEGY.md).


## Resumable daily draft runs

Each account invocation creates a unique run directory and a durable manifest/state/event journal. The command prints the `run_id`; retain it so an interrupted run can be resumed explicitly.

```powershell
# Start a new run for one account
python scripts/run_daily_draft.py --account guoke_lowcarbon

# Resume the exact run (do not omit --resume-run or substitute a new run)
python scripts/run_daily_draft.py --account guoke_lowcarbon --resume-run <run_id>

# Equivalent unified entry point
python scripts/run_daily.py --workflow drafts --accounts guoke_lowcarbon --resume-run <run_id>
```

A resume is account-scoped; `--accounts all` is rejected with `--resume-run`. An exclusive process lease prevents two processes from resuming the same run. Completed stages are reused only when their input signatures and artifact hashes validate. Translator chunks, Writer slots and Reviewer jobs retain their OpenCode job IDs so recovery can reattach to the same job. Ambiguous WeChat draft creation outcomes stay blocked until the operator reconciles the account's draft box; no blind second create is allowed. The automated workflow still stops at saved drafts and never publishes or mass-sends. See [docs/PIPELINE_RECOVERY.md](docs/PIPELINE_RECOVERY.md) for the run-state schema and live interruption test procedure.

## Cross-account delivery safeguards

The legacy two-account draft path now uses the same body renderer for both accounts, verifies that a cover CDN asset/file ID is not reused inside body image tags, persists a fingerprinted delivery intent before the non-idempotent WeChat save, and records per-account stage progress. Writer slot cache reuse requires matching input and output hashes rather than file existence/length alone.

The daily scheduled batch accepts an explicit Python executable via `WECHAT_PYTHON`; otherwise it selects `py -3` or `python`. The Windows task uses bounded restarts and prevents overlapping instances.

**Collection status is explicit:** after a confirmed draft save, the adapter selects the mapped native collection for each article through the authenticated WeChat editor, saves the draft and reopens it for exact read-back. The live editor selectors must first be configured in the local ignored `config/browser.json`; failures preserve the saved draft as `DRAFT_CREATED_COLLECTION_PENDING`. A successful read-back is reported as `DRAFT_CREATED_COLLECTION_CONFIGURED`, while public album visibility remains pending actual publication and a later album-list check. Inspect an existing multi-article editor read-only with `python scripts/native_collection_assigner.py inspect --account <account-key> --appmsgid <saved-appmsgid> --headed`, then repair it without creating another draft with `python scripts/native_collection_assigner.py assign --account <account-key> --appmsgid <saved-appmsgid> --headed`. No publication or mass-send action is performed. See [docs/DELIVERY_SAFETY.md](docs/DELIVERY_SAFETY.md) and [docs/BROWSER_AUTOMATION.md](docs/BROWSER_AUTOMATION.md).
