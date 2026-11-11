---
name: wechat-control
description: "Daily AI/science news discovery, source-backed Chinese article writing, WeChat formatting, multi-article draft creation, OpenCode Go dual-worker orchestration, and separately authorized publication or fan mass-send. Use when the user asks for AI/science technology news, WeChat Official Account articles, daily briefings, draft preparation, publication, or mass-send."
---

# WeChat_control — Multi-Account Daily Science Publishing & Automation

## Mission

Operate a source-first editorial, multi-article drafting, and publishing workflow for WeChat Official Accounts (e.g. 【成核生长】 `gh_6d97c5e2ef5b`, 【国科低碳视界】 `gh_735490c8b72d`). The system discovers scientific and technological literature/news, selects high-impact topics via a 4-dimensional micro-tagging UCB recommendation engine, drafts articles using free OpenCode Go dual-workers (`writer` + `reviewer`), renders mobile-optimized scientific cards (supporting clean math formulas $\Delta G^*$, $r^*$, $\Delta g_v$, and robust vertical table fractions), injects 1 Header + 3 Sub multi-article drafts into the WeChat backend via headless Playwright, and enables scheduled daily 01:00 AM draft creation with one-click mobile publication.

This is not a content-spinning or full-article translation tool. Do not reproduce entire copyrighted news articles or papers. Extract and explain verifiable facts in original Chinese prose, preserve source attribution, and separate reporting from analysis.

---

## Multi-Account Architecture & Authentication

Accounts are registered in `config/accounts.json` with dedicated persistent browser profiles:
- **Profile 1**: `data/browser-profiles/research_subscription` (Account: 【成核生长】)
- **Profile 2**: `data/browser-profiles/guoke_lowcarbon` (Account: 【国科低碳视界】)

Never store or document a WeChat `token` query parameter. Runtime tokens are read from the authenticated local browser session only and must not be copied into configuration, logs, or Git history.

### Headless Persistence & Remote QR Scan Protocol
1. **Headless-First Session Check**: Launches Edge in headless mode with persistent context (`msedge`, `channel='msedge'`). If the token is valid, it navigates directly to draft management without prompting.
2. **Offscreen QR Image Crop**: When the session expires or a new account logs in, the script extracts the login QR code (`#login_container img` or `#js_login_qrcode img`) from the DOM, crops it to an artifact image (`wechat_login_qrcode.png`), and alerts the user to scan via their mobile WeChat app.
3. **Session Cookie Preservation**: Once scanned, authentication cookies and local storage are permanently stored in `data/browser-profiles/<account_key>`, surviving process restarts for weeks.

---

## 1 Header + 3 Sub Multi-Article Creation Protocol

WeChat allows bundling up to 8 articles per publish action. To maximize readership sampling and traffic feedback:
- **Bundle Structure**: Exactly **1 Header Article (头条)** + **3 Secondary Articles (次条)** = 4 articles total.
- **Header Slot (Slot 1)**: Focuses on deep academic research, foundational literature, or breakthrough discoveries with mathematical/computational modeling.
- **Secondary Slots (Slots 2-4)**: Focus on global technology news, national funding & policy guidelines, and GitHub open-source scientific tools.

### Word Count Invariants (严格字数红线)
To guarantee publication-grade depth and avoid shallow content:
- **Header Article (主篇 Slot 1)**: Strictly **>= 1500 Chinese characters** (深度学术综述、前沿文献精读、全景机制解析).
- **Secondary Articles (次篇 Slots 2-4)**: Strictly **>= 1000 Chinese characters each** (前沿全球要闻、国自然/重点专项深度申报指南、高星开源科研工具实操教程).
- **Automated Gate**: Both OpenCode Worker prompts and the daily automation pipeline (`scripts/run_daily_draft.py`) enforce this rule via `count_chinese_chars()`. If any article falls short, it must be expanded prior to backend ingestion.

### High-Impact Headline & Attribution Standards (国内高传播力标题与真实著录规范)
1. **Scholar & Journal Headline Syntax**:
   - Primary format: `[知名学者/权威团队] 等人 [顶刊名称/重大成果]：[核心发现与机理]` (e.g. `清华大学张强团队最新 Nature Energy：揭示全固态锂电池界面非经典演化动力学`).
   - Strongly resonates with domestic researcher circles and significantly elevates Click-Through Rate (CTR).
