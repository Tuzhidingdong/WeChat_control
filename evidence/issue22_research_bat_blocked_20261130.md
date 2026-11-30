# Issue #22 成核生长 BAT 受控实测：测试门禁失败，停止（2026-11-30）

- 被测产品：repo `Tuzhidingdong/WeChat_control`，分支 `fix/issue-22-caption-assembly-boundary-20261130`，精确 HEAD `dc2e62952406c891361f3e3afc0921a478fada0d`（`git rev-parse HEAD` 完全一致，工作树干净）
- 隔离目录：`E:\Agent\WeChat_issue22_research_20261130`（原工作区 `E:\Agent\WeChat` 为 77 项未提交改动，未 reset/clean/覆盖，仅只读复制运行时配置与 research_subscription 浏览器 profile）
- 结论：第 3 节基础验证失败，**未运行 `Run_WeChat_Drafts_Research.bat`**，未登录/操作微信，未创建草稿，未改任何源码/测试/配置。

## 1. 环境与配置核验（脱敏）
- OS/Python：Windows，Python 3.12.4；remote `https://github.com/Tuzhidingdong/WeChat_control.git`
- 账号配置：`display_name=成核生长`，`allow_api_publish=false`、`allow_api_mass_send=false`、`allow_scheduled_publish=false`、`require_manual_approval=true`、`paid_fallback_enabled=false`；`publication_enabled` 预期由 preflight 输出为 false（未启动，因更早的门禁失败）

## 2. 测试命令与结果
| 命令 | 退出码 | 结果 |
|---|---:|---|
| `python --version` | 0 | Python 3.12.4 |
| `python -m compileall -q scripts tests` | **1** | `*** Error compiling 'tests\test_review_repair_loop.py'...` `SyntaxError: unexpected character after line continuation character`（line 460） |
| `python -m unittest tests.test_figure_caption_contract tests.test_figure_caption_ownership_integration -v` | **1** | 2 errors：`ModuleNotFoundError: No module named 'tests.test_figure_caption_contract'` / `...ownership_integration`；`Ran 2 tests`，`FAILED (errors=2)` |
| `python -m unittest discover -s tests -v` | **1** | 完整套件执行但失败；示例：`TypeError: ...TransientFallbackClient.start_worker() got an unexpected keyword argument 'session_id'`（test_worker_cache_safety 相关），另有大量节流/模拟运行输出 |

原始输出：`evidence/logs/python_tests_raw.log`。

## 3. 失败机制
- `tests/test_review_repair_loop.py:460-462` 在 `with patch.object(...)` 连续行末使用 `\\`（字面的双反斜杠）作为续行，Python 解释为非法续行字符；该语法错误在产品固定 HEAD 上真实存在，未做任何修补。
- 两个专项测试文件**在仓库中存在**（`tests/test_figure_caption_contract.py` 17,393B、`tests/test_figure_caption_ownership_integration.py` 20,041B），但 `tests/` 目录无 `__init__.py`，因此以点分模块名 `python -m unittest tests.xxx` 无法导入；这是命令/包结构不匹配，不是文件缺失。未为绕过而添加 `__init__.py` 或改命令语义。
- 完整套件失败示例属于既有测试替身签名不匹配，按指示只列明、不改断言。

## 4. 停止与边界
- 未运行 Guoke BAT、Research BAT 或任何生产流程；无 Run ID / Controller Run ID / 新 AppMsgId
- 未登录公众号、未创建/修改/删除/发布草稿；未触碰历史 AppMsgId `100001054`
- 未修改源码/测试/Prompt/BAT/配置/依赖；未提交产品代码；未合并 PR、未改 base
- 原工作区 77 项本地改动与 PR15/PR16 隔离目录均未改动；未输出 Cookie/token/账号密码/浏览器 profile 或个人数据
- 按说明，PR #23 Actions run 46413280420 无 steps/log、unit-tests 跳过，未作为通过或失败证据

## 5. 后续条件
需修复 `tests/test_review_repair_loop.py` 的语法错误，并明确专项测试的正确运行方式（或补齐测试包结构）后，再重新指派成核生长 BAT 实测。本次不做任何本地修复。