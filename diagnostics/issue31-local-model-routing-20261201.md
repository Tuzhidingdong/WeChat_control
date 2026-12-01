# Issue #31 本地诊断报告：本地 Windows 真实项目模型目录读取与免费模型路由筛选（只读）

- 报告路径：`diagnostics/issue31-local-model-routing-20261201.md`
- 诊断分支：`diagnose/issue31-local-model-routing-20261201`（基于 PR #30 HEAD `047b7f2422eed3b5f70ab3f78ecaaa4139461883` 的独立临时检出）
- 生成时间（UTC）：2026-12-01T03:58:35+00:00
- 真实项目（脱敏别称 **project-A**）：`E:\Agent\WeChat`
- 任务性质：只读诊断。未开发算法、未修改任何产品代码 / 配置 / 测试 / BAT / Agent Prompt，未调用模型，未启动 Worker，未运行流水线，未写草稿。

---

## 0. 执行环境与命令

| 项 | 值 |
|---|---|
| OpenCode CLI 版本（现场记录） | `opencode v2.2.6` |
| CLI 退出码 | 0 |
| CLI 可执行文件 | `opencode.CMD` |
| CLI stderr（尾部，脱敏） | `(空)` |
| 使用的 Project Model API | `/api/model` |
| 完整命令 | `opencode api --standalone GET /api/model?location[directory]=E:\Agent\WeChat` |
| 执行工作目录 | 真实项目根目录（project-A） |
| 查询耗时 | 2.3 s |

读取方式：在独立临时 worktree/镜像中检出 PR #30 HEAD（`047b7f2422eed3b5f70ab3f78ecaaa4139461883`），导入其
`opencode_model_catalog` / `opencode_model_router` / `opencode_cli_runner`；
Model API 的 `location[directory]` 指向真实项目 **project-A**，不是临时 worktree，
因此读取到的就是真实项目的 Provider 与项目级配置作用域。

**未落盘原始响应**：使用 PR #30 的进程内取数路径（subprocess → Python 内存解析），
**没有**调用会把完整 `Model.Info` 原样写盘的 `load_model_catalog()` 持久化路径。
原始响应、原始 stderr、环境变量、`settings`、`headers`、`body`、`compatibility`、`package`、
`time` 及任何 API key / token / Cookie / 认证头均未写入文件、终端或本报告。
（统计确认：536 条目的 `settings`/`headers`/`body` 属 Provider 原始设置，已整类剔除。）

未使用 `opencode auth list`，未请求 models.dev 公共目录。

## 1. 问题 1：目录规模与 Provider 分布

- **有效模型总数：536**，**Provider 数：6**。
- Provider 分布：`openrouter` 351, `openai` 75, `opencode` 48, `opencode-go` 30, `google` 19, `nvidia` 13
- 全部条目 `type=chat`（536），`status=active`
  （536）。
- 价格可解析率 100%：无一例"价格未知"（四项价格全部为可解析数值）。

**策略配置实际使用情况**

- 实际生效的策略文件：`E:\Agent\WeChat\config\opencode_models_policy.json`（存在，已使用它，SHA256 前 16 位 `80e5b8fbbce73a96`）。
- 未使用 PR #30 的 `opencode_models_policy.example.json`（真实项目已有生效配置）。
- 未创建、未修改任何配置文件。
- 注意：该策略的 `catalog.api_url`（Go HTTP 端点）与 `cache_path` 描述的是旧 Go 池；
  本任务按 Issue 要求改走本地 Project Model API 取目录，仅**角色规则**取自上述策略文件。

## 2. 问题 2：通过现有价格/角色规则的模型

免费定义按原样执行：`input` / `output` / `cache read` / `cache write`
四项**全部为数值 0**；任一项未知、缺失、不可解析或非零即淘汰。

- **合格（免费）候选：43 个**，全部 `paid_fallback_enabled=false` 下无任何付费回退。
- 免费候选的 Provider 分布：`openrouter` 15, `nvidia` 13, `opencode` 11, `google` 2, `opencode-go` 2
- 免费候选中支持 `image` 输入模态的：**22 个**（与 Vision 一节相关）。

## 3. 问题 3：Translator / Writer / Reviewer 的路由结果

五个角色的合格候选、顺序与首选**完全相同**。原因（现状如实报告，未修改）：

