# WeChat_control

An agent skill and deterministic toolkit for discovering global AI/science news, preparing original Chinese-language WeChat articles, and publishing to WeChat Official Accounts.

**Status:** Phase 1 foundation in progress. The current release prepares source-backed article workspaces and can create API drafts when account credentials and permissions are available. Browser automation is an optional, headless-first adapter; final publication and mass sending remain separate, strongly guarded operations.

## Growth objective\n\nThe WeChat channel is designed to bring qualified researchers and R&D decision-makers to [Aequo](https://www.aequoai.com/). Editorial selection prioritizes scientific agents, computational chemistry, multiscale simulation, scientific machine learning, research data workflows, literature synthesis, and industrial R&D. Generic AI trends are included only when they connect credibly to these audiences. See [EDITORIAL_GROWTH_STRATEGY.md](docs/EDITORIAL_GROWTH_STRATEGY.md).\n\n## Design principles

- **Qualified traffic over vanity reach:** score topics by Aequo relevance and target-audience fit; do not fill quotas with unrelated trending stories.\n- **Research before rewriting:** aggregate RSS/Atom/JSON Feed sources, preserve canonical URLs and publication dates, deduplicate, score, and prepare a source-backed editorial brief.
- **No wholesale republication:** translate and explain facts, not entire copyrighted news articles. Keep source attribution and distinguish reported facts from editorial analysis.
- **Draft is not publish:** draft creation, public publication, and fan mass-send are separate operations with different permissions and safety gates.
- **Per-account policy:** every account has a configured preferred mode (publish or mass_send), verified capabilities, and explicit automation permissions.
- **Headless first, headed only for human verification:** the isolated Playwright profile is tested headless first. On expired login or a verification wall, the run pauses and asks for a manual QR/2FA step in a headed session. It never bypasses verification.
- **Deterministic automation:** Python scripts handle fetching, deduplication, validation, rendering, API calls, and state. The Skill/agent handles editorial judgment and Chinese writing.
- **Auditable artifacts:** every run stores source records, selection rationale, article Markdown, rendered HTML, preflight results, and publication state.

## Quick start

1. Install Python 3.10+.
2. Copy the example configurations:

   ```powershell
   Copy-Item config/sources.example.json config/sources.json
   Copy-Item config/editorial.example.json config/editorial.json
   Copy-Item config/accounts.example.json config/accounts.json
   Copy-Item config/schedule.example.json config/schedule.json
   ```

3. Set the account-specific `app_id_env` and `app_secret_env` names in `config/accounts.json`, then set those environment variables. Never commit `accounts.json`, AppSecret, access tokens, or browser profile data.
4. Run a collection and selection dry run:

   ```powershell
   python scripts/run_daily.py --prepare-only
   ```

5. Open the generated `work/YYYY-MM-DD/` run directory. The agent should read `editorial_brief.md` and `sources.json`, write the article into `article.md`, then continue:

   ```powershell
   python scripts/render_wechat.py work/YYYY-MM-DD/article.md
   python scripts/preflight.py work/YYYY-MM-DD/article.html --metadata work/YYYY-MM-DD/metadata.json
   ```

6. Only after article and account configuration have been reviewed, create a draft:

   ```powershell
   python scripts/wechat_api.py doctor --account research_subscription
   python scripts/wechat_api.py draft --account research_subscription --article work/YYYY-MM-DD/article.html --metadata work/YYYY-MM-DD/metadata.json
   ```

The examples intentionally do not enable automatic publication or mass-send. Enable these capabilities only after verifying the actual account's permissions in the WeChat Official Account platform and explicitly reviewing `docs/WECHAT_OPERATIONS.md`.

## Core commands

- `collect_sources.py`: RSS / Atom / JSON Feed collection
- `deduplicate.py`: URL and normalized-title deduplication
- `rank_articles.py`: scoring and editorial brief
- `compose_article.py`: create an auditable article workspace
- `render_wechat.py`: Markdown to WeChat-safe inline-style HTML
- `preflight.py`: metadata, HTML, image and source checks
- `wechat_api.py`: doctor, draft, publish, mass-send and status
- `browser_control.py`: optional Playwright login/session diagnostics
- `run_daily.py`: preparation pipeline

## Account modes

`publish_mode` is selected per account and accepts `publish` or `mass_send`. It describes the intended final action; it does not grant permission. Effective permission is the intersection of actual platform permissions, account config allow flags, and explicit current-run approval. Scheduled mass-send also requires a separate `allow_scheduled_mass_send` setting, default false. In Phase 1, the CLI blocks every `--scheduled` submission even when an account flag is enabled; Phase 3 must add and verify a one-run approval artifact before unattended publication. No mode silently falls back to a different action.

## Browser mode

Install the optional dependency with `python -m pip install -e ".[browser]"` and run `python scripts/browser_control.py status --account <key>`. It launches a dedicated persistent profile headless first. When login or human verification is required, it closes the headless context and reopens the same isolated profile headed for manual takeover. Do not run two browser instances against one profile simultaneously.

## Tests

```powershell
python -m unittest discover -s tests -v
```

See [SKILL.md](SKILL.md), [docs/ROADMAP.md](docs/ROADMAP.md), [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), and [docs/WECHAT_OPERATIONS.md](docs/WECHAT_OPERATIONS.md).
