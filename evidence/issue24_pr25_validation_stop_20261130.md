# Issue #24 / PR25 精确 HEAD 验收结果：专项测试失败，停止（2026-11-30）

- repo：`Tuzhidingdong/WeChat_control`；产品分支 `fix/issue-24-test-syntax-and-validation-20261130`；PR #25（Draft，未合并）
- 精确 HEAD：`d4adde129e8cf0f67967485cf903cea9402f9dd6`（clone 后 checkout `--detach`，`git rev-parse HEAD` 一致，`git status --short` 为空）
- 隔离目录：`E:\Agent\WeChat_issue24_validation_20261130`（新建，未覆盖）；原工作区 `E:\Agent\WeChat` 77 项未提交改动全程未动
- 结论：`compileall` 与 `test_figure_caption_ownership_integration.py` 通过，但 `test_figure_caption_contract.py` 有 1 个失败。按“编译和两个专项测试都通过才进入 BAT”的门禁，未运行 Research BAT。

## 1. 验证命令与退出码
| 命令 | 退出码 | 结果 |
|---|---:|---|
| `python --version` | 0 | Python 3.12.4 |
| `python -m compileall -q scripts tests` | 0 | 通过 |
| `python -m unittest discover -s tests -p "test_figure_caption_contract.py" -v` | **1** | Ran 19 tests，**FAILED (failures=1)** |
| `python -m unittest discover -s tests -p "test_figure_caption_ownership_integration.py" -v` | 0 | 通过 |
| `python -m unittest discover -s tests -v`（附加，非阻断） | 1 | 全量套件有无关替身失败，如 `TransientFallbackClient.start_worker() got an unexpected keyword argument 'session_id'`；按要求仅记录，不作为阻断依据 |

## 2. 专项失败详情（精确 traceback）
`test_figure_caption_contract.TestFigureCaptionContract.test_assembly_requires_hash_bound_completed_reviewer_report_and_caption_shards`

```
ValueError: The Translation Reviewer shard hashes do not match the manifest's PASS provenance.

During handling of the above exception, another exception occurred:
Traceback (most recent call last):
  File "...tests\test_figure_caption_contract.py", line 215, in
      test_assembly_requires_hash_bound_completed_reviewer_report_and_caption_shards
    with self.assertRaisesRegex(ValueError, "both source and translated caption shards"):
AssertionError: "both source and translated caption shards" does not match
    "The Translation Reviewer shard hashes do not match the manifest's PASS provenance."
```

即测试断言期望的异常文案与产品代码实际抛出的文案不一致；该失败是图注专项测试本身的失败，未做任何断言/代码修改来“修绿”。

## 3. 停止项确认
- 未运行 `Run_WeChat_Drafts_Research.bat`（也未运行 Guoke/组合 BAT）；无 run_id / controller_run_id / 新 AppMsgId
- 未登录/操作公众号；未创建/修改/删除/发布草稿；未触碰历史 AppMsgId `100001054`
- 未修改产品代码/测试/断言/依赖/配置；未提交产品代码；未合并 PR、未改 base
- 原工作区 77 项改动与既有隔离目录未动；未输出 Cookie/token/密码/浏览器 profile 或个人数据
- PR #25 保持 Draft

## 4. 证据
- 原始验证日志：`evidence/logs/validation_raw.log`（本诊断分支）
- 本报告：`evidence/issue24_pr25_validation_stop_20261130.md`
- 需修复该专项失败后重新指派；本次不做本地修复。