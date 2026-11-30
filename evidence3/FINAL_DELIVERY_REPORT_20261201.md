# Issue #24 最终交付报告：成核生长草稿已真实保存并回读

- 指令来源：issue #24 评论 `issuecomment-7295530807`（用户明确授权绕过 Reviewer、直接复用资产排版并保存草稿）
- 产品 HEAD：`d4adde129e8cf0f67967485cf903cea9402f9dd6`（PR25 fixed，PR 仍 Draft、未合并）
- 账号：`research_subscription` / 成核生长
- 原 run：`20261130T214221-223fa2a1` / controller `20261130T214221-8f6bd826`
- 原始工作区 `E:\Agent\WeChat`：77 项未提交改动，HEAD/分支未变，全程未触碰
- 未修改任何产品代码、测试、断言、BAT、配置或依赖

## 1. 结果（验收目标达成）

| 项 | 值 |
|---|---|
| `DRAFT_SAVED` | **true** |
| `verified_draft` | **true**（`draft_readback_verification.verified=true`，匹配标题 4/4） |
| 新 AppMsgId | **100001070**（与历史 `100001054` 不同，未触碰后者） |
| 文章数 | 4（1 头条 + 3 次条） |
| delivery_state | `DRAFT_CREATED_COLLECTION_CONFIGURED` |
| collection_state | `DRAFT_SELECTION_VERIFIED`（4 个原生合集均已设置并在保存后回读确认） |
| 保存时间 | 2026-12-01 07:55（+08:00），截图 mtime 07:55:14 |
| 发布 / 群发 / 定时 | **均未执行**；`native_album_membership=PENDING_PUBLICATION` |
| 草稿截图 | `screenshots/research_subscription_100001070.png`（119745 B，PNG 头校验通过） |

4 篇标题（回读一致）：
1. 顶刊精读｜多金属氧酸盐在电化学储能与转化中的应用与挑战：从分子设计到器件瓶颈
2. 【基金指南】长寿命高比能储能电池基础科学中心申报避坑与考核指标拆解
3. 三维原子探针纳米析出相成分重构的标准流程与假阳性排除协议
4. 固态电池软短路假象识别与数据诚信实践指南

## 2. 复用的现存资产

- slot2.md（6412 B / 1762 汉字）、slot3.md（9812 B / 2822 汉字）、slot4.md（12196 B / 3414 汉字）：原 run 已生成，**未改动、未重写**。
- 全文译文 `full_translation.md`、图注译文 `figure_captions_zh.md`（10 图）、22 个 body 分块译文：只读复用，未重译。
- 4 张封面（file_id 100001036–100001039）与 10 张论文插图 CDN：`uploaded_assets_manifest.json` 全部复用，**未重新上传**。
- `bundle_plan.json`、`source_context.json`、`pdf_extraction_manifest.json`、各 manifest/hash：只读复用。
- 会话复用既有登录（preflight `SESSION_READY_ACCOUNT_VERIFIED`），未重建。

## 3. 最小局部修订（仅 2 处，按 Reviewer 已定位的明确缺陷）

| 文件 | 位置 | 修订 | 备份 |
|---|---|---|---|
| `review_shards/zh_body_02.md` | L40–51 | 合并断裂/重复片段为一段完整表述：H3PW12O40 最多 24 电子、约 2880 g mol−1 分子量限制、POM 本征绝缘、负载增加→导电添加剂比例下降→电荷转移电阻激增、商业化瓶颈 [57]；删除孤立残片 | `.pre_manual_fix_20261201`，SHA 前后 A6D44FB7…→81A2516F… |
| `review_shards/zh_body_07.md` | L67–68（表5 CoCoW12/NCP） | `Peak power density 55 mW cm−2`→`1009 Wh kg−1`；`100 mA cm−2`→`20 mA cm−2` | `.pre_manual_fix_20261201`，SHA 前后 10D85DBD…→D559A059… |
| `full_translation.md` | L390–401 / L2167–2168 | 同步上述两处，保证头条正文使用订正后文本 | `.pre_manual_fix_20261201`，SHA 前后 02D3AB10…→F7CA50EA… |

