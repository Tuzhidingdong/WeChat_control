# OpenCode Go Model Governance via OpenCode CLI

## Purpose

All OpenCode Go Worker calls in this repository use one shared model-discovery and routing policy. Business modules must not maintain independent fixed model lists or bypass the central router.

The first runtime integration covers the existing Writer and Reviewer workers. The policy defines Translator, Recovery and Classification roles so later workers can use the same interface; those roles are not described as implemented until their execution paths exist.

## Catalog discovery and caching

- At the beginning of a daily Worker run, query the Go model directory at https://opencode.ai/inference/go/v1/models.
- Send JSON Accept and a project-specific User-Agent; use a bounded timeout.
- Validate a non-empty data array, object entries and unique non-empty model IDs.
- Persist the complete model objects without reducing them to a fixed name list. This retains context limits, provider metadata and price rules.
- Store the raw response data at data/runtime/opencode/go_models_cost.json and refresh metadata/SHA-256 at go_models_cost.meta.json.
- Write snapshots atomically. A malformed or failed live response must not replace the last valid snapshot.
- If the query fails, use the last valid cache and mark the source stale_cache. Continue with the last successful snapshot and report its original fetch time and the refresh warning.
- If neither a valid live response nor a valid cache exists, stop before starting any Worker. Never fall back to an undocumented hard-coded model ID.
- Fetch once per Python process/project and reuse the same snapshot across both account runs and all Worker roles in that process.

## Pricing and routing order

1. Eligible models with confirmed zero input, output, cache-read and cache-write prices.
2. Authorized paid models, ordered by estimated task cost from lowest to highest.
3. Models with unknown or unparseable prices are not automatically treated as free.

Estimated task cost:

(input_tokens × input_rate + output_tokens × output_rate + cache_read_tokens × cache_read_rate + cache_write_tokens × cache_write_rate) / 1,000,000

Rates are USD per million tokens, matching the supplied price-query output. Per-role token estimates are configurable and must be calibrated from observed usage. Cache-read tokens are separate from ordinary input tokens.

The full model object is preserved. Until all context/time-dependent price tiers are explicitly parsed and tested, the initial router uses the highest published numeric rate as a conservative upper bound. It must not assume a cheaper long-context or off-peak rate without evidence. If a price component cannot be parsed, the model is excluded rather than guessed to be free.

## Paid fallback and quota controls

Paid fallback is controlled independently at global and per-role level. The example policy ships with paid fallback disabled, empty paid-model allowlists, no configured task cost cap, and allow_over_limit false. This means the initial runtime will choose eligible free models but will not call a paid model until the project owner explicitly configures:

- global paid_fallback_enabled;
- the role's allow_paid_fallback;
- exact allowed_paid_model_ids;
- max_estimated_cost_usd per task.

This is a deliberate spending safeguard, not a change to the free-first ranking rule. When paid fallback is authorized, candidates are ranked by estimated cost ascending after all eligible free models.

allow_over_limit is separate from price ranking and remains disabled by default. A catalogue price is also not the same metric as actual account billing or Go allowance consumption; usage fields are collected from the OpenCode CLI session export and JSONL events when available.

The Go model catalogue does not prove that the local OpenCode CLI/provider can invoke every listed model. The actual `opencode run` invocation is the final availability check. Unavailable models are recorded with the CLI exit/error result; only the next model already authorized by the routing policy may be attempted.

## Worker roles

| Role | Responsibility | Selection considerations |
|---|---|---|
| translator | Full paper translation | Long context, faithful translation, stable chunk output |
| writer | Original WeChat article | Chinese writing and scientific comprehension |
| reviewer | Translation/article audit | Reliable reasoning and unambiguous PASS/FAIL |
| recovery | Targeted repair | Prefer a model different from the failed model |
| classification | Topic/metadata classification | Low cost and latency |

Every role uses the same catalogue, router, fallback and usage functions. Role-specific capability thresholds, token estimates, allowlists and cost ceilings live in one policy file.

## Usage and audit records

