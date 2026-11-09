---
name: wechat-control
description: "Daily AI/science news discovery, source-backed Chinese article writing, WeChat formatting, draft creation, and separately authorized publication or fan mass-send. Use when the user asks for AI/science technology news, WeChat Official Account articles, daily briefings, draft preparation, publication, or mass-send."
---

# WeChat_control — Daily AI & Science Publishing

## Mission

Operate a source-first editorial and publishing workflow for the user's WeChat Official Accounts. The system may discover international AI, research, and technology news; prepare a ranked editorial brief; write a Chinese-language synthesis; render a mobile-friendly WeChat article; save an account-specific draft; and, only when the account permits and the user explicitly authorizes the current run, publish or mass-send it.

This is not a content-spinning or full-article translation tool. Do not reproduce entire copyrighted news articles or papers. Extract and explain verifiable facts in original Chinese prose, preserve source attribution, and separate reporting from analysis.

## User-selected operational decisions

- Publication mode is **per account**. `publish_mode` is either `publish` (public article, no notification to all followers) or `mass_send` (active message delivery to followers). Never silently substitute one for the other.
- Browser strategy is **headless-first**. Try an isolated persistent Playwright profile in headless mode. If the session has expired or a QR/CAPTCHA/2FA/security verification is required, close the headless context and request a human to complete verification in the same isolated profile using a headed browser. Never bypass verification.
- Browser automation follows the user's two-phase lifecycle, SPA state guard, DOM batch-read, deterministic focus check, file-input direct upload, and three-strike circuit breaker requirements in `docs/BROWSER_AUTOMATION.md`.

## Mandatory safety boundaries

1. **Never infer publish permission from a successful token request.** Verify actual account permissions in the Official Account backend. `doctor` reports credential/token health, not publication authorization.
2. **Draft, publish and mass-send are distinct.** `draft/add` creates a draft only. `freepublish/submit` publishes a public article without actively notifying all followers. `message/mass/sendall` sends a message to followers. Report the precise action and final result.
3. **High-impact actions require explicit current-run authorization.** Before `publish` or `mass-send`, summarize account display name/key, action semantics, article title, draft `media_id`, recipient scope, and planned time. Obtain the user's explicit approval in the current conversation. Do not treat old approval, a configuration flag, or a scheduled time as consent.
4. **Mass-send is irreversible from the user's point of view.** For send-to-all, state that all eligible followers are targeted and that platform limits, review, and delivery status apply. Do not send again after a timeout or ambiguous result until status is checked.
5. Scheduled mass-send remains disabled by default. Even when `allow_scheduled_mass_send=true`, each scheduled job must carry a one-run approval record created by the user. Do not create unattended mass-send from a general “daily automation” request.
6. Never print, expose, commit, or copy AppSecret, access tokens, cookies, QR payloads, or browser-profile contents. Credentials come only from environment variables referenced by `config/accounts.json`.
7. Stop on verification pages, account mismatch, permission errors, editor ambiguity, unknown modal dialogs, unsaved SPA state, or a third interaction failure. Preserve the page/profile and report the blocker.
8. Never retry an API POST that creates a draft, publishes, or sends when the outcome is ambiguous. Record `outcome_unknown`, query status/records, then ask before another irreversible action.

## Aequo-oriented editorial growth (mandatory)

The primary business objective of this channel is qualified traffic to https://www.aequoai.com/, not broad AI-news reach. Follow docs/EDITORIAL_GROWTH_STRATEGY.md and config/editorial.json.

- Select topics for researchers and R&D teams in chemistry, materials, energy, environmental science, computational modeling, scientific machine learning, research data, and domain-specific scientific agents.
- Rank by website relevance and audience fit as well as freshness and source trust. Do not select unrelated consumer AI stories merely because they trend.
- Each proposed topic must state its matching editorial pillar, target reader, scientific/technical problem, and why the story is relevant to Aequo's positioning.
- If no candidate clears the relevance threshold, publish fewer articles or none; never weaken the threshold to fill a quota.
- The article itself must deliver standalone value. Do not turn every post into a company advertorial. Use one contextual, restrained CTA only where it genuinely follows from the subject.
- Use the generated UTM-tagged CTA URL in the editorial brief. Track the article-specific UTM content in website analytics. Do not invent deep-link paths; use the confirmed homepage until a landing page is verified.
- Never claim Aequo offers a specific service, product, customer case, benchmark, or result unless supported by the website or materials explicitly supplied by the user.