2. **Authentic Academic Citations (文献/项目真实著录)**:
   - Articles must feature clean metadata blocks (`文献信息：`, `项目信息：`, `文件信息：`) citing real authors (e.g. 马骏，张强 等), real journals, authentic DOIs (e.g. `10.1038/...`), and official GitHub repositories.
   - **Zero Prompt Tips**: Exclude all artificial "微信不支持外链" or "长按复制" notes.
   - **Strict Zero Disclosure**: NEVER disclose or mention private personal handles (e.g. user GitHub account) or local disk directory paths.
3. **Clean Human By-lines (自然学术落款署名)**:
   - Use clean, realistic 2-3 character human names without artificial nicknames or parenthetical roleplay decorators:
     `撰文：林晨    审核：张斌    编辑：沈青`
   - Rendered in a clean, subtle centered footer box.

### Solidified Native Session Ingestion Protocol (`scripts/multi_draft_builder.py`)
DOM clicking on `#js_add_appmsg` is brittle due to modal cropping dialog footers intercepting mouse clicks and dynamic `js_readonly` timing locks. The solidified pipeline uses direct in-page session injection:
1. **Atomic Ingestion**: Once the Playwright session navigates to WeChat Home/Draft Box, it executes an in-page `window.fetch('/cgi-bin/operate_appmsg?t=ajax-response&sub=create&type=77&token=' + token, ...)` with full multipart form data.
2. **Zero DOM Flakiness**: All 4 articles (1 Header + 3 Sub) are committed simultaneously in ~200ms with `ret: '0'`.
3. **In-Place Draft Update (`sub=update`)**: When updating or fixing existing drafts, supports `update_appmsgid` parameter with `sub=update` and `isnew=0` to hot-update drafts directly in WeChat draft box without spawning duplicate draft cards. `scripts/dedup_checker.py` provides `ignore_appmsgid` parameter to prevent false-positive self-collision against history ledger.
4. **Cover & Media Binding**: Automatically queries existing library media via `/cgi-bin/filepage?type=2` or uploads covers headless, binding `fileid{i}` and `cdn_url{i}` to each article slot without UI dialog interference.
5. **Draft Verification**: Reads the draft list, takes high-res screenshots of the generated 4-article card, and deletes any stale single-article test drafts.

---


## Account-Specific Article Collections & Official Account Card Footer

The two configured Official Accounts have independent album collections. Their public URLs are stored in `config/collections.json`; never share links between accounts:
- `research_subscription` = 【成核生长】;
- `guoke_lowcarbon` = 【国科低碳视界】.

### Required article metadata
Before rendering, `metadata.json` must contain:
- `account_key`: exactly `research_subscription` or `guoke_lowcarbon`;
- `pillar_id`: one of `scientific_agents`, `computational_chemistry`, `multiscale_simulation`, `scientific_ml`, `research_data`, `literature_manuscript`, or `industrial_rd`.

The renderer reads this metadata automatically and appends the matching account-specific public album link. It then appends the native Official Account card captured for that same account. Do not hard-code album URLs in article prose or select a collection using topic text alone; the structured `pillar_id` and target account are authoritative. Missing or cross-account mappings are errors.


### Daily writer collection classification
The daily writer must add exactly one hidden comment to every generated article:

    <!-- COLLECTION_PILLAR_ID: scientific_agents -->

Use one of the seven valid IDs listed above. The marker is consumed by scripts/run_daily_draft.py and removed before rendering; it must not appear to readers. Legacy topic-taxonomy IDs are not collection IDs and must not be copied into this field. If a slot's final topic does not match the plan, classify the actual finished article.

### One-time native profile-card capture
Each account has a dedicated local persistent browser profile and a test-draft `appmsgid` recorded in `config/collections.json`. The test drafts are read-only sources; extraction never clicks Save, Publish, or Mass-send.

1. Run the command once for each account:

       python scripts/browser_control.py extract-profile-card --account guoke_lowcarbon
       python scripts/browser_control.py extract-profile-card --account research_subscription

