# Browser automation

## Two-phase session lifecycle

1. Use one isolated persistent profile per Official Account; never use the user's normal Edge/Chrome profile.
2. Launch the persistent context headless first.
3. When an expired session or QR/2FA/security wall is detected, close the headless context and reopen the same profile headed. A human completes verification. The automation never solves or bypasses a challenge.
4. Never run two processes concurrently against one profile.

## Inspect before automating

Copy config/browser.example.json to config/browser.json, then run:

    python scripts/browser_control.py inspect-editor --account <account-key> --browser-config config/browser.json

The inspection command returns a batched list of visible inputs, text boxes, buttons, contenteditable candidates, hidden file inputs, and iframe metadata. The current draft adapter does not edit iframe-contained editors; if the body editor is inside an iframe, stop and implement/test a frame-aware adapter before configuring selectors. It does not change content. Select the title, body, save-draft, and (when used) file-input selectors from the real authenticated account page and enter them in the ignored local config file. Do not copy selectors from screenshots, old tutorials, or another publisher's code without checking the live page.

Each action requires the configured selector to match exactly one element. Browser draft creation also requires selectors.account_name to identify the visible official-account name and compares it with the real display_name in config/accounts.json. A mismatch or placeholder account name stops the run. Ambiguous or missing selectors stop the run. editor_url must be copied from the exact new-draft page in the user's authenticated session and must use HTTPS on mp.weixin.qq.com. save_success_markers must be text actually observed after saving and must be absent immediately before the save click (to prevent a stale toast from being treated as success).

## Guarded draft creation

    python scripts/browser_control.py draft --account <account-key> --browser-config config/browser.json --article work/<run-id>/article.html --metadata work/<run-id>/metadata.json

The command:
- refuses to overwrite an editor that already contains a title/body or dirty marker;
- opens only the configured editor URL and never navigates away from substantive unsaved content;
- checks activeElement before clipboard input;
- inserts HTML through the browser clipboard and native paste path, not generic innerHTML mutation;
- reads the title and body back from the configured editor before saving;
- uses a single, non-retried save-draft click and waits for a configured success marker;
- never clicks publish, schedule, or mass-send.

Local body images emitted by render_wechat.py using data-local-path are validated as JPG/JPEG/PNG below 1 MiB and uploaded at the current editor caret with a configured input[type=file] selector plus Playwright set_input_files(). Each upload is single-attempt (no blind retry) and must produce a new HTTPS URL on an allow-listed WeChat CDN host. This behavior and the exact selectors must be verified on the actual account.

Before entering content, the adapter writes a local attempt ledger keyed by account + title + HTML content immediately before content entry. A repeated run for the same content is blocked when the state is editing_started, editing_interrupted, submitting, draft_saved_ui_confirmed, or outcome_unknown. Inspect the WeChat draft box and the ledger before any manual recovery; never delete the ledger just to force a retry.\n\nAn article with remote images is accepted only when their hosts are in allowed_image_hosts. The browser route does not silently leave local file paths or external image URLs in the draft.


## Native collection assignment on saved multi-article drafts

The legacy multi-article draft workflow invokes `scripts/native_collection_assigner.py` only after the create request has returned a confirmed `appmsgid`. It opens that exact saved draft in the same account's authenticated Edge profile, switches each article by title, selects the account/pillar-mapped collection in the editor, saves the draft, reopens it, and reads every selection back.

The assignment adapter requires live selectors in local `config/browser.json`: `collection_article_item`, `collection_open`, `collection_search`, `collection_option`, `collection_confirm`, and `collection_selected`, in addition to `account_name`, `title`, and `save_draft`. Use `inspect-editor` on each account's actual editor to choose them. The article row is filtered by exact title; the result option and selected-state element must expose the exact configured collection name. Set `collection_unassigned_text` to the exact empty state shown by the account (example: `未添加`). A different pre-existing selection is never overwritten.

For the hidden collection-picker controls, use the interactive read-only inspector on an existing saved multi-article draft:

```powershell
python scripts/native_collection_assigner.py inspect --account <account-key> --appmsgid <numeric-appmsgid> --headed --hold-open
```

The command opens only that account's existing persistent Edge profile, verifies the configured account identity, and opens the exact saved draft. While the visible editor is open, reveal the collection picker for an existing article, but do not choose an option, confirm, or save. Return to the terminal and press Enter; the command captures a second DOM snapshot of the revealed controls and then closes the browser. It is read-only: no article content is changed and no draft is created or saved. Run separately for each account, using an existing multi-article draft belonging to that account. If the session or account identity cannot be verified, the command stops without opening a QR/login window or recreating the profile.

Before configuring selectors, inspect the exact saved multi-article editor without changing it:

```powershell
python scripts/native_collection_assigner.py inspect --account <account-key> --appmsgid <saved-appmsgid> --headed
```

The inspector prints visible inputs, tabs, buttons, list items and selector uniqueness counts from that draft's editor page. The collection search/result/confirm controls may be hidden until the picker is manually opened in the visible page; inspect again after opening it. Do not guess a selector or reuse one from another account.

For an already saved draft that needs repair, run:

```powershell
python scripts/native_collection_assigner.py --account <account-key> --appmsgid <saved-appmsgid> --headed
```

This command finds its ordered article targets in the local delivery ledger. It does not call the draft-create endpoint. On missing/ambiguous selectors, account mismatch, timeout or failed read-back, the saved draft remains intact and the ledger remains `NATIVE_ASSIGNMENT_PENDING`; rerunning the assignment command is safe because already-correct per-article selections are skipped. The save action is draft-only. It never clicks publish, schedule or mass-send.

`DRAFT_SELECTION_VERIFIED` means the native collection selection persisted in the saved draft editor and was read back after reopening. It is not proof of public album visibility; that requires a later post-publication album-list read-back.

## SPA and unsaved-state protection

- Before any URL change, batch-read the configured title/body and dirty marker. If any substantive value exists, navigation is blocked.
- Do not use page.goto() or SPA route actions to escape a dirty editor.
- Unknown modal dialogs are preserved and stop the run. Only the small allow-list of harmless save-success notices can be dismissed.
- No automatic recovery from unknown dialogs, permission prompts, account mismatch, or editor ambiguity.

## CDP efficiency and focus validation

- Passive DOM inspection uses one compact page.evaluate() snapshot.
- Never loop over nodes with get_attribute() calls.
- Before title/body/author/digest input, assert that document.activeElement is the configured editor or a descendant. Title, author, and digest values are read back exactly before continuing.
- After insertion, read committed title/body text back through the editor DOM. A mismatch blocks saving.

## Three-strike circuit breaker

A single idempotent interaction may be attempted three times total (initial attempt + two retries). The third failure immediately opens the circuit and creates a diagnostic report. Non-idempotent operations—image upload, save, publish, mass-send—are never automatically retried.

On failure, the CLI stores a screenshot and a sanitized diagnostic JSON under data/browser-diagnostics/<account>/. Browser profiles remain under the account-specific profile directory. The diagnostic JSON omits article text and form values. These files are local and gitignored. Inspect them before rerunning.

## What is and is not verified

The editor workflow is selector-driven and unit-tested without a live WeChat account. The live editor's exact selectors, clipboard behavior, image upload callback, save-success message, headless stability, and account-level permissions still require verification against the user's actual WeChat Official Account. A UI save marker is not an API media_id and is not proof of publication. No publish or mass-send step exists in this browser workflow.
