# Browser automation (Edge CDP, existing browser)

## Connection model

Browser automation attaches to the user's **already running, already logged-in** Microsoft Edge instance over the Chrome DevTools Protocol (CDP). It never launches a separate Edge profile, never copies/clears/recreates/migrates the user's profile, and never opens QR/login windows.

1. In Edge, open `edge://inspect/#remote-debugging` and enable remote debugging.
2. Confirm the page reports a server such as `Server running at: 127.0.0.1:9222`.
3. Keep the relevant WeChat Official Account tabs/pages open in that Edge session.

Default CDP endpoint: `http://127.0.0.1:9222`.

To override the endpoint on this machine without editing shared config, copy `config/edge_cdp.example.json` to local gitignored `config/edge_cdp.json`:

```json
{ "cdp_endpoint": "http://127.0.0.1:9222" }
```

`config/browser.json` may also contain `cdp_endpoint`; `config/edge_cdp.json` takes precedence when present.

## Safety invariants

- **Reuse only:** connects with Playwright `chromium.connect_over_cdp(...)` and reuses existing browser contexts/pages.
- **No second browser:** if the endpoint is unavailable or the correct WeChat tab/account cannot be identified, automation fails with an explicit error and required user action. It does not create a fallback browser.
- **No implicit login:** login/verification state is never "fixed" automatically. On expired or unknown session state, stop and ask the user to complete login in the running Edge.
- **Identity verification:** the configured `selectors.account_name` must uniquely identify the visible account on the target tab, and it must exactly match `display_name` in `config/accounts.json`.
- **No unsaved navigation:** if the selected tab contains unsaved editor content/dirty marker, navigation is blocked.
- **Concurrency guard:** operations acquire a per-account local lock to prevent two processes operating the same account page concurrently.
- **Safe disconnect:** automation disconnects the CDP client only. It does not close user browser windows, contexts, or tabs.

## Status and inspection

```powershell
python scripts/browser_control.py status --account <account-key> --browser-config config/browser.json
python scripts/browser_control.py inspect-editor --account <account-key> --browser-config config/browser.json
```

These commands attach to the running Edge, locate a uniquely verified WeChat tab for the account, perform read-only checks, and disconnect without closing Edge or other tabs.

## Draft creation (browser adapter)

```powershell
python scripts/browser_control.py draft --account <account-key> --browser-config config/browser.json --article work/<run>/article.html --metadata work/<run>/metadata.json
```

The command:
- validates article/preflight and local idempotency ledger before mutating the editor;
- attaches to the running Edge and verifies the target account tab;
- refuses to overwrite an editor that already contains content or a dirty marker;
- fills configured title/author/digest/body fields with focus/read-back assertions;
- inserts body HTML via browser clipboard paste and uploads local images through the configured file input when required;
- performs a single, non-retried save-draft click and waits for configured save-success markers;
- never clicks publish, schedule, or mass-send;
- disconnects from Edge without closing the browser or user tabs.

A UI save marker is a browser-side confirmation, not an independently verified API `media_id` and not proof of publication.

## Native collection assignment on saved multi-article drafts

After a saved draft `appmsgid` is confirmed, native collection selection can be inspected/repaired on the running Edge.

Read-only inspection of an existing saved draft:

```powershell
python scripts/native_collection_assigner.py inspect --account <account-key> --appmsgid <saved-appmsgid> --headed --hold-open
```

Behavior:
1. Connects to the running Edge via CDP (no new browser/profile).
2. Finds the verified WeChat tab for the account and opens the exact saved draft (blocks if unsaved content would be lost).
3. Captures a read-only DOM snapshot before picker interaction.
4. With `--hold-open` in an interactive terminal, waits while you manually expand the collection selector in Edge, then captures a second snapshot after Enter.
5. Reports collection-selector candidates (including selector uniqueness) from the visible controls; it does **not** select, confirm, save, publish, or mass-send.
6. Disconnects without closing Edge or other tabs.

Repair/assignment (draft-only save + reopen/read-back verification):

```powershell
python scripts/native_collection_assigner.py assign --account <account-key> --appmsgid <saved-appmsgid> --headed
```

This uses the saved delivery-ledger targets for that exact draft/appmsgid, selects the mapped collection per article in the editor, saves, reopens, and read-backs selections. `DRAFT_SELECTION_VERIFIED` means the selection persisted in the saved draft editor; public album visibility remains pending publication.

## Required local configuration

- `config/accounts.json`: per-account `display_name` must match the visible WeChat account name.
- `config/browser.json`: `cdp_endpoint` (or local `config/edge_cdp.json`), `editor_url`, `save_success_markers`, `selectors.account_name`, editor selectors, and collection selectors/text.
- `config/collections.json`: per-account album mappings and profile-card assets.

Do not guess selectors. Each configured selector must match the intended live element unambiguously; ambiguous identity selectors fail closed.

## Diagnostics and limitations

- Endpoint unavailable: enable Edge remote debugging and confirm `127.0.0.1:9222` (or configured endpoint) is reachable.
- Account/tab not found: open exactly the correct logged-in WeChat page for the account in the running Edge and retry.
- Identity mismatch/unknown: fix the logged-in account or `selectors.account_name`; no login window is opened automatically.
- Legacy one-off helper scripts outside the main flow may still use older profile-based launch paths; the unified CDP connector is used by the core browser control, native collection assignment, autonomous preflight/session checks, and primary draft delivery/upload paths updated in this change.
- Live WeChat UI selectors, upload behavior, save markers, and account permissions must be validated against the actual account.
