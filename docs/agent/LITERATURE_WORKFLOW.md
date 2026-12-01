# Paper-Focused Article Workflow

Use this guide only when the task is a Slot 1 paper deep-read or a user explicitly requests literature-level treatment.

## Evidence chain

1. Acquire the real publication PDF. Resolve the DOI or publisher source and verify the file begins with the PDF magic header %PDF-. An HTML login/error page is not a paper PDF.
2. Extract from the PDF, not screenshots or guessed figures. Use the current repository's PDF-native extraction path. The previous specification used PyMuPDF at 250 DPI, extracting all composite figures, page text and complete captions. Confirm the current extractor and its supported outputs before changing or invoking it.
3. Preserve traceability. Retain the source DOI/URL, PDF identity/hash, extraction outputs and the relationship between each figure and its original caption. Follow the actual run manifest/artifact schema; historical filenames such as full_text_extracted.md, full_paper_bundle.json and paper_bundle.json are not interchangeable contracts unless the current code confirms them.
4. Compose from the extracted source. Cover the paper's actual sections, methods, results, limitations and quantitative evidence. Preserve units, values, uncertainty and causal relationships. Do not invent an experiment, panel, mechanism or result.
5. Translate figure captions faithfully. Keep panel labels (a, b, c, …) aligned with the source. Do not add claims to a caption that are absent from the original.

## Article and figure requirements

- A paper deep-read is not a text-only summary. Include the source's relevant composite figures in the article; the established quality bar is at least two authentic body figures, normally four to five when the source provides suitable material.
- Every body figure must correspond to the actual paper and have its own accurate caption. Use the established caption form “图 X ｜ 标题”; keep the title distinct from detailed panel notes.
- Slot 1 remains subject to the 1,500 Chinese-character minimum in CONTENT_GOVERNANCE.md.
- Use a dedicated article cover. A paper figure or a body image must never be repurposed as the cover.
- Uploaded body figures must use the official WeChat CDN URL returned by the verified upload path. Never fabricate a CDN URL or reuse an unrelated historical media item.

## Copyright and fidelity

Faithful treatment means that claims, numbers, figure references and captions stay aligned with the paper. It does not authorize publishing a wholesale translation of a copyrighted paper. Write an original, attributed Chinese explanation and quote only within permitted limits.

## Historical implementation notes

Older Skill text referred to modules named literature_harvester.py, literature_pdf_extractor.py and literature_typesetter.py and to fixed extraction output names. Those names were not established as the current repository contract in this documentation change. Verify the actual root-level implementation before using or modifying them.