## Daily workflow

### A. Prepare the research run

Run:

```bash
python scripts/run_daily.py --prepare-only
```

The CLI executes:

1. `collect_sources.py`: RSS, Atom, and JSON Feed retrieval with timeouts, bounded concurrency, per-source health reporting, and a bounded lookback window.
2. `deduplicate.py`: canonical URL and conservative exact-title deduplication. Do not merge distinct stories merely because they share keywords.
3. `rank_articles.py`: freshness, source trust, topical relevance, and available summary depth scoring. Scores are editorial aids, not truth labels.
4. `compose_article.py`: creates an editable Chinese article workspace and source manifest.

Read the run's `source_health.json`, `editorial_brief.md`, `ranked.json`, and `sources.json`. Do not hide collection errors. For selected high-impact stories, read the original primary source and a second independent source where available. RSS titles/descriptions alone are not enough to support detailed claims.

### B. Editorial composition

Write `article.md` in Chinese. Before drafting, identify the target reader, reader problem, Aequo content pillar, and one natural conversion path. Standard format:

- Clear, informative title; avoid sensationalism.
- A short abstract / lead paragraph that states the main development and why it matters.
- A coherent editorial through-line; do not mechanically translate one source after another.
- Explain technical terms on first use without flattening important nuance.
- Preserve original names, dates, versions, units, and numerical values. Check all derived percentages and comparisons.
- Separate confirmed facts, source claims, and the editor's analysis. Use “据…报道/论文称” when a claim is source-attributed rather than independently established.
- Mention material limitations, caveats, uncertainty, and conflicting reports.
- Link every material claim to a source. Include the original paper, company release, institutional page, or official documentation where possible. Add the configured Aequo CTA near the end only when topic-fit is clear; use its UTM URL and do not add unsupported service promises.
- Never invent quotations, experiments, benchmarks, people, funding, or first-hand experience.
- Do not translate an entire paywalled or copyrighted article. Summarize only what is necessary and use original analysis.
- Article size and item count should follow evidence quality. Do not fill a quota with weak stories.

Update `metadata.json` with `title`, `author`, `digest` (<=120 chars), `cover_image` (local path relative to run directory), `source_url` if appropriate, and account/mode information.

### C. Render and validate

```bash
python scripts/render_wechat.py work/<run-id>/article.md
python scripts/preflight.py work/<run-id>/article.html --metadata work/<run-id>/metadata.json
```

Resolve every P0 error. Review warnings. Confirm title, cover, source links, image local paths, mobile legibility, and that image URLs will be replaced with WeChat CDN URLs by the API adapter. The HTML renderer uses inline styles; do not add external stylesheets or JavaScript.

### D. Create a WeChat draft

Resolve the target account from `config/accounts.json`. If multiple accounts are enabled and the user has not chosen one, ask which account. Run `doctor` as a credential/connectivity check, then create the draft:

```bash
python scripts/wechat_api.py doctor --account <account-key>
python scripts/wechat_api.py draft --account <account-key> --article work/<run-id>/article.html --metadata work/<run-id>/metadata.json
```

The adapter uploads the cover as permanent image material and local body images through the WeChat body-image endpoint, replaces their local references with WeChat CDN URLs, calls `draft/add`, and records the returned `media_id`. A successful draft is not a publication.

### E. Final action by account policy

Read the account's `publish_mode` and `allow_api_*` flags. Confirm actual permissions with the user/account owner and inspect the draft before sending.

For public publication:

```bash
python scripts/wechat_api.py publish --account <account-key> --media-id <draft-media-id> --expected-account <account-key> --confirm-publish
```

For fan mass-send:

```bash
python scripts/wechat_api.py mass-send --account <account-key> --media-id <draft-media-id> --expected-account <account-key> --confirm-mass-send --target all
```

The flags are necessary CLI guards; they do not replace the Skill's current-turn user approval. Do not execute either command before approval. Poll final task state:

