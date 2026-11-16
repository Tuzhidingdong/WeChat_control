# WeChat_control 2026-11-16 翻译恢复与故障诊断包

- **生成时间**：2026-11-16T12:28:30+08:00
- **基线分支 / HEAD**：feat/standalone-opencode-cli-launcher-20261113 (953f84d6bcf0a7fbd1f9cc42f309c313e251fbc7)
- **诊断分支**：diagnostics/translation-recovery-20261116
- **运行环境**：Python 3.12.4 (D:\Anaconda\python.exe), OpenCode CLI v2.2.6 (opencode-go, wechat-worker), Playwright 1.64.1, Edge 156.0.4314.58
- **模型路由策略**：paid_fallback = false（仅使用免费模型池：iceman-contributor-free, beam-free, longcat-2.5-free）
- **实际 Token 统计（来自 latest_error.txt）**：总调用 6 次（成功 1，失败/重调度 5），input=35954, output=10501, reasoning=26601, cache_read=12416, estimated_cost_usd=0.0000 USD

## 仍未终结 Job 核实状态（cli-053bc69d7ace49e28808bcb88674d451）
- **Job ID**：cli-053bc69d7ace49e28808bcb88674d451
- **Session ID**：ses_e1d7c664dffeDCyi43wWRTNSwk
- **Model**：longcat-2.5-free
- **持久化状态**：chunks_manifest.json 中为 outcome_unknown；worker_jobs.jsonl 中为 remote_job_state=running（记录于 2026-11-16T12:01:53.412998+08:00）。
- **Session List 核实**：opencode session list 显示 ses_e1d7c664dffeDCyi43wWRTNSwk 最后更新于 2026/11/16 12:03:03（仅作时间戳参考，不直接等同于 Job 已通过校验完成）。
- **Artifact Receipt**：无（receipt_path: null）。

## 目录结构与文件清单（含 SHA256）

