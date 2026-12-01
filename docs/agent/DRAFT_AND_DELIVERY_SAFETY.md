# Draft Creation and Delivery Safety

Use this guide for browser automation, WeChat draft creation, publication, scheduling or mass-send. Also read BROWSER_AUTOMATION.md for browser-specific controls and WECHAT_OPERATIONS.md for the current operation contract.

## Keep the operations distinct

- Draft creation saves editable content in the account draft box. It does not publish or notify followers.
- Public publication submits content for public release.
- Fan mass-send is a separate active delivery operation with its own recipient scope and permissions.
- Success for one operation is not proof that another operation occurred.

## Session and browser safety

- Use a dedicated persistent browser profile for each account; never use the user's normal browser profile.
- Probe the existing session headless first. If the platform requests QR login, 2FA, CAPTCHA, identity verification or another security challenge, stop automation and let the user complete it in a headed browser. Never solve or bypass the challenge.
- Never run concurrent processes against one account profile.
- Before editing, verify the configured account identity and that the target editor is empty or in the expected state. Read the entered title/body back before saving.
- Save, media upload, publish and mass-send are non-idempotent actions. Do not blindly retry them after an ambiguous result. Inspect the account draft box, run ledger and platform state first.
- A UI toast or process exit code alone is not proof of a saved draft or public delivery. Use the current adapter's defined read-back/receipt and verify the exact account and draft.

## Authorization gates

- Draft preparation does not grant authority to publish, schedule publication or mass-send.
- Before any irreversible action, obtain explicit approval for the current run after presenting the account identity, exact content/title, action semantics, recipient scope (for mass-send), and intended time/timezone (when scheduled).
- Scheduled delivery is disabled by default in the documented design. Enabling it requires verified account capabilities, matching per-account flags, a one-run signed approval bound to the exact content/media hashes, and an external scheduler invocation.
- Never change account permissions, publish flags or schedule settings as part of routine draft preparation.

## Media and draft consistency

- Each article must use the intended account's media and a dedicated verified cover. Do not select arbitrary historical media as a fallback.
- Preserve the relationship between source article, rendered HTML, metadata, cover/body-image hashes and draft receipt when the current runner records them.
- An ambiguous create/update result must be reconciled against the same draft/account before a replacement submission. Do not create a second draft merely because the first response timed out.

## Implementation source of truth

The previous Skill documented an in-page session request to WeChat's operate_appmsg endpoint (including create/update modes). Treat that as historical adapter detail, not a command to reproduce manually. Inspect the current root-level adapter and tests before changing request construction or retry behavior.
