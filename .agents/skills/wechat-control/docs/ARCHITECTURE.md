# Architecture

```text
External feeds / official blogs / arXiv
            |
            v
   collect_sources.py ---- source_health.json
            |
            v
      deduplicate.py
            |
            v
      rank_articles.py ---- editorial_brief.md / ranked.json
            |
            v
     compose_article.py --- article.md / sources.json / metadata.json
            |
       Agent/editor writes original Chinese synthesis
            |
            v
    render_wechat.py ------ article.html
            |
            v
      preflight.py -------- preflight.json
            |
            v
   wechat_api.py draft ---- WeChat draft media_id
            |
       per-account mode + current-run approval
          /                         \
 freepublish/submit          message/mass/sendall
   publish status               mass-send status
```

## Design boundaries

- **Agent responsibilities:** editorial choice, primary-source reading, translation/synthesis, claim calibration, final approval dialog and report.
- **Deterministic script responsibilities:** feed parsing, URL canonicalization, dedupe, scoring, artifact writing, HTML conversion, local validation, token management, API request construction, and publication ledger.
- **Source records are append-only evidence for a run.** They include canonical URL, original title, publisher, publication time, retrieval time, trust weight, and ranking breakdown.
- **No model API credentials are embedded in this repo.** Feed collection and API adapters use local configuration and environment variables.
- **WeChat identity is account-scoped.** AppID/AppSecret env names, browser profile, local token cache, draft media IDs, and publication ledger keys are separated by account.
- **The scheduler is not the editorial agent.** A Windows Task Scheduler/Cron trigger can prepare the run, but Phase 3 must connect it to an installed Agent runtime to produce the final Chinese article and complete review steps.

## Local artifact layout

```text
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
  token-cache/<account>.json
  publication-ledger/<sha256>.json
  browser-profiles/<account>/
```

The data/ and work/ directories are gitignored. Never commit live credentials, access tokens, browser profiles, or private account content.
