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

## Ambiguous outcomes and idempotency

A network timeout after a non-idempotent POST may happen after WeChat accepted the request. The client writes outcome_unknown and refuses another submission for the same (account, media_id). Query status and inspect the Official Account backend before deciding whether another action is needed.

The local ledger is not a replacement for WeChat-side records. Back it up and never delete an ambiguous record merely to make a retry possible.

## Platform policy and quotas

Account type, certification, feature grants, group-send limits, and review policy may change. Do not hard-code that all subscription accounts can publish or all service accounts can mass-send. Re-check the exact account's platform capability page before first use and periodically thereafter. 48001 means the called capability is not authorized; do not attempt to bypass it.

## Content and copyright

Do not mass-translate entire foreign articles, paywalled reports, or papers. Use limited factual extraction, original synthesis, attribution, links to primary sources, and quotation only to the extent legally permitted. Respect publisher terms and robots/access controls. Do not bypass paywalls, login gates, rate limits, CAPTCHA or anti-bot protections.
