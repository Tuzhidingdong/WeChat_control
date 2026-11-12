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


## Unified legacy/new workflow merge track

The feed-first path remains the default content-discovery and article-workspace path for news, tools and policy. The legacy literature-intensive path is integrated incrementally through adapters; its verified DOI, institutional WebVPN, PyMuPDF and figure-grounding behavior must not be rewritten during the initial merge.

### Foundation implemented in this branch

- [x] Define the hybrid architecture and separate Paper Evidence Package / Full Translation Package.
- [x] Define full-paper translation requirements and record the current 32,000-character truncation/Translator gap.
- [x] Add shared OpenCode Go catalogue refresh, full raw snapshot, atomic cache, SHA-256 metadata and last-good-cache fallback.
- [x] Add role-aware free-first routing and paid-model allowlist / per-task cost ceiling.
- [x] Connect existing Writer and Reviewer workers to the shared model router; remove the hard-coded free-model list.
- [x] Share one catalogue snapshot across both account runs in a process.
- [x] Record Writer/Reviewer attempts and returned usage to the gitignored JSONL ledger.
- [x] Require exactly one explicit Reviewer PASS before legacy article assembly.
- [x] Keep root Skill as a compatibility copy of the canonical .agents Skill.
- [x] Add unified scripts/run_daily.py workflow/account CLI and route the Windows scheduled draft batch through it.
- [x] Implement the independent paragraph/chunk Translator Worker, atomic chunk checkpoints, translation manifest, numeric-token guard, separate figure-caption translation and Reviewer TRANSLATION_STATUS: PASS gate; automated tests are added but awaiting execution.

### Remaining merge phases

0. **Protect Research Engine behavior:** create Golden Regression Fixtures from real papers for DOI/PDF/WebVPN, text, figure geometry, captions, subpanels and grounding.
1. **Complete model governance:** capture live catalogue payloads; validate context/time pricing tiers; calibrate task token estimates and model capability/quality qualification. Recovery and Classification workers still need runtime paths using the shared router.
2. **Build Pipeline Orchestrator:** run/account/article state machine, checkpoints, event log, bounded retries, fault classification, partial success and topic replacement.
3. **Integrate Research Engine:** adapt existing Harvester/Extractor/Typesetter interfaces without replacing deterministic algorithms or institutional access.
4. **Qualify Translator Worker:** execute its automated tests, validate against representative real papers, add stable section-heading mapping and broaden deterministic checks for units/formulae/references beyond the initial numeric-token guard.
5. **Unify Writer and Reviewer:** Writer consumes complete evidence/translation packages; Reviewer FAIL remains fail-closed.
6. **Unify delivery adapters:** official API, Browser and experimental legacy internal multi-article adapter, with reconciliation ledger and account isolation.
7. **Unify configuration and operator documentation:** one canonical Skill, config templates, recovery rules and health metrics.
8. **Dual-account end-to-end qualification:** success, partial success, stale catalogue, WebVPN expiry, Worker fallback and ambiguous draft scenarios.

Do not mark a phase complete until its acceptance tests have been run and recorded. A design document or interface stub is not runtime integration.


## Delivery-correctness follow-up (2026-11-12)

- [x] Add cover CDN/file-ID collision gate against body images.
- [x] Add fingerprinted draft submission intent, atomic ledger updates, ambiguity blocking and confirmed-draft reuse.
- [x] Record per-account pipeline stage transitions and interrupted-stage detection.
- [x] Require complete Writer slot input/output manifests before disk-cache reuse.
- [x] Configure bounded Windows Scheduled Task restarts, execution limit and overlap prevention; allow explicit `WECHAT_PYTHON` selection.
- [x] Make collection-link-only status explicit and add a private-config template.
- [ ] Implement authenticated native WeChat album assignment from the draft editor and verify membership by reading the target album. The current footer link is not native membership.
- [ ] Upgrade the run journal into a true stage-resume engine; current journal records progress/interruption, while full restart skipping is not yet implemented.
- [ ] Add two-account Golden HTML comparison and live mobile/desktop rendering qualification.
- [ ] Run the expanded test suite on an allocated CI runner and complete real-account failure-injection tests.