2. If the command reports `selectors_required`, use the returned visible editor candidates to set `selectors.account_name` and `selectors.profile_card_body` (or `selectors.body`) in the local, gitignored `config/browser.json`. The account selector must match the configured `display_name` in `config/accounts.json`; the profile-card body selector must identify the editable body of the specified test draft, not the surrounding editor shell. If the editor is iframe-based, stop; do not guess a selector or bypass the frame restriction.
3. Rerun the extraction command. It opens the configured test draft through the already authenticated local session, reads its HTML, extracts exactly one `.mp_profile_iframe_wrp` component, and saves it under `data/profile-cards/`. The session token is used transiently in memory and is never saved or printed.
4. Repeat for the other account. Each account must have its own native card template.

### Render and preflight

The article renderer automatically reads `work/<run-id>/metadata.json`:

       python scripts/render_wechat.py work/<run-id>/article.md
       python scripts/preflight.py work/<run-id>/article.html --metadata work/<run-id>/metadata.json --account <account-key>

Preflight requires the correct account's album URL and exactly one native profile-card wrapper. Both the API draft route and browser draft route run this gate; a missing or mismatched footer blocks draft creation. The album URL in an article is only a reader navigation link; it does not itself add the article to the album. Album membership must be assigned using the Official Account album controls and verified separately.

`config/collections.json` contains public links and account/draft identifiers only. Native card HTML, browser profiles, and capture manifests remain under the gitignored `data/` directory. Never commit test-draft HTML, cookies, AppIDs, AppSecrets, access tokens, or tokenized editor URLs.

---

## Scientific Formula & Mathematical Rendering Engine

WeChat article HTML cannot rely on MathJax, KaTeX runtime scripts, or MathML. The renderer therefore converts a practical scientific-LaTeX subset into inline-styled HTML that survives draft ingestion:

- **Supported delimiters**: inline $...$ and \(...\); display $$...$$ and \[...\]. An equation-only line that accidentally omits delimiters (for example, γ* = \frac{Eslab - N · Ebulk}{2A}) is also recovered automatically.
- **Brace-aware recursive parsing**: nested \frac, \dfrac, \tfrac, and \sqrt are parsed recursively. Subscripts and superscripts accept both braced and single-character arguments. Greek letters, common operators, relation symbols, spacing commands, and common text/font wrappers are supported.
- **Safe fallback for unknown macros**: unsupported commands are preserved as readable literal text; they are never silently deleted. Do not invent a visual rendering for an unknown command.
- **Intrinsic-width fractions**: fractions use inline-block <span> elements, not HTML tables. The numerator receives a bottom border whose width follows the numerator's content; no width:100% is applied to the fraction bar. Numerator and denominator remain vertically aligned within the surrounding text.
- **Responsive display equations**: display formulas use a centered, width-constrained container. Long expressions may wrap within the available content width instead of forcing the article body wider than the mobile viewport.
- **Markdown protection**: formula HTML is generated before Markdown emphasis conversion and restored afterward, so a star in γ*, r^*, or similar notation is not interpreted as Markdown italics.
- **Preflight gate**: scripts/preflight.py reports an error if common raw LaTeX commands remain visible in the rendered article, preventing obviously unrendered \frac / \sqrt sequences from entering a draft.

For reliable authoring, the writer should still prefer $...$ for inline equations and $$...$$ for standalone display equations. Bare-equation recovery is a safety net, not a substitute for correctly delimited mathematical source. Verify complex equations in an actual WeChat preview because the editor may normalize inline styles differently from a desktop browser.

---

## Four-Dimensional Micro-Tagging & UCB Traffic Optimization

Configured in `config/topics_taxonomy.json` across 6 core pillars (GitHub tools, Literature, Global news, Policy, Sci-Tech gossip, Industrial applications):
- **Dimension 1 (Domain)**: E.g., `SolidState_Battery`, `Green_Hydrogen`, `DFT_Simulation`, `Biocat_CO2`.
- **Dimension 2 (Angle)**: `Breakthrough_Claim`, `Mechanism_Demystified`, `Debunking_Pitfalls`, `Funding_Guide`.
- **Dimension 3 (Headline Syntax)**: `Colon_DualPhrase`, `HowTo_Actionable`, `Question_Provocative`, `Number_Listicle`.
- **Dimension 4 (Sentiment Archetype)**: `Objective_Pragmatic`, `Urgent_Warning`, `Inspiring_Visionary`, `Provocative_Critique`.

