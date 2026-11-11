# WeChat Agent Workspace Rules (项目工作区智能体规则)

This document defines the binding engineering rules, content standards, and security invariants for the WeChat Official Accounts Publishing & Automation system (covering 【国科低碳视界】 and 【成核生长】).
These rules stack cumulatively with the Antigravity Global Agent Rules.

---

## 1. Anti-Stale & Anti-Duplicate Content Protocol (防旧料复用与去重防重发硬性规范)

### 🚨 核心原则：零历史数据复用、零同质化变体、全源头实时发现
凡是为任何公众号生成日常草稿或正式推送内容时，**绝对禁止直接调取、复用本地历史缓存数据，严禁产生相同内容的重复推送或换皮/洗稿式变体！**

### 1.1 绝对禁止使用历史缓存旧料
- **源头全新获取**：每次生成必须从最新学术期刊端点、权威科技新闻源或最新基金申报指南重新开始选题检索；
- **历史数据封存**：本地 `data/literature_cache/` 中过往研究所下载的旧论文（如 Huo et al. 硅负极论文 `10.1038/s41563-023-01792-x` 等已使用素材），除作为只读比对靶标外，严禁作为新任务的生成源；
- **禁止模板化套话复用**：严禁复制历史生成草稿的段落、分析观点或行文框架来拼凑新文章。

### 1.2 三层物理去重与防碰撞过滤体系 (Triple Deduplication Barrier)
所有待提交生成的文章，必须通过 `scripts/dedup_checker.py` 进行前置核验，比对持久化发文历史底账（`data/editorial/history_ledger.json`）：
1. **文献 DOI / 来源 URL 100% 硬碰撞拦截**：
   - 凡 DOI 或权威原始链接在历史底账中已登记过的，0 容忍度永久排除，严禁二次作为主篇或核心素材推送；
2. **标题多阶相似度熔断（相似度阈值 $\ge 60\%$）**：
   - 剥离栏目前缀后，对核心题名执行 2-gram Jaccard 相似度与重合度分析；
   - 相似度 $\ge 60\%$ 的标题判定为同质化变体，直接触发熔断；
3. **正文 3-gram 指纹与哈希去重熔断（重合度阈值 $\ge 40\%$）**：
   - 基于纯文本去标点/HTML 标签后的 3-gram 滑动窗口特征集合计算 Jaccard 相似度；
   - 重合度 $\ge 40\%$ 或正文 SHA-256 哈希完全一致者，判定为洗稿/段落拼接，直接拦截。

### 1.3 双公众号跨账号正交独立铁律
- **选题绝对独立**：【国科低碳视界】（聚焦低碳化工、单原子催化、绿色氢能、电催化等）与【成核生长】（聚焦相变晶体生长、固态电解质、界面动力学、透射电镜等）必须保持各自领域专注度；
- **同日互斥与严禁串号**：同一天内两个账号的全部 8 篇文章必须 100% 正交独立，严禁将同一篇文献略作修改分别提交给两个账号，严禁互换 Slot 伪装差异化。

### 1.4 代码级运行时断言拦截
- 在 `scripts/multi_draft_builder.py` 提交草稿箱前的循环遍历中，强制执行：
  ```python
  is_dup, dup_reason = check_duplicate(art, account_name)
  if is_dup:
      raise AssertionError(f"[DUPLICATE / HISTORICAL DATA REUSE VIOLATION] Slot {idx+1} rejected:\n{dup_reason}")
  ```
- 违者在代码执行层面直接阻断并抛错，绝不允许绕过校验向微信后台推送草稿。

---

## 2. Mandatory 3-Stage Pipeline for Literature Articles (论文精读三阶段全图硬性要求)

凡作为头条主篇（Slot 1）发布的“论文精读”类文章，必须且只能 100% 严格执行三大 Stage：
1. **Stage 1 (物理 PDF 获取)**：基于 DOI 解析下载真实出版物 PDF，强制校验 `%PDF-` 标头；
2. **Stage 2 (PyMuPDF 原生图文解构)**：利用 `pymupdf` 在 250 DPI 分辨率下提取全部复合图表（`fig_{1..n}.png`）及完整双栏拼接图注，零截断导出 `full_text_extracted.md` 与 `full_paper_bundle.json`；
3. **Stage 3 (直译排版与微信装配)**：
   - 原文逐节精准学术直译，严禁 LLM 自由发挥与虚构子图；
   - 所有原生复合大图全量上传微信 CDN 并嵌入正文，严格遵守 `图 X ｜ 标题` 中文标点规范；
   - 绑定独立设计的专用非图封面（如 900×383 科技横幅），严禁使用正文插图作为封面；
   - 正文汉字数必须 $\ge 1500$（标准 2500~3500 字）。

---

## 3. Multi-Article Draft Packaging & Word Count Redlines (多图文字数与结构红线)

- **草稿包规格**：标准 1 头条 + 3 次条 = 4 篇图文；
- **主篇（Slot 1）**：严格 $\ge 1500$ 汉字；
- **次篇（Slots 2-4）**：每篇严格 $\ge 1000$ 汉字；
- **署名规范**：自然真实三字姓名（`撰文：...  审核：...  编辑：...`），严禁带假角色或昵称修饰；
- **发布安全门禁**：后台草稿生成 100% 自动化，正式向粉丝群发必须由管理员在手机端手动确认。

---

## 4. Strict Image Naming & Zero-Fallback Cover Protocol (全要素命名与零回退封面物理规范)

### 4.1 全要素唯一命名空间三元规范（Strict Immutable File Naming Specification）
所有向微信公众平台素材库（`filepage`）上传的图片文件，**必须且只能**采用包含全局唯一上下文的结构化命名，严禁任何未包含 DOI、日期或栏目的通用文件名（如 `fig_*.png`）：
1. **文献正文插图**：
   - 命名格式：`paper_{account_key}_{doi_slug}_{date}_fig{idx}.png`
   - 示例：`paper_guoke_10_1038_s41467-024-46553-9_20261111_fig1.png`
   - 物理隔离：凡文件名以 `paper_` 开头或包含 `_fig` 者，在底层代码中硬编码标识为 `IS_PAPER_FIGURE = True`，永久封锁其作为封面的可能性。
2. **主篇头条专属封面 (2.35:1)**：
   - 命名格式：`cover_head_{account_key}_{doi_slug}_{date}.png`
   - 示例：`cover_head_guoke_10_1038_s41467-024-46553-9_20261111.png`
   - 规格：900×383 像素高科技横幅，严格与当日论文题名及作者单位绑定。
3. **次篇专栏专属封面 (1:1 正方形)**：
   - 命名格式：`cover_sub_{account_key}_{pillar_id}_{date}.png`
   - 示例：`cover_sub_guoke_industrial_rd_20261111.png`
   - 规格：500×500 像素模块化科技封面，按栏目体系独立设计，严禁使用任何正文文献插图。

### 4.2 零盲取封面物理断言（Zero Fallback Invariant）
- 彻底废除任何从素材库自动抓取、轮询历史素材填充封面的机制；
- 草稿打包函数 `build_multi_article_draft` 强制校验：输入的 4 篇文章必须全部显式提供合法的 `file_id` 与 `cdn_url`；
- 违者直接抛出 `AssertionError("[COVER_MISSING_ERROR] Slot X is missing explicit cover!")`，阻断向微信后台提交。