| 相对路径 | 大小 (Bytes) | SHA256 |
|---|---:|---|
| chunks/guoke_lowcarbon_body_0001_5df4e8d362/chunks_manifest.json | 6330 | 9a0d2f9464fcbc31d9552cf57a385c12691ac6b48eb7bb65f648f9d5b0176be7 |
| chunks/guoke_lowcarbon_body_0001_5df4e8d362/diagnostics/attempt_01_initial_iceman-contributor-free.validation.json | 10030 | ab99306cff96f19420dc1dbc6689f346231b844582f41b3f7b0d90f344f020f7 |
| chunks/guoke_lowcarbon_body_0001_5df4e8d362/diagnostics/attempt_01_initial_iceman-contributor-free.zh.md | 6982 | 69f0806f207b32fb3c0db6d92a572491ef52d2a630e404227adb86f136749967 |
| chunks/guoke_lowcarbon_body_0001_5df4e8d362/diagnostics/attempt_02_initial_beam-free.validation.json | 12524 | 0476220701d4248993ab82839d6cae0e6b2616561a3e4ff5a371e0d430bf4ba4 |
| chunks/guoke_lowcarbon_body_0001_5df4e8d362/diagnostics/attempt_02_initial_beam-free.zh.md | 6600 | b35e40e5e71e60672e363b2b91288c61e3e54edf5c4ff24b2fb4383491aea09f |
| chunks/guoke_lowcarbon_body_0001_5df4e8d362/diagnostics/attempt_03_initial_longcat-2.5-free.validation.json | 12659 | b71b2c74a8b316152dcc6b19d325026334f5bcfc5a95b50fc010ec30c867242a |
| chunks/guoke_lowcarbon_body_0001_5df4e8d362/diagnostics/attempt_03_initial_longcat-2.5-free.zh.md | 6501 | 6f86a5f060bd6de5c1e448d1de3be065d2c93805c72efd714bf74f343a3eb5af |
| chunks/guoke_lowcarbon_body_0001_5df4e8d362/diagnostics/attempt_04_initial_iceman-contributor-free.validation.json | 12024 | e1da6831f3f9c5755b7ef985ee02fed25ffc0276278204353929a323c9a6220d |
| chunks/guoke_lowcarbon_body_0001_5df4e8d362/diagnostics/attempt_04_initial_iceman-contributor-free.zh.md | 6872 | 780a199739c5faa9d07848fbbf71fa0a2691539ef2b4939554c984f1102bf97a |
| chunks/guoke_lowcarbon_body_0001_5df4e8d362/diagnostics/source_chunk.txt | 7866 | 5df4e8d362a1c335586c038abb0f78dc2f315686f755478fa36a123e9d0e80e7 |
| chunks/guoke_lowcarbon_body_0001_5df4e8d362/sections/body_0001_5df4e8d362.zh.md.repair_base.ac155bbf63f6.zh.md | 6872 | 780a199739c5faa9d07848fbbf71fa0a2691539ef2b4939554c984f1102bf97a |
| chunks/guoke_lowcarbon_body_0001_5df4e8d362/translation_manifest.json | 629 | 9c36f7e448101bdff9cf7ffcc4c69b4fda6030590808d5318e9b1da94d16ad00 |
| chunks/research_subscription_body_0002_2af61a0a1a/chunks_manifest.json | 2556 | bee9af8307f8bf601137fcf06a916aa6cbee4000582b4db4b00014363fddd244 |
| chunks/research_subscription_body_0002_2af61a0a1a/diagnostics/attempt_01_initial_beam-free.validation.json | 7072 | 43f33492666267b409e10ff0c8ea123b80fcd5694a73e6f0565e58c24448403e |
| chunks/research_subscription_body_0002_2af61a0a1a/diagnostics/attempt_01_initial_beam-free.zh.md | 6122 | b690be70ca3b257b2f3640199fd644279a75279d384d2ce7eab4682a77132743 |
| chunks/research_subscription_body_0002_2af61a0a1a/diagnostics/attempt_01_initial_iceman-contributor-free.validation.json | 9717 | b9305367270e86d4a739fda3b6066ef6a2e9ee9122ff4672ca3493756a98727d |
| chunks/research_subscription_body_0002_2af61a0a1a/diagnostics/attempt_01_initial_iceman-contributor-free.zh.md | 6767 | 1ff26d354df4cd0fbfeaf0a251008b5798dfe17e2d2ece2433f869be56ee5fc2 |
| chunks/research_subscription_body_0002_2af61a0a1a/diagnostics/attempt_02_initial_beam-free.validation.json | 2888 | 233194d1cfd583a9a731f908cf9817a3723f114a28bfa535c361a115c643b899 |
| chunks/research_subscription_body_0002_2af61a0a1a/diagnostics/attempt_02_initial_beam-free.zh.md | 6141 | 4e91dd55215b6e112ace21b6a83c35943b56748eece973545925f5f27206f040 |
| chunks/research_subscription_body_0002_2af61a0a1a/diagnostics/attempt_02_initial_longcat-2.5-free.validation.json | 3739 | f5cd845fd89b05deff3676b0632ad618daac60273bf23e48fe5b0d096ed8b127 |
| chunks/research_subscription_body_0002_2af61a0a1a/diagnostics/attempt_02_initial_longcat-2.5-free.zh.md | 6032 | 60afb24f112372895921cac786df185cfbd12030d4449f25768a79d65593206b |
| chunks/research_subscription_body_0002_2af61a0a1a/diagnostics/attempt_03_initial_iceman-contributor-free.validation.json | 5446 | e301de364d5deb34a178aba24adce51c789737f9ff196f1b285d8722fdffa2e7 |
| chunks/research_subscription_body_0002_2af61a0a1a/diagnostics/attempt_03_initial_iceman-contributor-free.zh.md | 5554 | eb7cfd78e24e60e7b52ed7f45b864085cd23ff5668091802d8c5a1861ab991f8 |
| chunks/research_subscription_body_0002_2af61a0a1a/diagnostics/attempt_03_initial_longcat-2.5-free.validation.json | 9322 | 2fe8c914c7bc4c64d463e878e62b24e0688759c18cf4cb3e5a00039c5c2ae9f0 |
| chunks/research_subscription_body_0002_2af61a0a1a/diagnostics/attempt_03_initial_longcat-2.5-free.zh.md | 5928 | 6c242a6a204c26d6767c3d2c8f13f5ad329a2b282ae5aa3980d55e321baa1854 |
| chunks/research_subscription_body_0002_2af61a0a1a/diagnostics/attempt_04_initial_iceman-contributor-free.validation.json | 4285 | 11cf2f4504f8f11208823270745af8ab0be0ccd0b1484c7db8f2bcab224173bb |
| chunks/research_subscription_body_0002_2af61a0a1a/diagnostics/attempt_04_initial_iceman-contributor-free.zh.md | 6698 | 2aa53822f17d685e18cb4ed39da8b452551e8986212a5c56154eb6d74d83589a |
| chunks/research_subscription_body_0002_2af61a0a1a/diagnostics/attempt_04_repair_iceman-contributor-free.validation.json | 5799 | 232b918f08388835c3befd1719523d1a22478c90649699c2ea13c67ebb447e47 |
| chunks/research_subscription_body_0002_2af61a0a1a/diagnostics/attempt_04_repair_iceman-contributor-free.zh.md | 6256 | 6fe7459baff546d3c13d976da34b03ee4c19807cd9195f545a79c82844849db6 |
| chunks/research_subscription_body_0002_2af61a0a1a/diagnostics/attempt_05_initial_beam-free.validation.json | 8711 | c64c23a1cb763b330daf4e3765a980a8a5f8f21c1dae0e80e1b367fbf5db241f |
| chunks/research_subscription_body_0002_2af61a0a1a/diagnostics/attempt_05_initial_beam-free.zh.md | 6252 | 28506a91a8e8410f77e9864264e43cc126eafa94759c6908b83173b64dbfcd8d |
| chunks/research_subscription_body_0002_2af61a0a1a/diagnostics/attempt_05_repair_iceman-contributor-free.validation.json | 4650 | c3424bdff1db5d71ec057e7bac9ebf9c669e22255e3c0506b7ea9f1f99788bd5 |
| chunks/research_subscription_body_0002_2af61a0a1a/diagnostics/attempt_05_repair_iceman-contributor-free.zh.md | 5983 | 7fd5b7fe25dfc5248579df9957509945ac5a0d813299a3f57fc24b0c75491cc6 |
| chunks/research_subscription_body_0002_2af61a0a1a/diagnostics/attempt_06_repair_beam-free.validation.json | 5837 | 39b507f466f4bd99bafd6891be9f83b4705a1637296b0c49da8673a5901d4c08 |
| chunks/research_subscription_body_0002_2af61a0a1a/diagnostics/attempt_06_repair_beam-free.zh.md | 6000 | 005303195b8d0685c536f5819060e44bf2bdaa1a1cd113f499218a242b3693dd |
| chunks/research_subscription_body_0002_2af61a0a1a/diagnostics/source_chunk.txt | 8246 | 2af61a0a1a9cd9667dbd49e5a79d6d5d273c5482621cf4906444ac3ad8645c78 |
| chunks/research_subscription_body_0002_2af61a0a1a/sections/body_0002_2af61a0a1a.zh.md.repair_base.d6d69bcd24d4.zh.md | 6698 | 2aa53822f17d685e18cb4ed39da8b452551e8986212a5c56154eb6d74d83589a |
| chunks/research_subscription_body_0002_2af61a0a1a/sections/body_0002_2af61a0a1a.zh.md.repair_base.f277b58a7e1c.zh.md | 6252 | 28506a91a8e8410f77e9864264e43cc126eafa94759c6908b83173b64dbfcd8d |
| chunks/research_subscription_body_0002_2af61a0a1a/sections/body_0002_2af61a0a1a.zh.md.repair_base.f68e733b3d21.zh.md | 5554 | eb7cfd78e24e60e7b52ed7f45b864085cd23ff5668091802d8c5a1861ab991f8 |
| chunks/research_subscription_body_0002_2af61a0a1a/translation_manifest.json | 625 | 343abacae3fcee100a900e3a93d36b6ba8a930e31fe6b687d04068cb95edea7e |
| code_snapshot/git_diffs/config__topics_taxonomy.json.diff | 31861 | 07cceb47643be01b66186160b0f9d61dc85e841de84b81734ec125ce8238e440 |
| code_snapshot/git_diffs/Run_WeChat_Drafts.bat.diff | 328 | 2a2a6bb98a4420cf9301b1d45e9ecdc0270ee093aa0fb7e20657b49c2d40bcc4 |
| code_snapshot/git_diffs/scripts__literature_harvester.py.diff | 6709 | ace57a40afe11f9add9a48d73926ab8c5cf8da4544831af16f9bd014a6d00ecb |
| code_snapshot/git_diffs/scripts__native_collection_assigner.py.diff | 6092 | 3b30f7743766b40e1d5ca2b105051dab7beaa064d40937d5fd60508d41f6d41f |
| code_snapshot/git_diffs/scripts__run_autonomous.py.diff | 6300 | 05b49024bf30d0c87e8489ae0a02e6ef0876b974348b6f7c33fa5cea0dd6fe30 |
| code_snapshot/git_diffs/scripts__windows_launcher.py.diff | 2159 | 049f80d52fcfb5103a0ba4c790232c4aeb6f050bba6646daaea41faf8af24a0e |
| code_snapshot/Run_WeChat_Drafts.bat | 2104 | d72afcad7276ce84a8503a20437184f07fa79be8913310e16d224ae3fe3ec66c |
| code_snapshot/scripts/literature_harvester.py | 43981 | 906ae5e1e61fa3001a0b0d1e5850968b7186737bb29a4e54869fa5b8fa0d2568 |
| code_snapshot/scripts/native_collection_assigner.py | 38938 | 8816cc45d6d915f89fcaa2dea53057dd2e1b39e3c8e9a901a81bb20879357513 |
| code_snapshot/scripts/opencode_cli_runner.py | 60564 | 56351728786e253379940ef3d535f37b903f59c3f78e4655dd512e200787eb66 |
| code_snapshot/scripts/opencode_model_catalog.py | 5899 | 81ea56483a6a02e06b40e24602eeb0197b60345974d8cc56ac1031dcd702a302 |
| code_snapshot/scripts/opencode_model_router.py | 9955 | 7909a9dfb28b8286829a2660d943b9968c3361d7c8c64f94b9eeb360391794c7 |
| code_snapshot/scripts/opencode_usage.py | 1189 | aa5b4ec2446f1282e44a15345e35ba300b54190777e6edc981528001e5322617 |
| code_snapshot/scripts/pipeline_resume.py | 20315 | da07e66d3c29bfdfce08fcf2fb350cffb49b7f8169f6ddb2555f8c098fa5a11d |
| code_snapshot/scripts/run_autonomous.py | 85495 | 2582cfa5743b4ffc571ef06ac2da4b755d3cc188c3d794c784fcbeb122fc3599 |
| code_snapshot/scripts/run_daily_draft.py | 69965 | 48812f1723aa27a87d4a0b05f7f7f2cc671c8c5651d4acb8fb088cc53d648fcb |
| code_snapshot/scripts/Run_WeChat_Drafts.ps1 | 5060 | c9623af20b2f1e1f3544feb8041579f96cb0dcd96128a09257594258a4943e1f |
| code_snapshot/scripts/translation_validator.py | 33283 | cbc1b19142cf495cae9615c17bcf7f6713170eff9d1281abc235c7f4dbfa5675 |
| code_snapshot/scripts/windows_launcher.py | 33976 | 81f12dc37d5fd9ddd4fba8787badc8c84ea255ed258683ba0a9156653414c3ef |
| code_snapshot/scripts/worker_artifacts.py | 7807 | 8f98f78ae944dbf6f9c864cbe71e9fbfd6925a3236a08dd3512ebd3908496355 |
| code_snapshot/scripts/worker_orchestrator.py | 219607 | 23c7a454a18c3d37c98c710d31716616b78bdc5793f23bc71b9e441d52667d30 |
| context_sync_20261116.md | 12810 | c70155c5131c0838537b3e93f8ba402197cd751516d254c9d4ddbe243ebc6307 |
| controller_and_pipeline/controller/controller_manifest.json | 23295 | efcf9cb461e7f2a4c299b850afa5ab0104718412b5b9349706f70dcd4e9df004 |
| controller_and_pipeline/controller/events.jsonl | 13859 | 08060fa9524045c1620207b81b1e79259b2d1ab81efd05b6a00b967d3cf143fd |
| controller_and_pipeline/controller/final_report.json | 5658 | 7f2da4d8f523de77fdcf6c796d5db2ceb0263b819e0721d7108d9c8d1134fec0 |
| controller_and_pipeline/controller/worker_jobs.jsonl | 417 | 3f6d554a534eb59e3d4e189ef7263e735dc14327f0901a9672c0b80997f72c4c |
| controller_and_pipeline/guoke_lowcarbon/execution_events.jsonl | 8947 | 4eaef58224625bdcde12d231bb13fe0d76ea2a2a4b85cfbeaa22de241653cf11 |
| controller_and_pipeline/guoke_lowcarbon/pdf_extraction_manifest.json | 841 | b02cbbd307862c0f4dfd846a043cd9987bcdbb49b2eb781ec80538bbe711583d |
| controller_and_pipeline/guoke_lowcarbon/run_manifest.json | 377 | 619d2ee41e1e2104fe0135b96ff58de3d4a7fdf4c678f94464df8863b418dfd1 |
| controller_and_pipeline/guoke_lowcarbon/run_state.json | 9005 | c03a960b61f6069a6c5325d7612279fa3b9f35c672cb6b12b0104b911e8d3b27 |
| controller_and_pipeline/latest_error.txt | 7297 | 97463e343e00f050bbfdbb607753f64fc7b64fb89c9c310e20281038ae377331 |
| controller_and_pipeline/launcher_20261116T114152-20248.log | 35812 | ef630216e6ea49973fa512fa32e478ee8a41b9e6f99adff981ddd6b78c375863 |
| controller_and_pipeline/research_subscription/execution_events.jsonl | 8284 | 95f4eeb75a41b63c33a55a03b3285118bf957b0656409dae9639a4956c4b2fbd |
| controller_and_pipeline/research_subscription/pdf_extraction_manifest.json | 833 | f5fd0d281501f6a9b94da20d27272ef4d1e4aef313846f774ca91d31c8223327 |
| controller_and_pipeline/research_subscription/run_manifest.json | 383 | 5339203b910723a7dd3d87f318a16418de361a5829ff186e75aff6af9773450f |
| controller_and_pipeline/research_subscription/run_state.json | 8284 | 7f8d20f156f90c7c72d4094b3b831470f18020dca201f5e92d4083bf202856fa |
| pdf_evidence/adma_75543/page_2.png | 527448 | eaedecb6020f911991c20d70a62ee901842ce20db775b98ff86ae6bfee3a11e2 |
| pdf_evidence/adma_75543/page_2_text.txt | 7482 | caab368f104cba0667dc1594bccafd7249c149a75969adc2fa2996d958db5407 |
| pdf_evidence/adma_75543/page_3.png | 603134 | 5c83e0ef75560612631ac77e99efa2939bf6b941b282ef95786af7e562ff01b6 |
| pdf_evidence/adma_75543/page_3_text.txt | 4142 | c1837c31706447549a4d4a939316e2abe583f11668aff1e89e2e72e2839e2b16 |
| runtime_call_chain.md | 6800 | 4cc3983dc9cbb0a9f23b76566b9355f36d7b0de56dd6cd89367bdadcfa1e34c0 |
