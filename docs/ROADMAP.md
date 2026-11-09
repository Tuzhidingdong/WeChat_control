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
- [x] Batched DOM session probe and known-safe notice guard
- [ ] Actual WeChat editor automation with unique editor identity and SPA dirty-state gate
- [ ] Deterministic focus validation and editor-specific rich-text injection
- [ ] File-input direct upload and CDN-ready image verification
- [ ] Three-strike circuit breaker integrated into every UI interaction
- [ ] Browser screenshots and sanitized failure artifacts
- [ ] Headless stability qualification across repeated account sessions

## Phase 3 — Scheduling, callbacks and production monitoring

- [ ] Scheduler integration that calls an installed Agent runtime for editorial composition
- [ ] One-run, expiring approval records for scheduled publish/mass-send
- [ ] WeChat callback receiver for publish/mass-send completion where enabled
- [ ] Delivery/recipient count reconciliation and quota-aware scheduling
- [ ] Multi-account schedule orchestration and notifications
- [ ] Retention/cleanup policies for source snapshots, profiles, tokens, and artifacts

## Release gates

- No real-account call without account-owner setup and permissions check.
- No fan mass-send until a separate test account validates API request shape, permission, quota, result state, and recipient scope.
- No unattended scheduled mass-send without explicit account-level opt-in and a one-run approval artifact.
- No default headless publishing claim until stability has been measured on the target account.