Every current Writer/Reviewer model attempt appends a record to data/runtime/opencode/model_usage.jsonl: UTC timestamp, role, model ID, OpenCode job ID, terminal state, elapsed time, live/stale-cache catalogue source, pricing class, estimated task cost and usage fields parsed from the OpenCode CLI session export and JSONL event stream.

Prompt contents, cookies, credentials, access tokens and private account content must never be written to this file. Telemetry failure must not make a successful Worker task fail.

## Local configuration

Copy the example policy to the ignored local file:

    Copy-Item config/opencode_models_policy.example.json config/opencode_models_policy.json

The token estimates in the example are starting estimates, not measured values. Calibrate them using the usage ledger before setting realistic cost ceilings.

## Implemented scope and remaining work

Implemented:
- live Go catalogue refresh and validation;
- lossless raw model cache, atomic replacement and SHA-256 metadata;
- last-good-cache fallback;
- free-first role routing and paid-model allowlist/cost-ceiling guard;
- Translator/Writer/Reviewer integration using one catalogue snapshot per process/project;
- per-attempt usage JSONL records;
- model routing metadata in the legacy bundle result.

Still to implement:
- independent Recovery and Classification Worker execution paths;
- real-paper qualification of the new Translator Worker, including section-boundary handling and deeper unit/formula/reference coverage;
- schema-aware pricing for every context/time tier after representative payloads are captured;
- model-specific capability/quality qualification using Golden Tasks;
- calibrated role token estimates and any user-selected paid fallback budgets;
- full Pipeline Orchestrator state machine.


## OpenCode CLI execution

The Python Controller imports `scripts/opencode_cli_runner.py`, which starts one ordinary `opencode run --standalone --format json` subprocess per Worker. CLI authentication inspection (`auth --standalone list --format json`) and completed-session recovery (`session --standalone export <session-id>`) also use private, short-lived Standalone servers; they do not attach to or start OpenCode's persistent background service. The CLI uses the locally configured `opencode-go` provider credentials; the auth list confirms that credentials are configured, but does not prove that a live inference request will authenticate. The first actual Worker request is the live authentication check. No Antigravity, MCP host or legacy `opencode_go_worker_core` bridge module is required.

The runtime executable is discovered from `OPENCODE_CLI_PATH` or `PATH`. The Windows launcher stores the resolved executable path in the ignored local `config/windows_runtime.json`. Model IDs from the Go catalogue are passed to OpenCode as `opencode-go/<model-id>`. Every current Translator/Writer/Reviewer call site requests a fresh role-specific session (`session_strategy="new"`). The CLI adapter explicitly rejects `reuse` or `fork` instead of silently ignoring the request; session reuse is not enabled until its context-boundary and recovery rules are implemented and tested.

Each local Worker Job has a durable directory under `data/runtime/opencode/cli_jobs/<job-id>/`. The Python Controller records the PID and OS process-creation token (to avoid confusing a reused PID with the Worker), role, worker slot, model, session ID, input signature, task SHA-256, complete Worker Agent SHA-256, output paths, exit code, parsed usage and final-result hash. If a crash occurs before the upper-level sidecar receives its Job ID, the next dispatch searches this ledger: an exact unresolved Job is reattached, an exact completed Job is reused, and any conflicting or multiple unresolved Jobs block dispatch. CLI JSONL events are retained locally for troubleshooting; sanitized diagnostic bundles intentionally exclude raw events and task prompts.

The Worker Agent is read-only and is limited to `read` and `glob`; it cannot use `grep` (which searches by expression rather than target path), shell, edit/write/patch, subagents, MCP or web tools. The Python Controller verifies the exact permission rule list and complete Agent-file hash both during preflight and immediately before each dispatch, then persists the Worker final response using the existing SHA-256 artifact protocol. Orphan recovery is also bound to that same Agent-file hash, model, task signature and output path.

Model usage reporting distinguishes input, output, reasoning, cache-read and cache-write tokens when the CLI session export exposes those fields. If a field is not available from the CLI session, it is recorded as unavailable rather than guessed.
