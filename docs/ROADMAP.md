# Roadmap

## Phase 1 — Content pipeline and safe draft adapter

- [x] Configurable RSS / Atom / JSON Feed sources
- [x] Bounded collection concurrency, per-source errors, lookback filtering
- [x] Conservative URL/title deduplication
- [x] Explainable freshness/trust/relevance ranking
- [x] Source-backed editorial brief and article workspace
- [x] Lightweight Markdown → inline-style WeChat HTML renderer
- [x] Local preflight for metadata, images, HTML hazards and byte limits
- [x] Per-account publish mode and permission flags
- [x] Token caching and WeChat API draft creation
- [x] Separate freepublish/submit and message/mass/sendall adapters with CLI guards
- [x] Local ledger and ambiguous-outcome protection
- [ ] Real-account integration tests (requires user's account credentials/permissions)
- [ ] More feed adapters and richer article-body extraction

## Phase 2 — Browser automation and operational hardening

- [x] Optional Playwright persistent-profile bootstrap
- [x] Headless-first session probe with headed human-verification fallback
- [x] Batched DOM inspection and allow-listed harmless-notice guard
- [x] Selector-driven editor inspection command (live selectors are never guessed)
- [x] Unique title/body/save selector checks and non-empty-editor overwrite guard
- [x] SPA navigation guard for configured dirty marker and substantive editor content
- [x] Active-element focus assertion before title/body input
- [x] Native HTML clipboard paste with title/body read-back checks
- [x] Local JPG/PNG body-image validation, direct file-input upload, and CDN URL verification
- [x] Single-click save-draft action with configurable UI success-marker verification
- [x] Three-attempt cap for idempotent interactions; no blind retries for upload/save
- [x] Screenshot plus sanitized diagnostic JSON on failed draft runs
- [x] Per-account/article browser draft attempt ledger to block ambiguous or repeated save submissions
- [ ] Live-account validation of exact selectors, upload insertion behavior, save marker, and editor state model
- [ ] Headless stability qualification across repeated account sessions

## Phase 3 — Scheduling, callbacks and production monitoring

- [ ] Scheduler integration that calls an installed Agent runtime for editorial composition
- [x] HMAC-signed, one-run, expiring approval artifacts bound to account, media_id, source HTML, metadata, cover image and body-image hashes
- [x] One-time approval consumption, revocation, and fail-closed duplicate/ambiguous execution guard
- [ ] Install and qualify an OS/cloud scheduler trigger that invokes the Agent runtime and due approvals
- [ ] WeChat callback receiver for publish/mass-send completion where enabled
- [ ] Delivery/recipient count reconciliation and quota-aware scheduling
- [ ] Multi-account schedule orchestration and notifications
- [ ] Retention/cleanup policies for source snapshots, profiles, tokens, and artifacts

## Release gates

- No real-account call without account-owner setup and permissions check.
- No fan mass-send until a separate test account validates API request shape, permission, quota, result state, and recipient scope.
- No unattended scheduled mass-send without explicit account-level opt-in and a one-run approval artifact.
- No default headless publishing claim until stability has been measured on the target account.
