# Browser automation rules

## Two-phase lifecycle

1. Use one dedicated user_data_dir per WeChat account. Never point Playwright at the user's normal Chrome profile.
2. Launch launch_persistent_context(headless=True) first. Close the context before switching modes; never open two processes against the same profile.
3. If the page indicates login expiry, QR code, CAPTCHA, 2FA, or security verification, close the headless context and reopen the same profile headed. Ask the user to complete verification. Never automate or bypass it.
4. After manual verification, re-check the same page and session. If verification repeats or account identity is unclear, stop.

The current browser_control.py status command implements only session probing and safe headed fallback. It does not yet automate article editing.

## SPA navigation guard

- Never navigate away from an editor with unsaved substantive content.
- Before navigation, batch-read the current URL, editor count, visible editor text, save/dirty state, active element, dialogs, and relevant buttons with one page.evaluate() call.
- Save through the editor's trusted, visible save action and verify a successful save signal before navigation.
- dismiss_modal_guard may dismiss only a known harmless success/notice dialog. Unknown, destructive, permission, publish, and mass-send dialogs must be preserved for inspection.

## CDP communication cost

- Do not loop through locator.get_attribute() for every DOM node.
- Use a compact page.evaluate() snapshot for passive DOM inspection and batch extraction.
- Use Playwright Locator APIs for user-facing clicks, keyboard input, and file upload. Do not replace all editor operations with direct DOM mutation.

## Focus and editor state

- Before keyboard input, assert document.activeElement is the expected visible editable control.
- Editor-specific rich-text insertion must be tested against the current editor implementation. Re-read the editor's committed model/value after insertion; visual DOM text alone is insufficient.
- Do not use a generic innerHTML + dispatchEvent shortcut across editors.

## File upload

- Use the unique visible/attached input[type=file] with Playwright set_input_files().
- Verify expected file type/size, upload completion, non-zero image dimensions, and WeChat CDN URL before saving.
- Do not interact with operating-system file dialogs.

## Three-strike circuit breaker

- At most two retries for one idempotent UI interaction.
- The third failure stops immediately, preserves the page/profile and a sanitized screenshot/DOM snapshot, and reports exact stage, selector, visibility/enabled state, URL and attempt count.
- Never retry publish/mass-send clicks blindly. Query platform task state first.

## Headless qualification

Headless is preferred, not guaranteed. Measure success on the target account across login restoration, editor load, file upload, save verification, and repeated runs before claiming stable unattended operation. A session probe is not proof that a hidden editor action works headlessly.