1. 策略中所有角色的 `allowed_model_ids` / `allowed_paid_model_ids` 均为空，
   `allow_paid_fallback=false`，`min_context_tokens` / `min_output_tokens` 均为 0，
   所以同一份目录对五角色给出同一合格集。
2. 策略里的 `preferred_model_ids` 是**未加 Provider 限定的裸 ID**（`iceman-contributor-free`、
   `beam-free`、`longcat-2.5-free`），而 `rank_models()` 产出的是 provider-qualified ID
   （`opencode-go/iceman-contributor-free`），`preferred_rank` 因此全部落空，
   排序回落到目录原始顺序 —— **`preferred_model_ids` 目前实际不生效**。

**第一选择 / 后备：**

| 角色 | 第一选择 | 第二后备 | 第三后备 | 完整顺序 |
|---|---|---|---|---|
| translator | `opencode/seaglass-alpha-free` | `opencode/tidepool-alpha-free` | `opencode/hy4-flash-free` | 见下表 43 项 |
| writer | `opencode/seaglass-alpha-free` | `opencode/tidepool-alpha-free` | `opencode/hy4-flash-free` | 与 translator 相同 |
| reviewer | `opencode/seaglass-alpha-free` | `opencode/tidepool-alpha-free` | `opencode/hy4-flash-free` | 与 translator 相同 |
| recovery | `opencode/seaglass-alpha-free` | `opencode/tidepool-alpha-free` | `opencode/hy4-flash-free` | 与 translator 相同（仅路由候选，无独立 Worker 路径） |
| classification | `opencode/seaglass-alpha-free` | `opencode/tidepool-alpha-free` | `opencode/hy4-flash-free` | 与 translator 相同（仅路由候选，无独立 Worker 路径） |

完整合格候选顺序（按 `rank_models()` 输出，五角色共用的同一份）：