### UCB (Upper Confidence Bound) Rotator (`scripts/topic_rotator.py`)
Computes composite score for every topic candidate:
$$\text{Score} = \text{MeanReward} + c \sqrt{\frac{\ln(N + 1)}{n + 1}} + \text{DomainWeight} + \text{AngleWeight}$$
- Balances high-performing historical topics (Exploitation) with under-explored niches (Exploration).
- Reads post-publish reader data via `scripts/analytics_collector.py` (read count, completion rate, share rate) to continuously optimize headline syntax and topic angles.

---

## OpenCode Go Free Multi-Model Delegation Architecture (0-Token Cost Pipeline)

Implements the zero-token-cost pattern verified across our production workflows:
- **0-Token Local Computing**:
  - **UCB Topic Selection**: Pure Python matrix & exploration math (`scripts/topic_rotator.py`), **0 Token**;
  - **Traffic & Feedback Analysis**: Pure local API / JSON statistics ingestion (`scripts/analytics_collector.py`), **0 Token**;
  - **PDF Native Deconstruction**: PyMuPDF vector/drawing bounding box inference & 250 DPI rendering, **0 Token**;
  - **WeChat Academic Typesetting Engine**: LaTeX formula card synthesis, Chinese typography & inline colon absorption (`scripts/render_wechat.py`), **0 Token**.
- **Worker A (`writer`)**: Uses 100% free models (`crouton-alpha-free`, `beam-free`, `longcat-free`, `iceman-free` with automatic 4-stage cascade fallback) with role `writer`. Generates structured Chinese Markdown articles directly to disk (`data/daily_runs/<date>/slot{1..4}.md`).
- **Worker B (`reviewer` - Safety & Grounding Audit Gate 终审安全门禁)**:
  - Uses free models (`crouton-alpha-free` / `beam-free`, read-only explore mode);
  - Mandatory 4-dimension audit before draft ingestion:
    1. **微信内容安全与违禁词审查**：排查广告法绝对化用词（“最顶级”、“绝对首创”等）及政策敏感过度解读；
    2. **事实忠实度与严防虚构编造**：跨越核验子图标识、实验量化数据（电导率、阻抗斜率等），严禁无中生有；
    3. **字数红线审查**：主篇 $\ge 1500$ 字，次篇 $\ge 1000$ 字；
    4. **格式完整性审查**：排查未闭合占位符、破损代码块与孤立段首标点。
  - Output machine-parseable verdict: `AUDIT_STATUS: PASS | FAIL` into `review_report.md`.
- **File-Drop Pattern**: Heavy drafting outputs never pass through IDE supervisor context, slashing supervisor communication tax to zero ($0.00 bill).

---

## Anti-Stale & Anti-Duplicate Content Protocol (防旧料复用与去重防重发硬性规范)

### 🚨 核心原则：零历史数据复用、零同质化变体、全源头实时发现
凡是为任何公众号生成日常草稿或正式推送内容时，**绝对禁止直接调取、复用本地历史缓存数据，严禁产生相同内容的重复推送或换皮/洗稿式变体！**

### 1. 绝对禁止使用历史缓存旧料
- **源头全新获取**：每次生成必须从最新学术期刊端点、权威科技新闻源或最新基金申报指南重新开始选题检索；
- **历史数据封存**：本地 `data/literature_cache/` 中过往研究所下载的旧论文（如 Huo et al. 硅负极论文 `10.1038/s41563-023-01792-x` 等已使用素材），除作为只读比对靶标外，严禁作为新任务的生成源；
- **禁止模板化套话复用**：严禁复制历史生成草稿的段落、分析观点或行文框架来拼凑新文章。

