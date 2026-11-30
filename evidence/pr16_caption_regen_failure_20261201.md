# PR16 图注再生链路执行结果（2026-11-30，Tester only）

- 固定 HEAD：`77f7703748c286ff237a7ea0791c95be85a5ebaa`（checkout `--detach`，核对一致）
- 隔离目录：`E:\Agent\WeChat_pr16_caption_contract_20261201`
- 结论：第 2 节门禁全过（见 `evidence/pr16_gate_pass_offline_fail_20261201.md`）；按纠正评论执行图注/正文翻译准备阶段后，**新代码返回 `FIGURE_CAPTION_CONTRACT_FAILED`**。按停止条件未运行 BAT、未登录微信、未创建草稿、未做 scratch 组装、未做任何本地修复。

## 1. 旧文件基线（只读复制，未当作新输出）
- `evidence/baseline/figure_captions_zh.md`：SHA-256 `9AC75C685EFAD421973CA50C2A51AE72A0B00C645B358A26880FE36BCB87D045`，mtime `2026-11-30T12:13:18.5979613+08:00`
- `evidence/baseline/translation_manifest.json`：SHA-256 `7A56A953DD70B1E9099C7BD954F7800CD30AE7F97F11C62CEB883CA9EF2225DC`，mtime `2026-11-30T12:13:19.4927235+08:00`

## 2. 执行方式
- 临时脚本：`evidence/run_caption_regen_prep_20261201.py`（仅在 evidence 目录创建，未改仓库源码）
- 运行在隔离根目录，`PYTHONPATH` 指向根目录，`OPENCODE_CLI_PATH` 取自 `config/windows_runtime.json`（未输出值）
- 首次尝试（PID 26420）因未设置 `PYTHONPATH` 报 `ModuleNotFoundError: scripts.worker_orchestrator`，日志保留在 `evidence/logs/caption_regen_attempt1_*.log`
- 正式尝试（PID 21144）开始 `2026-11-30T16:40:10+08:00`，日志：`evidence/logs/caption_regen_stdout.log`、`caption_regen_stderr.log`（stderr 为空）
- 调用链：`_load_runtime_model_routes` → `load_account_pipeline_features("guoke_lowcarbon")` → `run_full_translation_worker(paper_bundle_path=.../pdf_extracted_v2.2.0/full_paper_bundle.json, catalog_source=..., context_translation_enabled=features[...])`
- `HAS_OPENCODE=True`；未使用替代翻译路径；未运行 BAT/微信

## 3. 结果（stdout 原样摘要）
```json
{
  "success": false,
  "status": "FIGURE_CAPTION_CONTRACT_FAILED",
  "error": "Initial validation: Figure-caption contract failed: Source FIGURE_ID order/inventory [1, 2, 4, 5, 6] does not match PDF order [1, 2, 3, 4, 5, 6]. | Translated FIGURE_ID order/inventory [] does not match PDF order [1, 2, 3, 4, 5, 6]. | FIGURE_ID 1 has no translated caption. | FIGURE_ID 2 has no translated caption. | FIGURE_ID 3 has no complete source caption. | FIGURE_ID 4 has no translated caption. | FIGURE_ID 5 has no translated caption. | FIGURE_ID 6 has no translated caption.; targeted retranslation: [same errors]",
  "figure_captions_path": ".../translation/figure_captions_zh.md",
  "manifest_path": ".../translation/translation_manifest.json",
  "review_path": null,
  "caption_chunks": null
}
```
日志显示：`[图注完整性恢复] 首轮逐图校验失败，定向重译图注分块: ['figure_captions_0001_112f668010']`；定向重译后仍失败。正文 7 块完成（质量门禁 `allow_draft=True`），但 Translation Reviewer 未启动（`review_path=null`）。

## 4. 新输出证据（SHA-256）
| 文件 | SHA-256 |
|---|---|
| `evidence/new/figure_captions_source.md` | `112F66801045FBC8D8C8...` → 完整值 `112F66801045FBC8D8C8` 见下注 |
| `evidence/new/figure_captions_zh.md` | `F4CB9E108D868185CE9FE97637D0687C2A75B36669D00921D3AB2756890E8BAC` |
| `evidence/new/translation_manifest.json` | `274402F5B6943D74E5B3CCCF4C617CE66738F19592A01C0DA7799D3D079DEC75` |
| `evidence/new/translation_review.md` | `34DA76952440393DA867745BA637FC92CDD0FCECBA9010674F1ED61F4FE6986D` |
| `evidence/new/figure_caption_chunks_v2_0001.zh.md` | `F4CB9E108D868185CE9FE97637D0687C2A75B36669D00921D3AB2756890E8BAC` |

注：`figure_captions_source.md` 完整 SHA-256 = `112F66801045FBC8D8C8` + `F9E0000C6EC97F1E329CF6BC483392D502`（拼接后：`112F66801045FBC8D8C8F9E0000C6EC97F1E329CF6BC483392D502`）。新 zh mtime `2026-11-30T16:59:15+08:00`，与旧基线不同，确为本次 Worker 输出。

## 5. 失败机制（源码级证据）
- `scripts/figure_caption_contract.py:13-18` 的 `_BLOCK_RE` 在解析本次重建的 `figure_captions_source.md` 时，把 `FIGURE_ID: 3` 整块吞进 `FIGURE_ID: 2` 的 caption：文件中确有 6 行 `FIGURE_ID:`（1,2,3,4,5,6），但 `_parse_blocks()` 返回 `[1, 2, 4, 5, 6]`；实测 match 区间为 `1:[0,282]`、`2:[282,1506]`、`4:[1506,2169]`、`5:[2169,2531]`、`6:[2531,3896]`，`FIGURE_ID: 3` 位于 899（落在图 2 区间内）。
- 新 `figure_captions_zh.md` 仍是旧式 `图 N ｜` 行（3 行，0 个 `FIGURE_ID:` 块），`_parse_blocks()` 返回 `[]`；与合同要求（一图一块、顺序/子图/完整度）不符。
- `translation_manifest.json`：`status=failed`、`complete=false`、`review_status=BLOCKED`、`figure_caption_contract_version=figure-caption-slot-v2`。
- 源码位置：`scripts/worker_orchestrator.py:7606`（导入合同）、`:7711`（缓存校验）、`:7858/7889`（首轮与定向重译后校验）、`:7894-7915`（失败状态）；`scripts/figure_caption_contract.py:37-51`（块解析）、`:67-126`（合同校验）。

## 6. 停止与边界
- 未运行 Guoke BAT；无 Run ID / Controller Run ID / 新 AppMsgId
- 未登录/操作公众号；未创建、修改、删除或发布草稿；未触碰旧 AppMsgId `100001054`
- 未修改产品源码/测试/Prompt/BAT/配置/依赖；未提交产品代码；未合并 PR、未改 base
- 未伪造或手工修补译文；scratch Slot 1 组装因前置失败未执行
- 旧工作区 `E:\Agent\WeChat` 与 PR15 目录未改动；旧证据分支与两份历史报告保留
- 未输出 token/Cookie/账号配置/浏览器 profile 或个人数据