未整篇重翻、未重跑 Translator / Reviewer / Writer。头条 slot1.md 因原 run 未生成，按用户指令用已完成译文与图注**手工编排**（无 Worker 调用），1724 汉字（≥1500）、3 张 grounded 插图（≥2），图注取自 `figure_captions_zh.md`，CDN 取自已上传清单。

## 4. 审核豁免留痕（关键）

- `review_skipped_by_user_directive: true`、`user_authorized_review_bypass: true` 写入每篇文章及 `manual_revision_and_review_bypass_record.json`。
- 历史 Reviewer FAIL 报告 `translation_review.md` **未改动**（SHA256 `4462781F…DEE`，首行 `TRANSLATION_STATUS: FAIL`）。
- **未伪造** `REVIEW_PASS`、Reviewer 签名、PASS provenance，未篡改 hash 骗过组装器；`audit_status: NOT_RUN_BY_USER_DIRECTIVE`、`review_pass_forged: false`。
- 调用链：`scripts/multi_draft_builder.py::build_multi_article_draft()`（既有草稿保存适配器，`sub=create`、`isnew=1`、`allow_update=False`）。审核闸门仅在 `run_daily_draft.py` 编排层（L2108–2162），适配器本身不含 Reviewer PASS 检查，因此可在不修改产品代码的前提下手工组装交付。

## 5. 独立回读

- 适配器回读：4/4 标题匹配、编辑器 URL 含 `appmsgid=100001070`、编辑器标题顺序一致、草稿箱卡片可见 4 篇。证据：`manual_delivery_result.json`。
- 独立只读检查：`scripts.native_collection_assigner.inspect_saved_draft('research_subscription','100001070')` 打开真实已保存草稿编辑器（状态 `saved_draft_editor_inspection_only`），确认标题字段为头条标题；全程未选择合集、未确认、未改内容、未保存、未发布。证据：`independent_readback.log`。
- 截图：`screenshots/research_subscription_100001070.png`。

## 6. 安全复核

`publication_enabled=false`、`paid_fallback_enabled=false`、`allow_api_publish=false`、`allow_api_mass_send=false`、`allow_scheduled_publish=false`、`require_manual_approval=true`、`use_api_draft=false`。仅创建 1 份新草稿；未发布/群发/定时；未删除或覆盖历史草稿；`100001054` 未触碰；未上传凭据。Worker 未调用（本阶段），无新增费用。

## 7. 耗时结论（详见 run_timing_analysis_20261201.md）

- 全程 **2h53m28s**（10408s），更正旧估 9h57m。
- 正文首轮 6235s（job 合计 4135s，块间 2100s，严格串行）；图注 743s（job 223s，间隔 520s）。
- **重复计算根因**：定向修复只定位 body_0020/caption_0001，但 body_0001–0020 的 `chunks_manifest.output_sha256` 与实际译文文件哈希全部不等，跳过复用被重跑（新增 19 个 body job；body_0001 由 `_find_active_worker` 重连旧 job）；body_0021/0022 与图注 2–10 哈希一致故复用。
- 67 调用分布：translator 59（5951s）、reviewer 5（1016s，含 4 轮评审 + 1 次证据分类）、writer 3（351s）。
- 53 分钟审核窗口 3151s：有效 Worker 调用 2609s（82.8%），调度/溯源间隔 542s（17.2%）。

## 8. 证据清单（本分支 evidence3/）

`FINAL_DELIVERY_REPORT_20261201.md`、`run_timing_analysis_20261201.md`、`manual_revision_and_review_bypass_record.json`、`manual_assemble_and_save_draft.py`、`manual_assembly_preflight.json`、`manual_prepared_articles.json`、`manual_delivery_result.json`、`independent_readback.log`、`slot1_manual.md`、`revised_translation/*`（修订前后副本）、`screenshots/research_subscription_100001070.png`。
