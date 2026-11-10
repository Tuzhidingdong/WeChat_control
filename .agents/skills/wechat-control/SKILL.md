---
name: wechat-control
description: "Daily AI/science news discovery, source-backed Chinese article writing, WeChat formatting, multi-article draft creation, OpenCode Go dual-worker orchestration, and separately authorized publication or fan mass-send. Use when the user asks for AI/science technology news, WeChat Official Account articles, daily briefings, draft preparation, publication, or mass-send."
---

# WeChat_control — Multi-Account Daily Science Publishing & Automation

## Mission

Operate a source-first editorial, multi-article drafting, and publishing workflow for WeChat Official Accounts (e.g. 【成核生长】 `gh_6d97c5e2ef5b`, 【国科低碳视界】 `gh_735490c8b72d`). The system discovers scientific and technological literature/news, selects high-impact topics via a 4-dimensional micro-tagging UCB recommendation engine, drafts articles using free OpenCode Go dual-workers (`writer` + `reviewer`), renders mobile-optimized scientific cards (supporting clean math formulas $\Delta G^*$, $r^*$, $\Delta g_v$), injects 1 Header + 3 Sub multi-article drafts into the WeChat backend via headless Playwright, and enables scheduled daily 08:00 AM draft creation with one-click mobile publication.

This is not a content-spinning or full-article translation tool. Do not reproduce entire copyrighted news articles or papers. Extract and explain verifiable facts in original Chinese prose, preserve source attribution, and separate reporting from analysis.

---

## Multi-Account Architecture & Authentication

Accounts are registered in `config/accounts.json` with dedicated persistent browser profiles:
- **Profile 1**: `data/browser-profiles/research_subscription` (Token: `1040553549`, Account: 【成核生长】)
- **Profile 2**: `data/browser-profiles/guoke_lowcarbon` (Token: `1877498800`, Account: 【国科低碳视界】)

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
3. **Cover & Media Binding**: Automatically queries existing library media via `/cgi-bin/filepage?type=2` or uploads covers headless, binding `fileid{i}` and `cdn_url{i}` to each article slot without UI dialog interference.
4. **Draft Verification**: Reads the draft list, takes high-res screenshots of the generated 4-article card, and deletes any stale single-article test drafts.

---

## Scientific Formula & Mathematical Rendering Engine

WeChat ProseMirror strips `<script type="math/tex">` and does not support MathJax or MathML. The engine (`scripts/render_wechat.py`) translates LaTeX into native inline-block HTML formula cards:
- **Display Math (`$$...$$`)**: Converted into centered container cards with `border-left: 3px solid #0052d9`, background `#f9fbfd`, font-family `Cambria, "Times New Roman", serif`, and proper vertical fraction alignment.
- **Greek & Mathematical Symbols**: Automatically converts `\Delta`, `\pi`, `\gamma`, `\alpha`, `\beta`, `\sigma`, `\nabla`, `\int`, `\infty`, etc.
- **Superscripts & Subscripts**: Converted to `<sup>...</sup>` and `<sub>...</sub>` (e.g. `r^*` $\to$ `r<sup>*</sup>`, `\Delta G^*` $\to$ `ΔG<sup>*</sup>`, `\Delta g_v` $\to$ `Δg<sub>v</sub>`).
- **Inline Asterisk Protection**: Protects inline math (`$r^*$`) before Markdown regex runs, preventing WeChat or Markdown parsers from treating `*` as italics.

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

## OpenCode Go Free Dual-Worker Delegation Architecture

Implements the zero-token-waste pattern verified in `chem-literacy`:
- **Worker A (`writer`)**: Uses free models (`crouton-alpha-free` or `beam-free`) with role `writer`. Generates structured Chinese Markdown articles directly to disk (`data/daily_runs/<date>/slot{1..4}.md`).
- **Worker B (`reviewer`)**: Uses free models with role `reviewer` (explore mode, read-only). Performs rigorous grounding verification, checking chemical formulas, citation authenticity, policy quotes, and mobile readability, dropping `review_report.md` to disk.
- **File-Drop Pattern**: Heavy drafting outputs never pass through IDE supervisor context, slashing supervisor communication tax to near zero.

---

---

## Structured Literature Harvesting & Typesetting Engine (chem-literature Integration)

Follows the programmatic decomposition strategy proven in chem-literature:
1. **Scholarly Discovery & WebVPN Penetration (scripts/literature_harvester.py)**:
   - Discovers authentic 2024-2026 original research from top publishers (Nature, Science, Wiley, Elsevier, ACS) via OpenAlex / Crossref.
   - Bypasses subscription barriers using institutional WebVPN cookies (cookies/*.json) or direct headless CDP rendering.
2. **Programmatic Asset Decomposition**:
   - Dissects target paper into structured paper_bundle.json: Metadata, Abstract, Structured Sections, High-Res Figures, and Original Captions.
   - Eliminates LLM hallucination and guesswork by providing exact ground-truth figures and subpanel captions.
3. **Automated WeChat CDN Ingestion & Typesetting (scripts/literature_typesetter.py)**:
   - Automatically uploads local figures to the WeChat media library (/cgi-bin/filetransfer), securing permanent official https://mmbiz.qpic.cn/... URLs.
   - Translates and formats full-depth articles with embedded figures, Chinese translated subpanel captions, LaTeX formula cards, and clean human by-lines (Header strictly >= 1500 chars).
   - Ingests atomically into WeChat Draft Box without DOM flakiness.

---
## Daily Scheduled Execution & Safety Invariant

- **Script**: `scripts/run_daily_draft.bat` and `scripts/run_daily_draft.py`.
- **Windows Task Scheduler**: Registered via `scripts/register_windows_schedule.ps1` to execute daily at 08:00 AM.
- **Publish Safety Invariant**: Draft creation in WeChat backend is 100% automated. Actual publishing to public or mass-sending to followers remains strictly manual via the user's mobile WeChat Assistant app (一键在手机端点击群发/发布), preventing accidental or unauthorized live broadcasts.

---

## Git Synchronization

Repository: `https://github.com/Tuzhidingdong/WeChat_control.git`
Whenever scripts, models, configs, or skill documentation are updated, commit and push to Git.