### 2. 三层物理去重与防碰撞过滤体系 (Triple Deduplication Barrier)
所有待提交生成的文章，必须通过 `scripts/dedup_checker.py` 进行前置核验，比对持久化发文历史底账（`data/editorial/history_ledger.json`）：
1. **文献 DOI / 来源 URL 100% 硬碰撞拦截**：
   - 凡 DOI 或权威原始链接在历史底账中已登记过的，0 容忍度永久排除，严禁二次作为主篇或核心素材推送；
2. **标题多阶相似度熔断（相似度阈值 ≥ 60%）**：
   - 剥离栏目前缀后，对核心题名执行 2-gram Jaccard 相似度与重合度分析；
   - 相似度 ≥ 60% 的标题判定为同质化变体，直接触发熔断；
3. **正文 3-gram 指纹与哈希去重熔断（重合度阈值 ≥ 40%）**：
   - 基于纯文本去标点/HTML 标签后的 3-gram 滑动窗口特征集合计算 Jaccard 相似度；
   - 重合度 ≥ 40% 或正文 SHA-256 哈希完全一致者，判定为洗稿/段落拼接，直接拦截。

### 3. 双公众号跨账号正交独立铁律
- **选题绝对独立**：【国科低碳视界】与【成核生长】必须保持各自领域专注度；
- **同日互斥与严禁串号**：同一天内两个账号的全部 8 篇文章必须 100% 正交独立，严禁将同一篇文献略作修改分别提交给两个账号，严禁互换 Slot 伪装差异化。

### 4. 代码级运行时断言拦截
- 在 `scripts/multi_draft_builder.py` 提交草稿箱前的循环遍历中，强制执行：
  ```python
  is_dup, dup_reason = check_duplicate(art, account_name)
  if is_dup:
      raise AssertionError(f"[DUPLICATE / HISTORICAL DATA REUSE VIOLATION] Slot {idx+1} rejected:\n{dup_reason}")
  ```
- 违者在代码执行层面直接阻断并抛错，绝不允许绕过校验向微信后台推送草稿。

---

## Mandatory 3-Stage Pipeline for Literature Articles (论文精读全流程硬性门禁)

### 🚨 绝不妥协的铁律（Non-Negotiable Hard Invariant）
凡是在任何公众号作为头条主篇（Slot 1）发布的“论文精读”类文章，**绝对禁止使用任何无图纯文本、静态套话或偷工减料的伪精读！**
**每一篇论文精读文章，必须且只能 100% 严格执行以下确立的三个 Stage，缺一不可：**

1. **Stage 1: 物理 PDF 真实获取与 `%PDF-` 标头校验**（`scripts/literature_harvester.py`）；
2. **Stage 2: PyMuPDF 250 DPI 原生图文解构**（`scripts/literature_pdf_extractor.py`），提取全部无损正文图表（`fig_{1..n}.png`）与双栏拼接完整图注；
3. **Stage 3: 1:1 学术直译、微信素材库 CDN 上传与图文并茂装配**（`scripts/literature_typesetter.py`），将所有原生大图嵌入正文并匹配独立图注卡片。

### 🛡️ 代码级运行时硬门禁拦截（Runtime Code-Level Enforcement）
在 `scripts/multi_draft_builder.py` 提交草稿箱前，系统强制执行物理断言：
- 任何命中“论文精读”或“顶刊直译”标签的文章，必须在正文中包含 $\ge 2$ 张（标准 4~5 张）来自 `mmbiz.qpic.cn` 的正文插图；
- 违者直接抛出 `AssertionError` 阻断执行并报警，在代码编译/运行层面彻底杜绝任何人工或程序上的偷懒与侥幸心理！

## PDF-Native Scientific Literature Decomposition & Typesetting Engine (chem-literature Integration)

Strictly adheres to the deterministic, zero-token-waste PDF deconstruction architecture proven in `chem-literature`:

