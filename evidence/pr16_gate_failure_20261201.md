# PR16 固定版本门禁失败证据（2026-12-01）

- Checkout：`E:\Agent\WeChat_pr16_caption_contract_20261201`
- 固定 HEAD：`aaccac269ca8e122f0ac0d4ff38f4ae6cfa4756e`（PR16 分支当前 head 为 `3339f389…`，已按要求 checkout 固定 SHA）
- 账号：`guoke_lowcarbon`；Run ID / Controller Run ID：无（未启动 BAT）
- 结论：静态/定向测试门禁失败，按任务规定停止；未运行 BAT、未登录/操作公众号、未创建草稿、未运行离线生产回放。

## 命令与结果

| 命令 | 退出码 | 结果 |
|---|---:|---|
| `python -m compileall -q scripts\worker_orchestrator.py scripts\figure_caption_contract.py` | 0 | 通过 |
| `pytest -q tests\test_figure_caption_contract.py` | 2 | collection error：`ModuleNotFoundError: No module named 'scripts.figure_caption_contract'` |
| `pytest -q tests\test_article_body_extraction.py` | 0 | 1 passed |
| `pytest -q tests\test_native_collection_assigner.py` | 2 | collection error：`ModuleNotFoundError: No module named 'scripts.delivery_safety'` |
| `pytest -q tests\test_native_collection_direct_click.py` | 2 | collection error：`ImportError: cannot import name 'native_collection_assigner' from 'scripts'` |
| `pytest -q tests\test_collection_preflight_and_tail_link.py` | 0 | 4 passed |

裸 `pytest` 使用 `D:\Anaconda\Scripts\pytest.exe`，`python -m pytest` 使用 `D:\Anaconda\python.exe`；两者 sys.path 行为不同。为确认是否为环境问题，用 `python -m pytest` 重跑三个失败文件：

| 命令（python -m pytest） | 退出码 | 结果 |
|---|---:|---|
| `python -m pytest -q tests\test_figure_caption_contract.py` | 1 | 1 failed, 7 passed |
| `python -m pytest -q tests\test_native_collection_assigner.py` | 1 | 1 failed, 11 passed, 5 subtests passed |
| `python -m pytest -q tests\test_native_collection_direct_click.py` | 0 | 3 passed |

## 失败 1：figure caption contract

`tests/test_figure_caption_contract.py::test_validates_complete_per_figure_chinese_caption_and_panel_inventory`

```
def test_validates_complete_per_figure_chinese_caption_and_panel_inventory():
    captions = validate_figure_caption_translation(SOURCE, TRANSLATED, FIGURES)
    assert set(captions) == {1, 2}
>   assert len(captions[2]) > 100
E   AssertionError: assert 86 > 100
tests\test_figure_caption_contract.py:38: AssertionError
```

测试夹具中 FIGURE_ID 2 的译文长度为 86，断言要求 >100；在固定 SHA 上不一致。

## 失败 2：native collection selector/fail-fast

`tests/test_native_collection_assigner.py::NativeCollectionAssignerTests::test_dropdown_selects_only_the_exact_option_and_confirms_it`

```
E   TypeError: ...Page.wait_for_function() missing 1 required positional argument: 'args'
scripts\native_collection_assigner.py:235
```

产品代码用 Playwright 的 `arg=` 关键字调用 `page.wait_for_function(...)`，测试替身要求位置参数 `args`；固定 SHA 上测试替身与调用签名不匹配。

## 已确认的文件存在性（排除缺文件误判）

- `scripts/figure_caption_contract.py`：10,673 bytes，`git ls-tree HEAD` 存在；`python -c "import scripts.figure_caption_contract"` 成功。
- `scripts/delivery_safety.py`：13,653 bytes，`git ls-tree HEAD` 存在。
- `scripts/__init__.py`：存在（空文件）。
- 因此裸 pytest 的 collection error 是解释器/ sys.path 差异，不是文件缺失；但即使用 `python -m pytest`，仍有上述两处真实失败。

## 边界

未修改任何产品源码/测试/Prompt/BAT/配置/依赖；未提交产品代码；未触碰原工作区 `E:\Agent\WeChat` 与 PR15 隔离目录（仅只读复制运行时配置与 Guoke profile 到新隔离目录，均 gitignored）；未运行 BAT/Worker/模型；未登录公众号、未创建/修改/删除草稿、未发布；未输出 token/Cookie/账号配置/浏览器 profile 或个人数据。