| # | 模型 ID (provider-qualified) | Provider | 名称 | 上下文 | 最大输出 | 输入模态 | 价格(输入/输出/cache读/cache写) |
|---:|---|---|---|---:|---:|---|---|
| 1 | `opencode/seaglass-alpha-free` | opencode | Seaglass Alpha Free | 1,048,576 | 131,072 | text | 0.0/0.0/0.0/0.0 |
| 2 | `opencode/tidepool-alpha-free` | opencode | Tidepool Alpha Free | 1,048,576 | 131,072 | text | 0.0/0.0/0.0/0.0 |
| 3 | `opencode/hy4-flash-free` | opencode | Hy4 flash Free | 1,048,576 | 65,536 | text/image | 0.0/0.0/0.0/0.0 |
| 4 | `openrouter/baidu/ernie-5.5-flash-preview:free` | openrouter | ERNIE-5.5-Flash-Preview (free) | 1,024,000 | 921,600 | text | 0.0/0.0/0.0/0.0 |
| 5 | `opencode/iceman-free` | opencode | Iceman Free | 262,144 | 131,072 | text | 0.0/0.0/0.0/0.0 |
| 6 | `openrouter/liquid/lfm-3-1.7b:free` | openrouter | LFM3-1.7B (free) | 262,144 | 8,192 | text | 0.0/0.0/0.0/0.0 |
| 7 | `openrouter/particle-ai/particle-1:free` | openrouter | Particle-1 (free) | 1,048,576 | 943,718 | text/image | 0.0/0.0/0.0/0.0 |
| 8 | `opencode-go/iceman-contributor-free` | opencode-go | Iceman Contributor Free | 262,144 | 131,072 | text | 0.0/0.0/0.0/0.0 |
| 9 | `nvidia/moonshotai/kimi-k3.1-pro` | nvidia | Kimi K3.1 Pro | 1,048,576 | 65,536 | text/image/video | 0.0/0.0/0.0/0.0 |
| 10 | `opencode/flint-40b-free` | opencode | Flint 40B Free | 262,144 | 65,536 | text | 0.0/0.0/0.0/0.0 |
| 11 | `openrouter/recursive/flint-v1.0:free` | openrouter | Flint (free) | 262,144 | 235,929 | text | 0.0/0.0/0.0/0.0 |
| 12 | `nvidia/minimaxai/minimax-m3.1-flash` | nvidia | MiniMax-M3.1-Flash | 262,144 | 262,144 | text/image/video | 0.0/0.0/0.0/0.0 |
| 13 | `opencode/deepseek-v4.1-flash-free` | opencode | DeepSeek V4.1 Flash Free | 200,000 | 32,000 | text/image | 0.0/0.0/0.0/0.0 |
| 14 | `nvidia/nvidia/nemotron-3.5-super-vl-120b-a12b` | nvidia | Nemotron 3.5 Super VL 120B A12B | 1,048,576 | 8,192 | text/image/video | 0.0/0.0/0.0/0.0 |
| 15 | `opencode/nemotron-3.5-super-vl-free` | opencode | Nemotron 3.5 Super VL Free | 1,048,576 | 131,072 | text/image | 0.0/0.0/0.0/0.0 |
| 16 | `openrouter/nvidia/nemotron-3.5-super-vl:free` | openrouter | Nemotron 3.5 Super VL (free) | 1,000,000 | 131,072 | text/image/video | 0.0/0.0/0.0/0.0 |
| 17 | `opencode-go/beam-free` | opencode-go | Beam Free | 1,048,576 | 131,072 | text | 0.0/0.0/0.0/0.0 |
| 18 | `nvidia/mistralai/mistral-large-4-1t-a52b` | nvidia | Mistral Large 4 | 262,144 | 262,144 | text/image | 0.0/0.0/0.0/0.0 |
| 19 | `opencode/beam-free` | opencode | Beam Free | 1,048,576 | 131,072 | text | 0.0/0.0/0.0/0.0 |
| 20 | `opencode/mimo-v2.6-flash-free` | opencode | MiMo-V2.6-Flash Free | 200,000 | 32,000 | text/image/audio/video | 0.0/0.0/0.0/0.0 |
| 21 | `nvidia/stepfun-ai/step-5-preview` | nvidia | Step 5 Preview | 1,048,576 | 1,048,576 | text/image | 0.0/0.0/0.0/0.0 |
| 22 | `nvidia/z-ai/glm-5.3-flash` | nvidia | GLM-5.3-Flash | 1,000,000 | 131,072 | text/image | 0.0/0.0/0.0/0.0 |
| 23 | `nvidia/nvidia/nemotron-3.5-lightning-30b-a3b` | nvidia | Nemotron 3.5 Lightning 30B A3B | 262,144 | 262,144 | text | 0.0/0.0/0.0/0.0 |
| 24 | `opencode/nemotron-3.5-lightning-free` | opencode | Nemotron 3.5 Lightning Free | 262,144 | 262,144 | text | 0.0/0.0/0.0/0.0 |
| 25 | `openrouter/nvidia/nemotron-3.5-lightning:free` | openrouter | Nemotron 3.5 Lightning (free) | 1,000,000 | 65,536 | text | 0.0/0.0/0.0/0.0 |
| 26 | `nvidia/poolside/laguna-xs-2.1` | nvidia | Laguna XS 2.1 | 262,144 | 16,384 | text | 0.0/0.0/0.0/0.0 |
| 27 | `openrouter/openrouter/fusion` | openrouter | Fusion | 1,000,000 | 128,000 | text | 0.0/0.0/0.0/0.0 |
| 28 | `nvidia/nvidia/nemotron-3-ultra-550b-a55b` | nvidia | Nemotron 3 Ultra 550B A55B | 1,000,000 | 65,536 | text | 0.0/0.0/0.0/0.0 |
| 29 | `openrouter/nvidia/nemotron-3-ultra-550b-a55b:free` | openrouter | Nemotron 3 Ultra (free) | 1,000,000 | 65,536 | text | 0.0/0.0/0.0/0.0 |
| 30 | `nvidia/nvidia/nemotron-3.5-content-safety` | nvidia | Nemotron 3.5 Content Safety | 128,000 | 8,192 | text/image | 0.0/0.0/0.0/0.0 |
| 31 | `nvidia/nvidia/nemotron-3-nano-omni-30b-a3b-reasoning` | nvidia | Nemotron 3 Nano Omni | 256,000 | 65,536 | text/image/video/audio | 0.0/0.0/0.0/0.0 |
| 32 | `openrouter/nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free` | openrouter | Nemotron 3 Nano Omni (free) | 256,000 | 65,536 | text/image/video/audio | 0.0/0.0/0.0/0.0 |
| 33 | `openrouter/openrouter/pareto-code` | openrouter | Pareto Code Router | 2,000,000 | 200,000 | text | 0.0/0.0/0.0/0.0 |
| 34 | `google/gemma-4-26b-a4b-it` | google | Gemma 4 26B A4B IT | 262,144 | 32,768 | text/image | 0.0/0.0/0.0/0.0 |
| 35 | `google/gemma-4-31b-it` | google | Gemma 4 31B IT | 262,144 | 32,768 | text/image | 0.0/0.0/0.0/0.0 |
| 36 | `openrouter/google/gemma-4-31b-it:free` | openrouter | Gemma 4 31B (free) | 262,144 | 32,768 | image/text/video | 0.0/0.0/0.0/0.0 |
| 37 | `openrouter/google/gemma-4-26b-a4b-it:free` | openrouter | Gemma 4 26B A4B  (free) | 262,144 | 32,768 | image/text/video | 0.0/0.0/0.0/0.0 |
| 38 | `openrouter/openrouter/free` | openrouter | Free Models Router | 200,000 | 8,000 | text/image | 0.0/0.0/0.0/0.0 |
| 39 | `openrouter/openrouter/bodybuilder` | openrouter | Body Builder (beta) | 128,000 | 128,000 | text | 0.0/0.0/0.0/0.0 |
| 40 | `nvidia/nvidia/llama-3.1-nemotron-safety-guard-8b-v3` | nvidia | llama-3.1-nemotron-safety-guard-8b-v3 | 128,000 | 4,096 | text | 0.0/0.0/0.0/0.0 |
| 41 | `opencode/big-pickle` | opencode | Big Pickle | 200,000 | 32,000 | text | 0.0/0.0/0.0/0.0 |
| 42 | `nvidia/google/google-paligemma` | nvidia | paligemma | 128,000 | 8,192 | text/image | 0.0/0.0/0.0/0.0 |
| 43 | `openrouter/openrouter/auto` | openrouter | Auto Router | 2,000,000 | 2,000,000 | text/image/audio/pdf/video | 0.0/0.0/0.0/0.0 |

