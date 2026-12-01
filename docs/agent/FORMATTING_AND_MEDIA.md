# Article Formatting and Media Rules

Use this guide for WeChat HTML, equations, scientific figures, covers and media-library assets.

## Formula rendering

- WeChat's editor may strip script-based MathJax/MathML content. Use the repository's current renderer and its supported HTML representation; do not inject scripts or assume MathJax runs in the editor.
- Display equations should render as visually separate, centered formula cards. Inline equations must remain inline and must be protected from Markdown emphasis parsing, especially asterisks in expressions such as r^*.
- Preserve mathematical meaning when converting LaTeX: left/right delimiters, text/operator macros, Greek letters and operators, superscripts/subscripts, and fractions.
- Fractions must remain visually separated (the prior renderer used inline-table markup to prevent numerator and denominator digits from collapsing). Never silently flatten a formula into ambiguous text.
- Treat the current scripts/render_wechat.py implementation and renderer tests as authoritative for the exact supported macros and HTML styles.

## Captions and Chinese typography

- Figure headings use “图 X ｜ 标题”, not a colon after the figure number.
- Keep the figure title visually distinct from the detailed caption/panel explanation. The title may be bold; panel details should use normal weight and remain readable.
- Keep colon punctuation attached to its inline label, for example “【核心发现】：” or “核心标题：”, so punctuation does not become an isolated line.
- Prefer Chinese-aware line breaking and justified body text where the renderer supports it. Do not bold an entire caption or paragraph by default.

## Image naming and cover isolation

Use context-bearing, non-generic filenames for uploaded assets:

- Paper body figure: paper_{account_key}_{doi_slug}_{date}_fig{idx}.png
- Header cover: cover_head_{account_key}_{doi_slug}_{date}.png (historical target: 900 × 383, approximately 2.35:1)
- Secondary cover: cover_sub_{account_key}_{pillar_id}_{date}.png (historical target: 500 × 500)

A paper_* or figure asset is body media, not a cover. Do not fall back to an arbitrary media-library item when a dedicated cover is missing. Each article slot must have an explicit, verified cover/media binding before draft ingestion; missing or ambiguous media must stop the operation.

## Standard article elements

- Use the established clean by-line format only with account-authorized names.
- The historical academic copyright notice was: “【版权声明】本文仅用于学术交流与科研传播，转载请注明出处，如有侵权，请联系后台删除。” Adapt it only when appropriate to the content and applicable rights.
