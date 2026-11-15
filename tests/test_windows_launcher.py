from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import windows_launcher
from scripts.delivery_safety import DeliverySafetyError
from scripts.run_daily_draft import run_daily_pipeline

ROOT = Path(__file__).resolve().parents[1]


class WindowsBatAndLauncherTests(unittest.TestCase):
    def test_bat_entrypoints_default_to_skip_collections_and_preserve_window(self):
        run_bat = (ROOT / "Run_WeChat_Drafts.bat").read_text(encoding="utf-8")
        preflight_bat = (ROOT / "Preflight_WeChat_Drafts.bat").read_text(encoding="utf-8")

        self.assertIn('set "SKIPCOL=-SkipCollections"', run_bat)
        self.assertIn('set "SKIPCOL=-SkipCollections"', preflight_bat)
        self.assertIn('if /I "%~1"=="--scheduled" set "MODE=scheduled"', run_bat)
        self.assertIn('if /I "%~1"=="--with-collections" set "SKIPCOL="', run_bat)
        self.assertIn('if /I "%~1"=="--with-collections" set "SKIPCOL="', preflight_bat)
        self.assertIn('set "WECHAT_DRAFTS_CONFIRM=YES"', run_bat)
        self.assertIn("按任意键退出...", run_bat)
        self.assertIn("pause >nul", run_bat)
        self.assertIn("按任意键退出...", preflight_bat)
        self.assertIn("pause >nul", preflight_bat)
        self.assertIn("chcp 65001 >nul", run_bat)
        self.assertIn("chcp 65001 >nul", preflight_bat)

    def test_confirm_worker_dispatch_respects_env_and_prompt(self):
        with patch.dict(os.environ, {"WECHAT_DRAFTS_CONFIRM": "YES"}):
            self.assertTrue(windows_launcher._confirm_worker_dispatch())

        with patch.dict(os.environ, {"WECHAT_DRAFTS_CONFIRM": "PROMPT"}), \
             patch("builtins.input", return_value="NO"):
            self.assertFalse(windows_launcher._confirm_worker_dispatch())

    def test_completion_summary_displays_status_titles_appmsgids_readback_and_paths(self):
        with tempfile.TemporaryDirectory() as temp:
            run_dir = Path(temp) / "controller"
            (run_dir / "guoke_lowcarbon").mkdir(parents=True)
            (run_dir / "research_subscription").mkdir(parents=True)
            (run_dir / "guoke_lowcarbon" / "delivery_result.json").write_text(json.dumps({
                "appmsgid": 100000461,
                "articles_count": 4,
                "delivery_state": "DRAFT_CREATED_COLLECTION_SKIPPED",
                "collection_state": "COLLECTION_SKIPPED",
                "draft_readback_verification": {
                    "verified": True,
                    "matched_title_count": 4,
                    "expected_titles": ["G1", "G2", "G3", "G4"],
                    "screenshot": "shot_g.png",
                },
            }, ensure_ascii=False), encoding="utf-8")

            manifest = {
                "controller_run_id": "20261114T012524-57586b79",
                "status": "COMPLETED",
                "accounts": {
                    "guoke_lowcarbon": {
                        "label": "国科低碳视界",
                        "status": "COMPLETED",
                        "result": {
                            "appmsgid": 100000461,
                            "delivery_state": "DRAFT_CREATED_COLLECTION_SKIPPED",
                            "collection_state": "COLLECTION_SKIPPED",
                        },
                    },
                    "research_subscription": {
                        "label": "成核生长",
                        "status": "COMPLETED",
                        "result": {
                            "appmsgid": 100000482,
                            "articles_count": 4,
                            "titles": ["R1", "R2", "R3", "R4"],
                            "delivery_state": "DRAFT_CREATED_COLLECTION_SKIPPED",
                            "collection_state": "COLLECTION_SKIPPED",
                            "draft_readback_verified": True,
                            "matched_title_count": 4,
                            "screenshot": "shot_r.png",
                        },
                    },
                },
            }

            summary = windows_launcher.format_completion_summary(
                manifest=manifest,
                run_dir=run_dir,
                log_path=Path(temp) / "launcher.log",
                preflight_path=Path(temp) / "preflight_last.json",
                mode="manual",
                skip_collections=True,
            )

            self.assertIn("总体状态: COMPLETED", summary)
            self.assertIn("100000461", summary)
            self.assertIn("100000482", summary)
            self.assertIn("G1", summary)
            self.assertIn("R4", summary)
            self.assertIn("通过 (verified=True), 匹配标题=4/4", summary)
            self.assertIn("final_report.json", summary)

    def test_failure_summary_displays_failed_stage_error_logs_and_exit_code(self):
        summary = windows_launcher.format_failure_summary(
            manifest={
                "status": "NEEDS_RECOVERY",
                "accounts": {
                    "guoke_lowcarbon": {
                        "label": "国科低碳视界",
                        "status": "RECOVERY_REQUIRED",
                        "failed_stage": "阶段 6/8：文章审核与排版",
                        "error": "RuntimeError: AUDIT_STATUS FAIL",
                    }
                },
            },
            preflight={},
            run_dir=Path("data/autonomous_runs/2026-11-14/run-x"),
            log_path=Path("logs/launcher/test.log"),
            error_path=Path("logs/launcher/latest_error.txt"),
            preflight_path=Path("data/autonomous_runs/preflight_last.json"),
            exit_code=2,
            launch_error=None,
        )

        self.assertIn("失败阶段: 阶段 6/8：文章审核与排版", summary)
        self.assertIn("AUDIT_STATUS FAIL", summary)
        self.assertIn("退出码: 2", summary)
        self.assertIn("latest_error.txt", summary)
        self.assertIn("test.log", summary)

    def test_daily_pipeline_blocks_update_appmsgid_without_allow_flag(self):
        with self.assertRaisesRegex(DeliverySafetyError, "sub=update"):
            run_daily_pipeline(
                account_name="guoke_lowcarbon",
                use_workers=True,
                update_appmsgid="100000461",
                skip_collections=True,
            )

    def test_summaries_include_controller_run_id_usage_and_recovery_stats(self):
        summary = windows_launcher.format_failure_summary(
            manifest={
                "controller_run_id": "20261114T130559-5c6b314d",
                "status": "NEEDS_RECOVERY",
                "accounts": {},
                "worker_usage_summary": {
                    "total_calls": 4,
                    "completed_calls": 2,
                    "failed_or_recovered_calls": 2,
                    "total_input_tokens": 12000,
                    "total_output_tokens": 3000,
                    "total_reasoning_tokens": 500,
                    "total_estimated_cost_usd": 0.0,
                    "by_role_model": [{
                        "role": "translator",
                        "model_id": "iceman-contributor-free",
                        "calls": 4,
                        "completed": 2,
                        "input_tokens": 12000,
                        "output_tokens": 3000,
                        "duration_seconds": 85.4,
                    }],
                },
                "recovery_summary": {
                    "total_recoveries": 2,
                    "translation_recoveries": 2,
                    "writer_recoveries": 0,
                    "reviewer_recoveries": 0,
                    "chunk_events": [{
                        "chunk_id": "body_0004_76fcea1901",
                        "asset_name": "body",
                        "state": "failed",
                        "model_id": None,
                        "recovery_count": 2,
                        "diagnostic_dir": "E:\\diag\\body_0004",
                    }],
                },
            },
            preflight={},
            run_dir=None,
            log_path=Path("logs/launcher/test.log"),
            error_path=Path("logs/launcher/latest_error.txt"),
            preflight_path=Path("data/autonomous_runs/preflight_last.json"),
            exit_code=2,
            launch_error=None,
        )
        self.assertIn("Controller Run ID: 20261114T130559-5c6b314d", summary)
        self.assertIn("Worker 模型与用量: 总调用=4 次", summary)
        self.assertIn("自动恢复统计: 合计=2 次", summary)
        self.assertIn("body_0004_76fcea1901", summary)

    def test_real_cmd_bat_execution_preserves_window_on_manual_success_and_failure_and_skips_pause_in_scheduled(self):
        import shutil
        import subprocess

        if os.name != "nt":
            self.skipTest("Windows cmd.exe BAT test runs on Windows only")

        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            scripts_dir = tmp / "scripts"
            scripts_dir.mkdir(parents=True)
            shutil.copy2(ROOT / "Run_WeChat_Drafts.bat", tmp / "Run_WeChat_Drafts.bat")
            shutil.copy2(ROOT / "Preflight_WeChat_Drafts.bat", tmp / "Preflight_WeChat_Drafts.bat")

            mock_ps1 = scripts_dir / "Run_WeChat_Drafts.ps1"
            mock_ps1.write_text(
                "param([string]$Mode='manual', [switch]$SkipCollections)\n"
                "Write-Host \"MOCK_PS1 mode=$Mode confirm=$env:WECHAT_DRAFTS_CONFIRM rpm=$env:WECHAT_WORKER_MAX_RPM\"\n"
                "if ($env:MOCK_PS1_EXIT) { exit [int]$env:MOCK_PS1_EXIT }\n"
                "exit 0\n",
                encoding="utf-8",
            )

            # 1) Manual success: auto sets WECHAT_DRAFTS_CONFIRM=YES, pauses with 按任意键退出..., returns 0
            res_ok = subprocess.run(
                ["cmd.exe", "/c", str(tmp / "Run_WeChat_Drafts.bat")],
                cwd=str(tmp),
                input=b"\r\n",
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env={**os.environ, "MOCK_PS1_EXIT": "0"},
                timeout=30,
            )
            out_ok = res_ok.stdout.decode("utf-8", errors="replace")
            err_ok = res_ok.stderr.decode("utf-8", errors="replace")
            self.assertEqual(res_ok.returncode, 0, out_ok + err_ok)
            self.assertIn("confirm=YES", out_ok)
            self.assertIn("rpm=3", out_ok)
            self.assertIn("任务已完成", out_ok)
            self.assertIn("按任意键退出...", out_ok)

            # 2) Manual failure: must NOT hit cmd.exe syntax error, must display exit code & pause, returns 2
            res_fail = subprocess.run(
                ["cmd.exe", "/c", str(tmp / "Run_WeChat_Drafts.bat")],
                cwd=str(tmp),
                input=b"\r\n",
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env={**os.environ, "MOCK_PS1_EXIT": "2"},
                timeout=30,
            )
            out_fail = res_fail.stdout.decode("utf-8", errors="replace")
            err_fail = res_fail.stderr.decode("utf-8", errors="replace")
            self.assertEqual(res_fail.returncode, 2, out_fail + err_fail)
            self.assertNotIn("此时不应有", err_fail)
            self.assertIn("任务失败 (退出码: 2)", out_fail)
            self.assertIn("按任意键退出...", out_fail)

            # 3) Scheduled failure: must NOT pause (stdin closed / DEVNULL), returns 2 immediately
            res_sched = subprocess.run(
                ["cmd.exe", "/c", str(tmp / "Run_WeChat_Drafts.bat"), "--scheduled"],
                cwd=str(tmp),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env={**os.environ, "MOCK_PS1_EXIT": "2"},
                timeout=30,
            )
            out_sched = res_sched.stdout.decode("utf-8", errors="replace")
            self.assertEqual(res_sched.returncode, 2)
            self.assertNotIn("按任意键退出...", out_sched)

            # 4) Preflight failure: must pause cleanly and return 2 without syntax error
            res_pre = subprocess.run(
                ["cmd.exe", "/c", str(tmp / "Preflight_WeChat_Drafts.bat")],
                cwd=str(tmp),
                input=b"\r\n",
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env={**os.environ, "MOCK_PS1_EXIT": "2"},
                timeout=30,
            )
            out_pre = res_pre.stdout.decode("utf-8", errors="replace")
            err_pre = res_pre.stderr.decode("utf-8", errors="replace")
            self.assertEqual(res_pre.returncode, 2, out_pre + err_pre)
            self.assertNotIn("此时不应有", err_pre)
            self.assertIn("前置检查失败 (退出码: 2)", out_pre)
            self.assertIn("按任意键退出...", out_pre)

    def test_run_wechat_drafts_bat_has_crlf_and_2m_tpm_defaults(self):
        raw_bytes = (ROOT / "Run_WeChat_Drafts.bat").read_bytes()
        self.assertIn(b"\r\n", raw_bytes)
        self.assertEqual(raw_bytes.count(b"\r\n"), raw_bytes.count(b"\n"))
        text = raw_bytes.decode("utf-8")
        self.assertIn('set "WECHAT_WORKER_MAX_TPM=2000000"', text)
        self.assertIn('set "WECHAT_WORKER_TPM_SAFETY_FACTOR=0.80"', text)
        self.assertIn('set "WECHAT_WORKER_MODEL_MAX_RPM=3"', text)
        self.assertIn('set "WECHAT_WORKER_MODEL_MAX_TPM=1600000"', text)
        self.assertIn('set "WECHAT_WORKER_MAX_RPM=3"', text)

    def test_print_manual_plan_displays_authorized_models_instead_of_none(self):
        import io
        from contextlib import redirect_stdout

        preflight = {
            "project_root": str(ROOT),
            "accounts": {"guoke_lowcarbon": {"label": "国科低碳视界", "draft_transport": "headless_edge"}},
            "wechat_sessions": {"guoke_lowcarbon": "SESSION_READY_ACCOUNT_VERIFIED"},
            "runtime": {"edge": {"channel": "msedge", "headless": True}, "opencode_cli": {"version": "2.2.5"}},
            "collections_skipped": True,
            "model_order": {
                "translator": ["iceman-contributor-free", "beam-free"],
                "writer": ["beam-free"],
                "reviewer": ["iceman-contributor-free"],
            },
            "worker_authorization": {
                "catalog_source": "live",
                "authorized_models": {
                    "translator": ["iceman-contributor-free", "beam-free"],
                    "writer": ["beam-free"],
                    "reviewer": ["iceman-contributor-free"],
                },
                "roles": {},
            },
        }
        buf = io.StringIO()
        with redirect_stdout(buf):
            windows_launcher._print_manual_plan(preflight)
        out = buf.getvalue()
        self.assertIn("Authorized models for this run: iceman-contributor-free, beam-free", out)
        self.assertIn("Authorized models for this run: beam-free", out)
        self.assertNotIn("Authorized models for this run: none", out)


if __name__ == "__main__":
    unittest.main()