**每个实际 Worker 角色的建议用法（严格按上述顺序回退，不打开付费回退）：**

- Translator / Writer / Reviewer 一律从 `opencode/seaglass-alpha-free` 开始，按上表序号依次回退；
- Recovery / Classification 虽有路由候选，但**不代表已有独立 Worker 执行路径**，本任务不做此声称。

## 4. 问题 4：PDF Vision 候选

- 调用的是**真实项目现有**纯筛选入口 `scripts/pdf_vision_fallback.py::select_vision_candidates()`
  （`role="translator"`，同一份内存模型目录，同一份策略）。
- **候选数：0**——即按现有逻辑**筛不出任何 Vision 候选**。
- 注册表（history）来源：`E:\Agent\WeChat\data\runtime\opencode\vision_capability_registry.json`，
  历史条目：`beam-free`, `hungerg-free`, `hy4-flash-free`, `iceman-contributor-free`, `longcat-2.5-free`。
  为避免写入，读取的是临时副本；真实注册表与历史 outcome 未被修改。

**原因（如实报告，未自行重写替代逻辑）：**

1. 现有 `_model_supports_image_metadata()` 读取 `model["modalities"]["input"]`，
   而 Project Model API 返回的是 `capabilities.input`（**没有任何条目带 `modalities` 字段**，
   实测 modality 命中数 0）。因此所有候选在读元数据这一步就全部被判为
   `METADATA_NO_IMAGE_MODALITY`。
2. 附带问题：`rank_models()` 产出 provider-qualified ID，而注册表历史键是裸 ID
   （`hy4-flash-free` 等），因此即使修好第 1 点，历史 `actual_image_support` /
   冷却 / 轮转统计也不会附着到候选上。

**旁证（仅说明本项目可行域，不属于现有筛选逻辑的决策）**：若按
`capabilities.input` 判定，目录中共 **386** 个模型含 `image`
模态，其中免费合格候选中含 `image` 的共 **22** 个，例如
`opencode/hy4-flash-free`, `openrouter/particle-ai/particle-1:free`, `nvidia/moonshotai/kimi-k3.1-pro`, `nvidia/minimaxai/minimax-m3.1-flash`, `opencode/deepseek-v4.1-flash-free`, `nvidia/nvidia/nemotron-3.5-super-vl-120b-a12b`。
这一条只是给维护者定位用，**没有**用于本次 Vision 筛选结论。

## 5. 问题 5：Go 以外 Provider 新增的免费候选

