# PR16 重新执行：门禁通过，离线六图回归失败 → 停止（2026-11-30）

- 固定 HEAD：`77f7703748c286ff237a7ea0791c95be85a5ebaa`（`git checkout --detach` 后核对一致，工作树干净）
- 隔离目录：`E:\Agent\WeChat_pr16_caption_contract_20261201`
- 结论：第 2 节全部门禁通过；第 3 节旧真实数据离线图注核验不通过，按停止条件未运行 BAT、未登录公众号、未创建草稿。

## 1. 门禁（统一 python -m，全部通过）
| 命令 | 退出码 | 结果 |
|---|---:|---|
| `python -m compileall -q scripts\worker_orchestrator.py scripts\figure_caption_contract.py` | 0 | 通过 |
| `python -m pytest -q tests\test_figure_caption_contract.py` | 0 | 9 passed |
| `python -m pytest -q tests\test_article_body_extraction.py` | 0 | 1 passed |
| `python -m pytest -q tests\test_native_collection_assigner.py` | 0 | 12 passed, 5 subtests passed |
| `python -m pytest -q tests\test_native_collection_direct_click.py` | 0 | 3 passed |
| `python -m pytest -q tests\test_collection_preflight_and_tail_link.py` | 0 | 4 passed |

`git fetch origin` 成功；checkout 前 HEAD 为上一轮证据分支 `9add2e7…`，切换后 HEAD 与固定 SHA 一致，`git status --short` 为空。

## 2. 旧真实数据离线回归（只读复制，原目录未动）
复制来源：`E:\Agent\WeChat_pr15_retry_20261130\data\daily_runs\2026-11-30\guoke_lowcarbon\20261130T104615-9dbdbfb2\` 与 `data\literature_cache\10_1002_adfm_79939\`；目标：新隔离目录 `offline_regression\input\`。

| 项 | 实测 |
|---|---|
| bundle 主文 FIGURE_ID | 1,2,3,4,5,6（6 幅，顺序正常） |
| `figure_captions_source.md` 的 `FIGURE_ID:` 块 | 6（与 bundle 一致，源图注完整） |
| `figure_captions_zh.md` 的新契约 `FIGURE_ID:` 块 | **0**（文件为旧式 `图 N ｜` 行，仅 3 行） |
| `slot1.md` 图片行 | 6（每图一行），6 个 URL 全部与 `uploaded_assets_manifest.json` 的 `figures_cdn` 对应图号一致 |

逐图（源 `full_caption` 字符数 / 旧中文 alt 字符数 / 其中汉字数）：
- 图 1：224 / 69 / 48
- 图 2：571 / **11 / 5**（旧草稿缩写，正是本次要求恢复的图）
- 图 3：533 / 228 / 70
- 图 4：593 / 287 / 103（无独立权威中文翻译记录，仅 Writer 自写）
- 图 5：302 / 129 / 44（同上）
- 图 6：1291 / 476 / 199（同上）

新代码 `scripts/figure_caption_contract.py:67-126` 的 `validate_figure_caption_translation()` 要求译文严格按 FIGURE_ID 成块、顺序与 inventory 一致、ALLOWED_SUBPANELS 原样保留、汉字数不少于源长度的 min 阈值、每个子图字母齐全。旧 `figure_captions_zh.md` 有 0 个新契约块，必然被拒绝；图 2 只有 5 个汉字、图 4–6 没有权威译文记录，均不满足新契约。

## 3. 停止项确认
- 未运行 Guoke BAT（无 Run ID / Controller Run ID / 新 AppMsgId）
- 未登录/操作公众号；未创建、修改、删除或发布草稿；未触碰旧 AppMsgId `100001054`
- 未修改源码/测试/Prompt/BAT/配置/依赖；未提交产品代码；未合并 PR、未改 base
- 旧证据分支与 `evidence/pr16_gate_failure_20261201.md` 保留未覆盖
- 未输出 token/Cookie/账号配置/浏览器 profile 或个人数据
- 按评论说明，未把 PR16 Actions #1181 / PR15 #1157 的红灯当作通过或失败证据

## 4. 后续条件
需由代码负责人提供符合 `FIGURE_ID:` 块契约、覆盖 6 幅图且图 2 为完整权威译文的中文图注数据（或在允许 Worker 的生产运行中由新代码按契约重新生成并校验通过）后，才能继续第 4、5 节的一次真实 Guoke 草稿生产与逐篇 iframe DOM 读回。