```mermaid
flowchart TD
    A["DOI / 学术论文检索"] --> B["Stage 1: 物理 PDF 下载<br/>(WebVPN / 出版商端点，%PDF- 校验)"]
    B --> C["Stage 2: PyMuPDF 原生解构器<br/>(literature_pdf_extractor.py)"]
    C --> D["_infer_figure_bbox 几何图层联合分析<br/>250 DPI 高保真复合图表提取"]
    C --> E["CAPTION_RE 正则与文本块解析<br/>全量摘要与段落提取"]
    D & E --> F["标准化 paper_bundle.json"]
    F --> G["Stage 3: 微信图文排版装配<br/>(literature_typesetter.py)"]
    G --> H["微信素材库 CDN 上传 (mmbiz.qpic.cn)"]
    H --> I["学术精读正文装配 (居中图+图注卡片+公式卡+免责声明)"]
    I --> J["原子化草稿箱写入 (Slot 1 头条, >=1500字)"]
```

### 1. Stage 1: Ultra-Recent Flagship Literature Discovery & 3-Tier Cascade PDF Harvester (`scripts/literature_harvester.py`)
- **64 Domain-Orthogonal English Search Queries**:
  - 32 specialized queries for `guoke_lowcarbon` (PEMWE/AEMWE, seawater electrolysis, $\text{CO}_2\text{RR}$ MEA, single/dual-atom catalysis, green ammonia, biomass electro-reforming, *operando* XAFS/Raman/FTIR) and 32 for `research_subscription` (classical/non-classical nucleation, *in situ* liquid-cell/cryo-TEM, 4D-STEM/iDPC, all-solid-state battery interfaces, high-entropy alloys, phase-field/CALPHAD, MLIPs).
- **Newest-First + Tier-1 Flagship Journal Priority**:
  - Queries OpenAlex with `sort="publication_date:desc"` across tiered recency windows (`last 120 days` -> `2024-01-01`).
  - Partitions results to prioritize **Tier-1 Flagship Journals** (*Nature / Science* family, *JACS, Angew. Chem., Adv. Mater., Joule, Chem, Matter, ACS Catal., Energy Environ. Sci., Acta Mater., PRL*) while strictly excluding low-tier/mega-journals and preprints (`EXCLUDED_LOW_TIER_VENUES` / `EXCLUDED_DOI_PREFIXES`: *Scientific Reports, SSRN, arXiv, ChemRxiv, MDPI*, etc.).
- **3-Tier Cascade PDF Download with WebVPN & Circuit-Breaker Fallback**:
  - **Tier 1 (Direct OA / Open Stream)**: Tries publisher direct OA PDF streams (`oa_url`, Nature/Science/ACS/RSC/Wiley endpoints).
  - **Tier 2 (UCAS Institutional WebVPN Proxy)**: Connects via `libywn.ucas.ac.cn` across 7 major publishers (`nature, science, wiley, springer, acs, rsc, elsevier`), automatically refreshing live Edge session cookies via `_harvest_live_edge_token()` if cached cookies expire.
  - **Tier 3 (Guaranteed OA Fallback)**: If WebVPN is unreachable or trips the 4-failure circuit breaker, automatically switches to `is_oa:true` so daily automation never halts.
  - Enforces `%PDF-` magic byte check (`> 220 KB`) and PyMuPDF preflight figure verification (`_preflight_verify_figures(min_figures=3)`).

### 2. Stage 2: Deterministic PDF-Native Deconstruction (`scripts/literature_pdf_extractor.py`)
- **Zero Browser & Zero LLM Token Waste**: Operates entirely in pure Python via `pymupdf` at 250 DPI.
- **Prose-Masking & Zero-Clip Figure Geometry (`_infer_figure_bbox` & `_render_clean_figure`)**:
  - Identifies body prose paragraphs via `_is_body_prose_block` and masks any intersecting prose blocks with pure white (`(255, 255, 255)`) prior to `_tight_crop_pil(pad=12)`, guaranteeing **zero body-text bleed** and **zero axis-label clipping** (including 0-thickness vector plot axes).
- **Case-Insensitive Bold-Span & Caption Subpanel Parser (`_extract_bold_span_subpanels` & `_parse_subpanels_from_caption`)**:
  - Inspects PDF font flags/names inside caption bounding boxes and parses both lowercase `(a), (b), a–c` (*Nature* style) and uppercase `(A), (B), (A to C)` (*Science / Science Advances / JACS / PNAS* style), normalizing to contiguous lowercase subpanel lists `['a', 'b', 'c', ...]` and per-subpanel English clauses (`subpanel_clauses`).
