# Architecture

## Target hybrid pipeline

The repository contains two generations of workflow: a newer feed-first article/draft path and a legacy literature-intensive path. The target is to unify their orchestration without replacing the legacy research algorithms that have already been tuned against real papers.

~~~mermaid
flowchart TD
    A["Python Controller"] --> CLI["OpenCode CLI subprocess<br/>standalone / JSONL / local Job + PID + Session"]\n    CLI --> GO["OpenCode Go<br/>model inference provider"]\n    A --> MG["OpenCode Model Governance<br/>live catalogue / stale cache / free-first / cost guard / usage"]
    A --> B["Source discovery / topic selection"]
    B --> C{"Content route"}
    C -->|"News / tools / policy"| D["Source evidence package"]
    C -->|"Academic deep-read"| E["LiteratureHarvester<br/>DOI / journal rules / OA / institutional WebVPN"]
    E --> F["Original PDF + source metadata"]
    F --> G["LiteraturePdfExtractor / PyMuPDF<br/>text, figures, captions, subpanels"]
    G --> H["Paper Evidence Package"]
    H --> I["OpenCode CLI Translator Worker<br/>OpenCode Go model / section/chunk full-text translation"]
    I --> J["Translation QA<br/>deterministic checks + Reviewer"]
    J --> K["Complete Translation Package"]
    D --> L["Editorial Writer"]
    K --> L
    H --> L
    L --> M["Article Reviewer + deterministic grounding gate"]
    M -->|"PASS"| N["WeChat renderer / preflight"]
    M -->|"FAIL"| O["Targeted repair / bounded model fallback"]
    O --> M
    N --> P["Delivery adapter<br/>official API / browser / legacy internal adapter"]
    P --> Q["Draft ledger and verification"]
~~~

This is the target architecture. Windows Task Scheduler or a double-click BAT starts the Python Controller; the Controller invokes OpenCode CLI directly. No Antigravity process, MCP host or custom Worker Bridge service is required. This PR branch now wires the independent paragraph/chunk Translator Worker and translation quality gate into the legacy academic deep-read flow. The full run/account/article state machine, section-heading mapping and real-paper qualification remain staged work.

## Design boundaries

- **OpenCode Model Governance:** one shared model catalogue/cache, role-aware free-first router, paid allowlists/cost caps, over-limit guard and usage ledger. Translator/Writer/Reviewer workers use it; future Recovery and Classification workers must use the same interface.
- **Pipeline Orchestrator:** owns run state, per-paper checkpoints, bounded retries, fault classification, fallback policy, partial success, topic replacement, and draft idempotency/ambiguity handling.
- **Research Engine — deterministic acquisition:** retains DOI resolution, journal allowlists, OA checks, publisher endpoints, institutional WebVPN access, PDF signature validation, raw-PDF preservation, and source metadata.
- **Research Engine — deterministic extraction:** retains PyMuPDF parsing, page/text-block extraction, figure geometry inference, composite figure export, caption matching, subpanel inventory, and evidence links. LLMs must not replace these extraction algorithms.
- **Research Engine — semantic translation:** a separate read-only OpenCode CLI Translator Worker, using OpenCode Go models, translates the complete extracted paper section by section. Chunk outputs, hashes, source mapping, model/task identity, attempts, and QC results are saved independently of article writing.
- **Editorial Engine:** Writer creates original Chinese WeChat content from the Paper Evidence Package and a QC-passed Full Translation Package. Reviewer checks grounding, scientific accuracy, content safety, length, and formatting.
- **Deterministic formatting and validation:** renderers, typesetters, preflight checks, figure/caption assertions, and WeChat request builders remain code-owned responsibilities.
- **Delivery:** draft creation is distinct from public publication or fan mass-send. Official API, browser automation, and the legacy internal multi-article adapter are separate adapters with account-specific permissions and idempotency handling.
- **Credentials and identity:** account tokens, AppSecret values, VPN cookies, browser profiles, and private account content remain local and account-scoped. No secrets belong in Git.