```bash
python scripts/wechat_api.py status --account <account-key> --kind publish --task-id <publish_id>
python scripts/wechat_api.py status --account <account-key> --kind mass-send --task-id <msg_id>
```

A task-accepted response is not a final success. Mark `published` / `mass_send_complete` only after the WeChat result confirms it. If the API does not provide a definitive state, report `pending` or `needs_manual_verification`.

## Scheduled publish or mass-send

Scheduled delivery is disabled by default. Do not enable it or issue an approval merely because the schedule config exists. A specific article must have been reviewed, preflighted, and created as a WeChat API draft first. Obtain the user's explicit current-run approval for the exact account, action, article, recipient scope, execution time, and expiry.

The local schedule config must have enabled=true and mode exactly matching the action. The account must independently allow both the API action and the matching scheduled action. The environment must contain the configured HMAC key (32 UTF-8 bytes minimum). The signed approval binds account/display name, media_id, title, exact article HTML and metadata hashes, cover and body-image hashes, execution time, expiry, and recipient scope. See docs/WECHAT_OPERATIONS.md.

Issue only after the user has approved the reviewed draft:

```bash
python scripts/scheduled_dispatch.py issue --account <account-key> --expected-account <account-key> --action publish --media-id <media-id> --article work/<run-id>/article.html --metadata work/<run-id>/metadata.json --execute-at <ISO-8601-with-offset> --expires-at <ISO-8601-with-offset> --confirm-publish-scheduled
```

For mass_send, set --action mass_send and use --confirm-mass-send-scheduled. A Windows Task Scheduler or external scheduler may invoke scheduled_dispatch.py execute at the due time. This repository does not install or enable such a scheduler. Approvals are one-use; they are consumed before the API POST, and a timeout/crash blocks reuse. Execute returns submitted, never published or mass_send_complete. Query the WeChat task status afterward. The ordinary wechat_api.py --scheduled option remains blocked.

## Browser controls

The browser adapter is a guarded alternative for UI-only operations and manual login recovery. It is not a bypass around API permissions. Use a dedicated profile_dir per account and never start two browser contexts against the same profile.

Install Playwright and copy config/browser.example.json to config/browser.json. The live editor selectors are deliberately not guessed. Inspect the authenticated editor first:

```bash
python scripts/browser_control.py inspect-editor --account <account-key> --browser-config config/browser.json
```

Set the exact editor_url, account_name, title, body, save_draft, and (when local images are present) image_file_input selectors based on the current account page. Also replace the example display_name in config/accounts.json with the exact account name shown in WeChat; the browser draft command compares both values before writing. Configure a save_success_marker observed after a real save. Then the UI draft workflow is:

```bash
python scripts/browser_control.py draft --account <account-key> --browser-config config/browser.json --article work/<run-id>/article.html --metadata work/<run-id>/metadata.json
```

It refuses to overwrite a non-empty editor; validates title/body focus; pastes HTML through the browser clipboard; uploads local body images through the configured hidden file input and verifies a new WeChat CDN URL; reads title/body back; and clicks save exactly once. Unknown dialogs or ambiguous selectors stop the run. Idempotent interactions get at most two retries; upload/save are never blindly retried. A per-account/article attempt ledger blocks a repeated browser save when the previous outcome was accepted or unknown. Failure diagnostics are written locally under data/browser-diagnostics/<account>/. The body editor must be in the top-level document; iframe-based editors are not yet supported.

A visible UI save-success marker is only browser-side confirmation, not an API media_id. This browser command never publishes or mass-sends. For the API route, use the API draft workflow above. QR/2FA/CAPTCHA must be completed manually in the headed browser; never bypass verification.

## Final report

Always report:

- Run ID and date/timezone.
- Sources checked, errors, candidate count, selected topics, and why they were selected.
- Article title, local Markdown/HTML paths, cover and image status, preflight errors/warnings.
- Target account and configured `publish_mode`.
- Exact WeChat state: local draft / WeChat draft / publish submitted / published / mass-send accepted / mass-send complete / unknown / blocked.
- `media_id`, `publish_id`, `msg_id`, public article URL, or exact blocker when returned.
- Never call a draft or task submission a successful fan-facing delivery.