- **Output Artifact**: Serializes into `data/literature_cache/<doi_slug>/pdf_extracted/full_paper_bundle.json` and `full_text_extracted.md`.

### 3. Stage 3: Self-Healing 3-Gate Grounding, Immutable Asset Naming & Dynamic UCB Secondary Synthesis (`scripts/literature_typesetter.py` & `scripts/prepare_full_articles.py`)
- **Strict Immutable Asset Naming & Zero-Fallback Cover Protocol**:
  - Paper figures: `paper_{acc}_{doi_slug}_{date}_fig{idx}.png` (permanently blocked from cover usage).
  - Header cover (900×383): `cover_head_{acc}_{doi_slug}_{date}_v2.png`.
  - Secondary covers (500×500, per-slot unique): `cover_sub_{acc}_s{slot}_{pillar_id}_{doi_slug}_{date}.png`.
- **Self-Healing 3-Gate Grounding Assertions (`auto_repair_and_verify_grounding`)**:
  - **Gate 1**: Verifies 100% of extracted figures (`1..N`) are embedded in strict ascending order.
  - **Gate 2**: Verifies Chinese figure caption subpanels (`_extract_caption_subpanels`) match `subpanels_detected` 1:1 with zero fabricated or truncated tail subpanels.
  - **Gate 3**: Verifies key spectroscopy/microscopy tokens (`XRD, XPS, XANES, EXAFS, Raman, FTIR, SEM, TEM, HAADF, EDS, LSV, EIS, DFT, AIMD`).
- **Pure Chinese Headline Synthesis & WeChat 64-Char Protection**:
  - `synthesize_pure_zh_headline` + `truncate_wechat_title(max_len=58)` ensure fluent Chinese titles that never exceed WeChat's 64-character backend limit (`ret=64702`).
- **Dynamic UCB1 Secondary Slot Synthesizer (`build_ucb_secondary_slots` & `_synthesize_fresh_ucb_secondary_slot`)**:
  - Slot 1 is locked to `literature_translation` (Header Literature Review $\ge 1500$ Chinese chars).
  - Secondary Slots 2–4 ($\ge 1000$ Chinese chars each) are steered by the account-specific UCB1 Bandit (`scripts/topic_rotator.py`). Whenever static secondary templates have already been recorded in `data/editorial/history_ledger.json`, the pipeline dynamically queries OpenAlex for fresh, unused 2025–2026 domain papers and pairs them with orthogonal technical deep-dive + SOP modules, pre-verifying `check_duplicate` (`0%` collision) before Step 5.

---
## Dual Scheduled Tasks (Daily Draft Generation + Weekly Analytics ML Loop)

Registered in Windows Task Scheduler via `scripts/register_windows_schedule.ps1`:
1. **`\WeChat_Daily_Draft_Automation` (Daily at 01:00 AM)**:
   - Executes `scripts/run_daily_draft.bat` -> `scripts/run_daily_draft.py` for both `guoke_lowcarbon` and `research_subscription`, logging to `data/logs/scheduler.log` and propagating non-zero exit codes (`exit /b %FINAL_RC%`).
2. **`\WeChat_Weekly_Analytics_Sync` (Every Sunday at 23:30 PM)**:
   - Executes `scripts/run_weekly_analytics.bat` -> `scripts/analytics_collector.py --account all --days 14`, logging to `data/logs/analytics_scheduler.log`.
   - Connects to WeChat backend `/cgi-bin/appmsgpublish` via headless Playwright, scrapes real read/share/like metrics of published articles, matches titles against `history_ledger.json` (`fuzzy >= 0.55` + domain keyword inference fallback), and updates account-specific UCB1 weights (`account_tag_weights`) in `config/topics_taxonomy.json` to steer next week's Secondary Slots 2–4.
3. **Publish Safety Invariant**: Draft creation in WeChat backend is 100% automated. Actual publishing or mass-sending to followers remains strictly manual via the administrator's mobile WeChat Assistant app.

---

## Git Synchronization

Repository: `https://github.com/Tuzhidingdong/WeChat_control.git`
Whenever scripts, models, configs, or skill documentation are updated, commit and push to Git.
