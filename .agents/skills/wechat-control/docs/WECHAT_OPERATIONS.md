# WeChat operations and safety

## The three operations are not interchangeable

| Mode | Endpoint | Meaning |
|---|---|---|
| Draft | POST /cgi-bin/draft/add | Saves an editable article in the account draft box. It does not publish or notify followers. |
| Publish | POST /cgi-bin/freepublish/submit | Submits a draft for public publication. It does not mean a fan mass-send has occurred. |
| Mass-send | POST /cgi-bin/message/mass/sendall | Submits an active message delivery to the selected follower scope. This implementation currently exposes send-to-all only. |

The mass-send adapter uses the draft media_id returned by draft/add as the mpnews.media_id. Confirm this works for the specific account/API permission before production. API acceptance is not final delivery; check /cgi-bin/message/mass/get and the account's platform record.

## Per-account policy

config/accounts.json (local only) defines:
- publish_mode: publish or mass_send.
- allow_api_draft, allow_api_publish, allow_api_mass_send.
- allow_scheduled_publish, allow_scheduled_mass_send.
- require_manual_approval.
- app_id_env and app_secret_env names.
- timezone, author, and dedicated profile_dir.

These flags are local safety controls, not proof of WeChat-side permission. Check the account's actual API permission page. A successful stable token only proves credentials/token issuance.

## Irreversible action gate

Before publication or mass-send, the user must approve the current run after seeing:
- account display name and account key;
- publish vs mass_send semantics;
- article title and draft media ID;
- for mass-send, exact recipient scope (currently all eligible followers);
- intended local time/timezone, when scheduled;
- article preview and preflight results.

A confirmation CLI switch is a second line of defense, not a substitute for user approval in the Skill conversation.

## Scheduled delivery: signed one-run approval

Scheduled publish/mass-send is disabled by default. The example config intentionally has enabled=false and mode=prepare_and_draft. No OS/cloud scheduler is installed by this repository.

To enable a specific scheduled action, the account owner must:
1. Copy config/schedule.example.json to local config/schedule.json.
2. Set enabled=true and mode to exactly publish or mass_send.
3. Set the matching per-account allow_api_* and allow_scheduled_* flags only after checking actual WeChat permissions.
4. Set WECHAT_SCHEDULE_APPROVAL_KEY to a random secret of at least 32 UTF-8 bytes. On Windows PowerShell, this creates a random key and stores it for the current user and current session without printing the value:

    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    $bytes = New-Object byte[] 32
    $rng.GetBytes($bytes)
    $key = [Convert]::ToBase64String($bytes)
    [Environment]::SetEnvironmentVariable("WECHAT_SCHEDULE_APPROVAL_KEY", $key, "User")
    $env:WECHAT_SCHEDULE_APPROVAL_KEY = $key
    $rng.Dispose()
    Remove-Variable key, bytes, rng

Keep the key in the local environment/secret manager; never commit or print it.
5. Review the target article and issue a one-run approval for the exact account, action, media_id, article HTML and metadata hashes.

Example for an approved send-to-all operation (the account must already have a confirmed draft-created ledger):

    python scripts/scheduled_dispatch.py issue --account research_subscription --expected-account research_subscription --action mass_send --media-id <media-id> --article work/<run-id>/article.html --metadata work/<run-id>/metadata.json --execute-at 2026-11-10T08:00:00+08:00 --expires-at 2026-11-10T12:00:00+08:00 --confirm-mass-send-scheduled

For public publication, use --action publish and --confirm-publish-scheduled instead. The approval window must be no longer than the configured maximum (24 hours by default), and the execution time must be within the configured horizon (30 days by default).

The signed artifact is bound to the account key/display name, action, recipient scope, media_id, title, exact source HTML hash, metadata hash, and the cover-image and body-image hashes recorded when the API draft was created. Atomic issue/execution locks prevent duplicate approvals, concurrent dispatch, and revoke/execute races from using one media_id or approval at the same time. A process crash can leave a stale lock; inspect the approval ledger and WeChat state before any manual cleanup. Changing any bound file invalidates execution. The local one-time ledger consumes approval before the API POST; a process crash or ambiguous response blocks reuse. A stale .lock file is a deliberate fail-closed signal: first confirm no runner process is still active and inspect WeChat plus the approval/API ledgers. Never delete a lock or reset an executing/outcome_unknown ledger merely to force a retry.

A Windows Task Scheduler or another external scheduler can invoke the due-time command on the same machine:

    python scripts/scheduled_dispatch.py execute --approval-file data/schedule-approvals/<approval-id>.json --article work/<run-id>/article.html --metadata work/<run-id>/metadata.json

To revoke an unused approval:

    python scripts/scheduled_dispatch.py revoke --approval-file data/schedule-approvals/<approval-id>.json

An execute result of submitted means only that the API accepted the submission. Run the publish/mass-send status command and inspect the Official Account backend to establish final state. There is no automatic retry. The ordinary wechat_api.py --scheduled flag remains fail-closed; scheduled_dispatch.py is the only supported path and it verifies the signed artifact before dispatch.

## Ambiguous outcomes and idempotency

A network timeout after a non-idempotent POST may happen after WeChat accepted the request. The client writes outcome_unknown and refuses another submission for the same (account, media_id). Query status and inspect the Official Account backend before deciding whether another action is needed.

The local ledger is not a replacement for WeChat-side records. Back it up and never delete an ambiguous record merely to make a retry possible.

## Platform policy and quotas

Account type, certification, feature grants, group-send limits, and review policy may change. Do not hard-code that all subscription accounts can publish or all service accounts can mass-send. Re-check the exact account's platform capability page before first use and periodically thereafter. 48001 means the called capability is not authorized; do not attempt to bypass it.

## Content and copyright

Do not mass-translate entire foreign articles, paywalled reports, or papers. Use limited factual extraction, original synthesis, attribution, links to primary sources, and quotation only to the extent legally permitted. Respect publisher terms and robots/access controls. Do not bypass paywalls, login gates, rate limits, CAPTCHA or anti-bot protections.