- Go 池（`opencode-go`）免费候选仅 2 个：`opencode-go/beam-free`, `opencode-go/iceman-contributor-free`。
- 非 Go Provider 免费候选 41 个，按 Provider：
  `openrouter` 15, `nvidia` 13, `opencode` 11, `google` 2

即新增主要来自 **`opencode`（11）+ `openrouter`（15）
+ `nvidia`（13）+ `google`（2）**。

## 6. 问题 6：常见模型排除情况

- 排除统计（每个角色、每次全量目录相同）：
  - 价格非零（`paid_fallback` 关闭）：**493**
  - 价格未知：0
  - 状态不可用：0（目录内全部 `status=active`）
  - 能力 / 上下文 / 策略不符：0（角色下限全为 0，allowlist 为空）
- 典型被排除项（均为价格非零，非零即排除）：

| 系列 | 免费 | 付费（因价格非零排除） |
|---|---:|---:|
| claude | 0 | 26 |
| gpt-5.* | 0 | 64 |
| gpt-4.* | 0 | 10 |
| gemini | 0 | 39 |
| grok | 0 | 10 |
| qwen | 0 | 43 |
| deepseek | 1 | 22 |
| glm | 1 | 22 |
| kimi | 1 | 13 |
| minimax | 1 | 7 |
| llama | 1 | 10 |
| gemma | 5 | 6 |
| mistral | 1 | 21 |
| o3 / o4 | 0 | 3 |

- `longcat-2.5-free`（策略 `preferred_model_ids` 之一）**不在目录中**，属"不在目录"排除。
- `beam-free`、`iceman-contributor-free` 在目录中但 `preferred_model_ids` 未限定 Provider，
  无法触发优先排序（见第 3 节）。

## 7. 问题 7：能否确认"可进入路由"

- **目录可见且策略合格**：43 个模型已由本任务确认（含全部价格 / 上下文 / 输出 / 模态字段）。
- **真实请求调用成功**：**未测试，不能声称已确认**。本任务未做任何模型试推理、
  地区检查、账号权限探测或真实性验证。

## 8. 白名单纯函数检查（PR #30 `cli_model_id`）

对 5 个角色的全部 43 个候选逐一执行 `cli_model_id(model_id, authorized_ids)`
（`authorized_ids` = 该角色路由候选 ID 集合）：

- 通过率：**43/43 = 100%**（五角色各 43 项，全部 `PASS`）。
- 反例验证（确认该函数确实拒绝越权）：
  - 目录内付费模型 `opencode-go/gpt-5.6-luna` → 拒绝（不在当前角色授权集）；
  - 未限定 Provider 的裸 ID `longcat-2.5-free` → 拒绝（必须 provider-qualified）；
  - 空 ID → 拒绝。

## 9. 方法与命令记录

1. `git clone` 仓库到独立镜像；`git fetch origin +refs/pull/30/head`；
   检出 PR #30 HEAD `047b7f2422eed3b5f70ab3f78ecaaa4139461883` 到诊断分支。
2. `opencode --version`（现场记录 `opencode v2.2.6`）。
3. `opencode api --standalone GET /api/model?location[directory]=E:\Agent\WeChat`（cwd=真实项目根目录，退出码 0，2.3 s）。
4. 内存解析 → `load_model_policy(真实项目 config/opencode_models_policy.json)` →
   `rank_models(models, role, policy)` × 5 角色。
5. `cli_model_id()` 纯函数白名单检查（含反例）。
6. `select_vision_candidates()`（真实项目纯筛选入口，注册表读临时副本，不写真实注册表）。
7. 本报告仅提交脱敏 Markdown；原始响应与脱敏中间产物保存在临时 scratch 目录，未进入仓库。

## 10. 限制说明

- 单次采样：目录为现场快照，Provider 侧可能随时变化。
- 免费判定按 API 显式价格字段，"0 价"不等于"无限量或长期可用"。
- `rank_models()` 排序质量受 `preferred_model_ids` 未限定 Provider 的影响（见第 3 节）。
- Vision 一节为"无法产出候选 + 原因"，未自行重写替代逻辑。
- 本报告不得用于宣称模型推理质量或生产调用成功。

## 11. 未修改确认

- 原工作区 `E:\Agent\WeChat`：未 checkout / switch / reset / stash / clean，
  未修改任何产品代码、测试、BAT、配置、Agent Prompt、Provider 登录状态或项目文件。
- 诊断在独立临时镜像 + 临时 harness 中进行，Git 操作只发生在镜像内。
