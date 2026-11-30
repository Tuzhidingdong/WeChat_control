# Issue #24：Research BAT 运行前会话阻塞（2026-11-30）

- 产品：repo `Tuzhidingdong/WeChat_control`，PR #25（Draft，未合并），分支 `fix/issue-24-test-syntax-and-validation-20261130`，精确 HEAD `d4adde129e8cf0f67967485cf903cea9402f9dd6`
- 隔离目录：`E:\Agent\WeChat_issue24_validation_20261130`；原始工作区 `E:\Agent\WeChat` 保持 HEAD `4966166c...`、77 项未提交改动，未执行 checkout/reset/clean/stash/fetch 或其他 Git 写操作
- 结论：按最新评论覆盖“专项必须全绿”的限制后，进入 BAT 运行前安全核验；**所有发布/付费配置项均安全，但现有「成核生长」会话不可用（`SESSION_EXPIRED`、`token_present=False`、账号身份不匹配）**。按“无法复用现有会话就停止、不得重新登录/清 Cookie”的指示，未运行 BAT。

## 1. 代码来源核验
- 隔离 checkout HEAD 与固定 SHA 完全一致，`git status` 干净
- BAT 文件 SHA-256（原工作区与隔离副本一致）：`84AC0AC632FDB2C8E1A9335FBC019E5467351070988D7593FA8CD258E5B47AF4`
- PS1 文件 SHA-256（两侧一致）：`26E312C5AC668506D51095F8165BAB370EC5084C10EBD743F11CAD853FD7DF0C`
- Python 入口：`D:\Anaconda\python.exe` 3.12.4；Edge 158.0.4370.45（headless_persistent_profile）；OpenCode CLI 2.2.6；Playwright 1.64.1
- 运行模块来自隔离 checkout 的固定 HEAD，非旧安装副本/旧 PYTHONPATH

## 2. 测试（沿用上一诊断 commit，未重跑）
- `python -m compileall -q scripts tests` → exit 0
- `python -m unittest discover -s tests -p "test_figure_caption_ownership_integration.py" -v` → exit 0
- `python -m unittest discover -s tests -p "test_figure_caption_contract.py" -v` → exit 1（19 tests 中 1 个断言文案/顺序不一致，按最新评论明确不阻断 BAT）
- 未修改任何测试断言或产品代码

## 3. 发布安全配置（全部安全）
`account=research_subscription`、显示名「成核生长」；`publication_enabled=false`、`paid_fallback_enabled=false`、`allow_api_publish=false`、`allow_api_mass_send=false`、`allow_scheduled_publish=false`、`require_manual_approval=true`。

## 4. 运行前 preflight（阻塞项）
命令：`powershell.exe ... -File scripts\Run_WeChat_Drafts.ps1 -Mode preflight -Account research_subscription` → exit 0，但账号会话检查结论为失败：
- `wechat_sessions={"research_subscription":"SESSION_EXPIRED"}`
- `accounts.research_subscription.preflight_status=SESSION_EXPIRED`、`preflight_ok=false`
- `profile_check={"account_identity":"mismatched","account_selector_matched":null,"authenticated":false,"profile_available":true,"token_present":false}`
- `preflight_error`：`RuntimeError: SESSION_EXPIRED: WeChat session cannot be used for the configured account (reason=account_name_selector_not_found, token_present=False). No QR code was captured, no headed login window was opened, and the controller did not clear, recreate, or replace the persistent Profile or deliberately alter its authentication data.`

复用方式：仅只读复制原工作区 `data/browser-profiles/research_subscription` 到隔离目录；未重新登录、未清 Cookie/Local Storage、未新建 profile。

## 5. 停止与边界
- 未运行 Research BAT（也未运行 Guoke/组合 BAT）；无 run_id / controller_run_id / 新 AppMsgId
- 未登录公众号、未创建/修改/删除/发布草稿；未触碰历史 AppMsgId `100001054`
- 未修改源码/测试/断言/BAT/配置/依赖；未提交产品代码；未合并 PR、未改 base
- 未上传 Cookie/token/密码/浏览器 profile 或个人数据；preflight JSON 仅含状态字段

## 6. 后续条件
需先恢复/提供可用的「成核生长」已登录会话（由用户侧处理），再重新指派；本次不做任何登录或浏览器状态修复。