## Research artifact contract

For academic deep-read papers, the Research Engine produces two separate inputs for the Editorial Engine:

1. **Paper Evidence Package:** original PDF reference and hash, extracted text, paper metadata, figure assets, original captions, subpanel manifest, source page references, and extraction status.
2. **Full Translation Package:** section-ordered Chinese translation, separately translated figure captions, source-to-target chunk mapping, translation manifest, and translation review report.

The full translation is an internal research artifact, not the public WeChat article. The Writer may synthesize and reorganize evidence into an original article, but it may not claim partial input is a full translation or invent information absent from the paper.

See [RESEARCH_ENGINE.md](RESEARCH_ENGINE.md), [MODEL_GOVERNANCE.md](MODEL_GOVERNANCE.md), and [PIPELINE_RECOVERY.md](PIPELINE_RECOVERY.md) for the research, model-routing and recovery contracts.

## Existing and target paths

- The feed-first path remains appropriate for news, policy, open-source tools, and other non-paper content.
- The literature-intensive path remains available for academic deep-read tasks and must retain its existing acquisition, WebVPN, PDF extraction, figure-processing, and evidence-grounding behavior.
- The target is a single orchestrated run model with content-specific branches, not forcing every article through paper translation.
- The current run_daily.py and legacy run_daily_draft.py are not yet a fully unified implementation. Integration must be incremental and regression-protected.

## Unified operator entry point

scripts/run_daily.py is the operator-facing entry point:

- python scripts/run_daily.py --workflow prepare runs the newer feed-first collection, deduplication, ranking and source-backed workspace preparation. Agent composition and rendering remain a separate step in this workflow.
- python scripts/run_daily.py --workflow drafts --accounts all dispatches the legacy fully automated multi-article draft workflow for both accounts.
- The drafts workflow also accepts one account key: guoke_lowcarbon or research_subscription.
- scripts/run_daily_draft.bat now delegates to the unified CLI for the scheduled two-account run.
- scripts/run_dual_account_pipeline.py remains as a compatibility adapter.

This is a unified command surface and account dispatcher, not yet the final shared state-machine implementation. The feed-first prepare path and legacy literature-intensive draft path still have separate internal stage implementations. The target Pipeline Orchestrator will progressively unify their run state, checkpoints, retries and delivery ledger without replacing the specialist Research Engine algorithms.

## Local artifact layout

~~~text
work/<run-id>/
  collected.json
  source_health.json
  deduplicated.json
  ranked.json
  editorial_brief.md
  article.md
  metadata.json
  sources.json
  article.html
  preflight.json
  publication.json

data/
  literature_cache/<doi>/
    paper.pdf
    pdf_extracted/
    translation/
  token-cache/<account>.json
  publication-ledger/<sha256>.json
  browser-profiles/<account>/
~~~

The data/ and work/ directories are gitignored. Never commit live credentials, access tokens, VPN session files, browser profiles, or private account content.


## Delivery correctness implementation

The current legacy draft adapter uses a shared deterministic cover/body collision check and a fingerprinted draft-delivery ledger. The ledger distinguishes `SUBMITTING`, `OUTCOME_UNKNOWN`, `REJECTED`, `COLLECTION_PENDING`, and `COLLECTION_CONFIGURED`. `COLLECTION_CONFIGURED` means each saved draft article's native collection was selected in the authenticated editor and read back after reopening; public album membership remains pending publication and a separate album-list verification. Per-account run journals capture stage transitions, while Writer slot cache reuse is gated by complete input and output hashes. These safeguards are implemented incrementally and do not yet constitute the full Pipeline Orchestrator or automatic stage-by-stage resume engine.

The two accounts share the same WeChat body renderer. Their collection links, native collection mappings and profile cards remain account-scoped. The saved-draft editor adapter performs the collection selection through configured live selectors and verifies it after reopening; a footer link alone is never proof of assignment. Public album visibility is still a post-publication verification step. See [DELIVERY_SAFETY.md](DELIVERY_SAFETY.md).
