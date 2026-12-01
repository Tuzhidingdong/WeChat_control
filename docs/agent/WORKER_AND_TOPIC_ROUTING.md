# Topic Selection and Worker Responsibilities

Read this guide for editorial topic scoring, delegation and model routing.

## Topic classification and feedback

The earlier editorial scheme used four topic dimensions:

1. Domain — the scientific/technology field (for example, solid-state batteries, green hydrogen, computational chemistry or biocatalysis).
2. Angle — the explanatory angle (breakthrough claim, mechanism, pitfalls/debunking or funding guide).
3. Headline form — dual phrase, actionable how-to, question or numbered list.
4. Tone archetype — objective/pragmatic, warning, visionary or critical.

The earlier taxonomy grouped candidates into literature, global news, policy, open-source tools, industrial applications and science/technology developments. Use the current taxonomy/configuration as the source of truth rather than hard-coding those examples.

Where a UCB-style ranker is active, balance observed reward with exploration of under-sampled topics. The former score was:

score = mean_reward + c * sqrt(ln(N + 1) / (n + 1)) + domain_weight + angle_weight

Use available post-publication signals (such as reads, completion, shares, relevant website visits and qualified inquiries) only when they are actually available. Do not invent feedback values or optimize for vanity impressions alone.

## Worker separation

- Writer: drafts source-grounded Chinese article files and records the source/evidence used.
- Reviewer: independently checks source fidelity, factual claims, policy/content safety, length, formatting and completeness. It should not silently rewrite the work it is asked to audit.
- Keep large generated article bodies and reviewer reports in the run's artifact directory. Pass compact status, paths and hashes through the coordinating agent instead of copying entire articles into supervisor context.
- A reviewer pass must be explicit and machine-readable where the current runner expects it. A missing, ambiguous or failed verdict is not a pass.

## Dynamic model routing

- Resolve currently available models/providers at runtime and route by role/capability. Do not pin the historical model IDs listed in older Skill text; free-model availability and names can change.
- Keep the selected model, role, input signature and output evidence in the run record when the current orchestration supports it.
- Local deterministic work (hashing, file validation, ranking math, extraction and rendering) should remain in code where implemented; do not spend model context reproducing deterministic computation.
- Historical references to a specific OpenCode Go free-model cascade are descriptive, not a guarantee that those models remain available or that the current runner uses the same orchestration.
