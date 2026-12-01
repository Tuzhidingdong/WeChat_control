# Editorial Content Governance

This guide applies to topic discovery and article composition for the two WeChat accounts.

## Source freshness and originality

- Begin each new article task with fresh source discovery from primary journals, official institutions, authoritative technology sources or current funding/policy notices.
- Historical local papers, previous drafts and generated copy may be consulted only as read-only comparison/deduplication evidence. Do not use them as the source for a new article or copy their paragraphs, conclusions or writing structure.
- Preserve canonical source URLs, publisher/authors, publication dates and retrieval context. Separate reported facts from analysis. Explain facts in original Chinese prose; do not wholesale reproduce or translate copyrighted papers, reports or news articles.
- Do not invent authors, affiliations, journals, DOIs, project details, GitHub repositories, measurements, product capabilities or citations.
- Do not disclose private account handles, local disk paths, credentials or internal operational details in published content.

## Deduplication policy

Before a draft is accepted, compare it with the persistent editorial history for the relevant account and the other account's same-day material:

1. A DOI or authoritative source URL already used as a primary source is a hard collision and must be excluded from reuse as a new primary topic.
2. Compare normalized core titles using character 2-gram Jaccard similarity. A score of 60% or higher is a duplicate/same-topic variant and must be rejected.
3. Compare normalized body text using 3-gram Jaccard similarity and SHA-256. A score of 40% or higher, or an identical body hash, is a duplicate/recycled article and must be rejected.
4. Historical material can be used to reject collisions, not to seed a new article.

The original workspace rules name data/editorial/history_ledger.json and older checker functions as examples. Locate the currently configured ledger and implementation before changing code; do not recreate a missing legacy path merely to match an old document.

## Two-account separation

- 国科低碳视界 and 成核生长 must retain distinct editorial domains and audience focus.
- For the same publishing day, all eight planned articles across both accounts must be editorially orthogonal. Do not reuse one paper/article across accounts by paraphrasing it or moving it to another slot.
- Keep account configuration, browser session, media and draft state isolated. Never infer an account from a stale local artifact.

## Draft package and quality baseline

- The established package baseline is one header article plus three secondary articles (four articles total).
- Header Slot 1: at least 1,500 Chinese characters.
- Secondary Slots 2–4: at least 1,000 Chinese characters each.
- Do not satisfy length by padding, repetition or unsupported claims. Use the relevant current pipeline's counting rule when validating.
- Headlines should identify the real team/result and the core finding without exaggeration. Academic, project and file metadata must be real and source-backed.
- By-lines must use names supplied or authorized for the account. Do not invent a real person's identity or attach fake roles/nicknames.

## Implementation caution

These are editorial requirements, not a claim that a particular historical script currently enforces them. When implementing or debugging a gate, first locate the current root-level entrypoint, ledger, validator and tests. Preserve an existing verified implementation rather than adding a parallel checker.
