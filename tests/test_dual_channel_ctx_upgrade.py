"""Targeted verification suite for Context-Continuous Translation, Asymmetric Dual-Channel Scheduling,
Global Candidate Reservation, Pre-Review Content Dedup, and PipelineRunStore Concurrency Safety.

Runs strictly isolated in pytest tmp_path with mocked Workers (no production BAT, no live drafts).
"""
from __future__ import annotations

import json
import re
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import scripts.dedup_checker as dc
import scripts.opencode_cli_runner as cli_runner
import scripts.pipeline_resume as pr
import scripts.run_daily_draft as rdd
import scripts.worker_orchestrator as wo


_SLOT_DOMAIN_SEEDS = {
    1: "二氧化碳电催化还原反应中铜基与铁氮碳单原子活性位点对中间体吸附自由能的精准调控及其高电流密度稳定性机制。",
    2: "密度泛函理论第一性原理计算结合从头算分子动力学模拟揭示固液电化学双电层界面溶剂化结构及质子转移能垒演化规律。",
    3: "等变图神经网络机器学习原子间势函数在多组分高熵合金相图预测及百万原子级跨尺度分子动力学中的精度验证与加速分析。",
    4: "同步辐射原位扩展射线吸收精细结构谱与拉曼光谱数据融合构建科研实验证据链及自动化误差溯源与可视化标准流程。",
}

_SLOT_UNIQUE_PHRASES = {
    1: "铜氮配位单原子催化体系在流动池电解槽中实现法拉第效率突破与长周期运行稳定性验证，结合原位红外光谱追踪羧基关键中间体演变路径。",
    2: "周期性平板模型与隐式溶剂化修正方法联合求解电极零电荷电位下的界面水分子取向重构及氢键网络重排动力学能垒分布。",
    3: "基于三维旋转等变消息传递机制构建训练数据集并在高温高压相变边界条件下对晶界迁移速率与扩散系数进行微秒级精确采样。",
    4: "通过主成分正交分解与非负矩阵分解协同解耦复杂混合谱图信号并建立可追溯的原始光谱数据库与置信区间统计模型。",
}


def _make_cn_article(slot: int, title: str, unique_seed: str, min_chars: int = 1600) -> str:
    domain_sent = _SLOT_DOMAIN_SEEDS.get(slot, f"面向第{slot}栏目专属科研工程方向的系统方法验证。")
    tail_sent = _SLOT_UNIQUE_PHRASES.get(slot, f"针对第{slot}方向独立分析实验样本参数曲线。")
    zh_only = re.findall(r"[\u4e00-\u9fff]", domain_sent + tail_sent)
    cjk_per_para = max(30, len(zh_only))
    repeat = (min_chars // cjk_per_para) + 6
    paras = [f"{domain_sent}{tail_sent}（{title}·序号{idx}·{unique_seed}）" for idx in range(1, repeat + 1)]
    body = "\n\n".join(paras)
    sec_headings = {
        1: "电化学反应调控机理",
        2: "原子尺度第一性原理计算",
        3: "机器学习势能面构建",
        4: "原位光谱数据融合分析",
    }
    heading = sec_headings.get(slot, f"第{slot}节核心分析")
    return f"# {title}\n\n> 摘要：{title}。\n\n## {heading}\n\n{body}\n"


def _make_custom_cn_article(title: str, paragraph: str, seed: str, min_chars: int = 1600) -> str:
    zh_cnt = max(25, len(re.findall(r"[\u4e00-\u9fff]", paragraph)))
    repeat = (min_chars // zh_cnt) + 6
    body = "\n\n".join(f"{paragraph}（{seed}·段落{idx}）" for idx in range(1, repeat + 1))
    return f"# {title}\n\n> 摘要：{title}。\n\n## 专题探讨\n\n{body}\n"


def _make_validation_ok():
    return SimpleNamespace(
        is_valid=True,
        quality_status="PASS",
        reason_code="PASS",
        summary="ok",
        format_repair_instructions=lambda: "",
        to_dict=lambda: {"is_valid": True, "quality_status": "PASS", "reason_code": "PASS", "summary": "ok"},
    )


def _make_validation_fail(reason: str = "SIMULATED_FAIL"):
    return SimpleNamespace(
        is_valid=False,
        quality_status="TRANSLATION_ERROR",
        reason_code=reason,
        summary=f"failed: {reason}",
        missing_numbers={},
        extra_numbers={},
        doi_mismatches=[],
        format_repair_instructions=lambda: f"Fix {reason}",
        to_dict=lambda: {"is_valid": False, "quality_status": "TRANSLATION_ERROR", "reason_code": reason, "summary": f"failed: {reason}"},
    )


def _make_paper_fixture(base_dir: Path, doi: str = "10.1038/s41467-026-00001-x", num_pages: int = 2):
    paper_dir = base_dir / "paper"
    bundle_dir = paper_dir / "pdf_extracted_v5"
    bundle_dir.mkdir(parents=True, exist_ok=True)
    chunks_src = []
    for p in range(1, num_pages + 1):
        para = (
            f"Section {p} electrochemical reduction of CO2 using Single-Atom Catalyst (SAC) Fe-N4 sites "
            f"achieves 95.{p}% Faradaic efficiency at -0.85 V vs. RHE with 120 mA cm-2 for 10{p} hours. "
        ) * 18
        chunks_src.append(f"--- Page {p} ---\n## Section {p}: Catalytic Mechanism\n\n{para}")
    chunks_src.append("Figure 1 | Schematic of Fe-N4 SAC structure and operando XANES spectra. a, Atomic model. b, XANES spectra.")
    full_text = "\n\n".join(chunks_src)
    (bundle_dir / "full_text_extracted.md").write_bytes(full_text.encode("utf-8"))
    bundle = {
        "doi": doi,
        "title": "Single-Atom Catalyst Fe-N4 for CO2 Electroreduction",
        "journal": "Nature Communications",
        "authors": ["Zhang San", "Li Si"],
        "abstract": "We report a Single-Atom Catalyst (SAC) Fe-N4 site enabling selective CO2 electroreduction.",
        "figures": [
            {
                "fig_id": 1,
                "caption": "Schematic of Fe-N4 SAC structure and operando XANES spectra. a, Atomic model. b, XANES spectra.",
                "subpanels_detected": ["a", "b"],
            }
        ],
    }
    bundle_path = bundle_dir / "full_paper_bundle.json"
    bundle_path.write_bytes(json.dumps(bundle, ensure_ascii=False, indent=2).encode("utf-8"))
    return paper_dir, bundle_path, bundle, full_text


# ---------------------------------------------------------------------------
# 1. OpenCode CLI Runner: --session argument, mismatch detection & export guard
# ---------------------------------------------------------------------------
def test_01_cli_runner_session_continuation_args_and_verification(tmp_path: Path, monkeypatch):
    agent_dir = tmp_path / ".opencode" / "agents"
    agent_dir.mkdir(parents=True)
    agent_file = agent_dir / "wechat-translator.md"
    agent_file.write_text("---\nmode: primary\npermissions:\n---\n", encoding="utf-8")

    monkeypatch.setattr(cli_runner, "resolve_cli", lambda: "opencode.cmd")
    monkeypatch.setattr(cli_runner, "_validate_worker_agent", lambda path, agent_id=None: "policy_sha_ok")

    captured_cmds: list[list[str]] = []

    def fake_supervised(*, state_dir, attempt_id, job_id, output_path, command, stdout_path=None, stderr_path=None, cwd=None):
        captured_cmds.append(list(command))
        return {"dispatched": True, "supervisor_pid": 999999}

    monkeypatch.setattr(cli_runner, "run_supervised_cli_job", fake_supervised)
    client = cli_runner.OpenCodeCLIClient()

    res = client.start_worker(
        raw_root=str(tmp_path),
        role="translator",
        task="Translate chunk 2",
        model_id="iceman-contributor-free",
        worker_slot="translator_body_2",
        session_strategy="reuse",
        session_id="ses_verified_abc",
    )
    assert res["requested_session_id"] == "ses_verified_abc"
    cmd_joined = " ".join(captured_cmds[0])
    assert "--standalone" in cmd_joined
    assert "--session ses_verified_abc" in cmd_joined
    assert "--model opencode-go/iceman-contributor-free" in cmd_joined

    job_id = res["job_id"]
    paths, rec = client._load_record(tmp_path, job_id)
    events = [
        {"type": "step_start", "sessionID": "ses_verified_abc", "part": {"messageID": "msg_turn2"}},
        {"type": "text", "sessionID": "ses_verified_abc", "part": {"messageID": "msg_turn2", "text": "第二块正确译文"}},
        {"type": "step_finish", "sessionID": "ses_verified_abc", "part": {"messageID": "msg_turn2", "reason": "stop", "tokens": {"input": 100, "output": 50}}},
    ]
    paths["events"].write_text("\n".join(json.dumps(e, ensure_ascii=False) for e in events) + "\n", encoding="utf-8")
    rec["exit_code"] = 0
    paths["record"].write_text(json.dumps(rec), encoding="utf-8")

    monkeypatch.setattr(
        cli_runner,
        "_session_export_summary",
        lambda exe, sid, project_root=None, target_message_id=None: {
            "session_id": sid,
            "last_message_id": target_message_id or "msg_turn2",
            "final_text": "第二块正确译文" if target_message_id == "msg_turn2" else "第一块旧译文不应串入",
            "finish": "stop",
            "usage": {"input_tokens": 999, "output_tokens": 999},
        },
    )
    monkeypatch.setattr(cli_runner, "_pid_running", lambda pid: False)
    monkeypatch.setattr(cli_runner, "_recorded_pid_matches", lambda record: False)

    out = client.job_result(job_id=job_id, raw_root=str(tmp_path))
    assert out["state"] == "completed"
    assert out["session_id"] == "ses_verified_abc"
    assert out["session_continued"] is True
    assert out["session_mismatch"] is False
    assert out["last_message_id"] == "msg_turn2"
    assert out["result"] == "第二块正确译文"
    assert out["usage"]["input_tokens"] == 100

    # Verify mismatch detection when returned session differs
    rec2 = dict(rec)
    rec2["state"] = "running"
    rec2["exit_code"] = 0
    paths["record"].write_text(json.dumps(rec2), encoding="utf-8")
    paths["events"].write_text(
        json.dumps({"type": "text", "sessionID": "ses_unexpected_xyz", "part": {"messageID": "msg_x", "text": "x"}}) + "\n",
        encoding="utf-8",
    )
    out_mismatch = client.job_result(job_id=job_id, raw_root=str(tmp_path))
    assert out_mismatch["session_mismatch"] is True
    assert out_mismatch["session_continued"] is False


# ---------------------------------------------------------------------------
# 2, 3, 4, 5. Context-continuous translation: body 1->N, captions, failure recovery & fail-closed
# ---------------------------------------------------------------------------
class _StubTranslationClient:
    """Deterministic multi-chunk Translator + Reviewer fake OpenCode CLI client."""

    def __init__(self, *, fail_second_chunk_once: bool = False):
        self.fail_second_chunk_once = fail_second_chunk_once
        self.calls: list[dict] = []
        self._jobs: dict[str, dict] = {}
        self._chunk2_failed = False

    def start_worker(
        self,
        *,
        raw_root: str,
        role: str,
        task: str,
        model_id: str,
        worker_slot: str,
        session_strategy: str = "new",
        session_id: str | None = None,
        allow_over_limit: bool = False,
        artifact_path: str | None = None,
        input_signature: str | None = None,
        result_path: str | None = None,
    ) -> dict:
        idx = len(self.calls) + 1
        job_id = f"stub-job-{idx}"
        actual_sid = session_id or f"ses_stub_{role}_{idx}"
        msg_id = f"msg_{idx}"
        call_rec = {
            "idx": idx,
            "role": role,
            "worker_slot": worker_slot,
            "model_id": model_id,
            "requested_session_id": session_id,
            "session_strategy": session_strategy,
            "actual_session_id": actual_sid,
            "task": task,
            "artifact_path": artifact_path,
            "result_path": result_path,
            "job_id": job_id,
        }
        self.calls.append(call_rec)

        state = "completed"
        text = ""
        err = None
        if role == "translator":
            m_src = task.split("SOURCE CHUNK BEGIN", 1)[1].rsplit("SOURCE CHUNK END", 1)[0].strip() if "SOURCE CHUNK BEGIN" in task else ""
            asset_m = "figure_captions" if "Asset: figure_captions" in task else "body"
            is_chunk2 = "_0002_" in task
            if self.fail_second_chunk_once and asset_m == "body" and is_chunk2 and not self._chunk2_failed:
                self._chunk2_failed = True
                state = "failed"
                err = "Simulated upstream chunk 2 failure on active session"
            else:
                if asset_m == "figure_captions":
                    text = (
                        "FIGURE_ID: 1\n"
                        "ALLOWED_SUBPANELS: a, b\n"
                        "图 1 单原子催化剂 (Single-Atom Catalyst, SAC) Fe-N4 结构及原位 XANES 光谱：(a) 原子模型；(b) 光谱。"
                    )
                else:
                    lines_out = []
                    for line in m_src.splitlines():
                        if line.strip().startswith("--- Page"):
                            lines_out.append(line.strip())
                        elif line.strip():
                            lines_out.append(
                                f"单原子催化剂（Single-Atom Catalyst, SAC）Fe-N4 催化位点实验结果：{line.strip()}"
                            )
                    text = "\n".join(lines_out)
                if artifact_path and text:
                    from scripts.worker_artifacts import prepare_worker_artifact
                    prepare_worker_artifact(
                        artifact_path,
                        content=text,
                        role="translator",
                        model_id=model_id,
                        input_signature=input_signature or "",
                    )
        elif role == "reviewer":
            text = "TRANSLATION_STATUS: PASS\nAll chunks verified cleanly.\n"
            if result_path:
                Path(result_path).write_text(text, encoding="utf-8")

        self._jobs[job_id] = {
            "job_id": job_id,
            "state": state,
            "terminal_state": state,
            "session_id": actual_sid,
            "requested_session_id": session_id,
            "session_continued": bool(session_id and actual_sid == session_id),
            "session_mismatch": False,
            "last_message_id": msg_id,
            "result": text,
            "output": text,
            "error": err,
            "usage": {"input_tokens": 50, "output_tokens": 40},
        }
        return {
            "job_id": job_id,
            "session_id": actual_sid,
            "requested_session_id": session_id,
            "session_continued": bool(session_id and actual_sid == session_id),
            "session_mismatch": False,
            "last_message_id": msg_id,
            "state": "running",
        }

    def wait_result(self, *, job_id: str, raw_root: str, timeout_seconds: int = 45, poll_interval: float = 2.0):
        j = self._jobs[job_id]
        return {
            "job_id": job_id,
            "session_id": j["session_id"],
            "requested_session_id": j["requested_session_id"],
            "session_continued": j["session_continued"],
            "session_mismatch": j["session_mismatch"],
            "last_message_id": j["last_message_id"],
            "state": j["state"],
            "terminal_state": j["terminal_state"],
        }

    def job_result(self, *, job_id: str, raw_root: str):
        return dict(self._jobs[job_id])

    def cancel_worker(self, *, job_id: str, raw_root: str):
        return {"job_id": job_id, "state": "interrupted"}


def test_02_03_04_05_context_translation_sessions_captions_contamination_and_fail_closed(tmp_path: Path, monkeypatch):
    _paper_dir1, bundle_path1, _b1, _src1 = _make_paper_fixture(tmp_path / "run_ok", num_pages=2)
    monkeypatch.setattr(
        wo,
        "_split_translation_chunks",
        lambda txt: [s.strip() for s in re.split(r"\r?\n\r?\n(?=--- Page )", txt) if s.strip()] if "--- Page 2 ---" in txt else [txt],
    )
    monkeypatch.setattr(wo, "_record_model_attempt", lambda *a, **kw: None)
    monkeypatch.setattr(wo, "validate_translation_chunk", lambda s, z: _make_validation_ok() if (z or "").strip() else _make_validation_fail("EMPTY"))
    import scripts.translation_validator as tv
    monkeypatch.setattr(tv, "validate_translation_chunk_v2", lambda s, z, protection_manifest=None: _make_validation_ok() if (z or "").strip() else _make_validation_fail("EMPTY"))

    stub_ok = _StubTranslationClient(fail_second_chunk_once=False)
    monkeypatch.setattr(wo.core, "CLIENT", stub_ok)
    monkeypatch.setattr(wo, "HAS_OPENCODE", True)

    t_cands = [{"model_id": "iceman-contributor-free", "context_tokens": 128000}, {"model_id": "beam-free", "context_tokens": 128000}]
    r_cands = [{"model_id": "iceman-contributor-free"}]

    res1 = wo.run_full_translation_worker(
        str(tmp_path), bundle_path1, t_cands, r_cands, "live",
        context_translation_enabled=True,
    )
    assert res1["success"] is True
    assert res1["context_mode"] == "context_continuous"
    tr_calls = [c for c in stub_ok.calls if c["role"] == "translator"]
    assert len(tr_calls) == 3  # body 1, body 2, figure_captions
    sid1 = tr_calls[0]["actual_session_id"]
    assert tr_calls[0]["requested_session_id"] is None
    assert tr_calls[1]["requested_session_id"] == sid1
    assert tr_calls[2]["requested_session_id"] == sid1
    assert "Asset: figure_captions" in tr_calls[2]["task"]
    assert "PAPER CONTINUITY CONTEXT" in tr_calls[2]["task"]
    assert "Single-Atom Catalyst" in tr_calls[2]["task"]

    tr_dir1 = Path(res1["manifest_path"]).parent
    ctx1 = json.loads((tr_dir1 / "translation_context.json").read_text(encoding="utf-8"))
    assert ctx1["session_state"]["last_verified_session_id"] == sid1
    assert ctx1["session_state"]["last_verified_message_id"] == "msg_3"
    snaps = list((tr_dir1 / "context_snapshots").glob("*.pre_context.json"))
    assert len(snaps) >= 3

    # Verify legacy cache is NOT mislabeled as context_continuous and NOT deleted
    legacy_dir = tmp_path / "run_legacy"
    _paper_dir_leg, bundle_path_leg, _, _ = _make_paper_fixture(legacy_dir, num_pages=2)
    monkeypatch.setattr(wo.core, "CLIENT", _StubTranslationClient(fail_second_chunk_once=False))
    res_leg = wo.run_full_translation_worker(
        str(tmp_path), bundle_path_leg, t_cands, r_cands, "live",
        context_translation_enabled=False,
    )
    assert res_leg["success"] is True
    manifest_leg = json.loads(Path(res_leg["manifest_path"]).read_text(encoding="utf-8"))
    assert manifest_leg["context_mode"] == "legacy_isolated"
    old_chunk_files = list((Path(res_leg["manifest_path"]).parent / "sections").glob("*.zh.md"))
    assert len(old_chunk_files) == 2

    # Now re-run same paper under context_translation_enabled=True -> does NOT reuse legacy as context_continuous,
    # re-validates under context_continuous mode without deleting diagnostics folder
    stub_upgrade = _StubTranslationClient(fail_second_chunk_once=False)
    monkeypatch.setattr(wo.core, "CLIENT", stub_upgrade)
    res_upg = wo.run_full_translation_worker(
        str(tmp_path), bundle_path_leg, t_cands, r_cands, "live",
        context_translation_enabled=True,
    )
    assert res_upg["context_mode"] == "context_continuous"
    assert len([c for c in stub_upgrade.calls if c["role"] == "translator"]) == 3

    # Test 02 & 05a: Failed job contaminates session; next retry/model switches to fresh Session from pre-chunk snapshot
    _paper_dir2, bundle_path2, _b2, _src2 = _make_paper_fixture(tmp_path / "run_fail", num_pages=2)
    stub_fail = _StubTranslationClient(fail_second_chunk_once=True)
    monkeypatch.setattr(wo.core, "CLIENT", stub_fail)

    res2 = wo.run_full_translation_worker(
        str(tmp_path), bundle_path2, t_cands, r_cands, "live",
        context_translation_enabled=True,
    )
    assert res2["success"] is True
    tr_calls2 = [c for c in stub_fail.calls if c["role"] == "translator"]
    assert len(tr_calls2) == 4
    assert tr_calls2[1]["requested_session_id"] == tr_calls2[0]["actual_session_id"]
    assert tr_calls2[2]["model_id"] == "beam-free"
    assert tr_calls2[2]["requested_session_id"] is None
    assert "Verified Paper Key Facts" in tr_calls2[2]["task"]
    assert tr_calls2[3]["requested_session_id"] == tr_calls2[2]["actual_session_id"]

    tr_dir2 = Path(res2["manifest_path"]).parent
    ctx2 = json.loads((tr_dir2 / "translation_context.json").read_text(encoding="utf-8"))
    assert tr_calls2[0]["actual_session_id"] in ctx2["session_state"]["contaminated_sessions"]

    # Test 05b: Fail-closed when context_translation_enabled=True and context init fails
    _paper_dir3, bundle_path3, _b3, _src3 = _make_paper_fixture(tmp_path / "run_closed", num_pages=2)
    with patch.object(wo, "init_or_load_translation_context", side_effect=OSError("disk full")):
        with pytest.raises(RuntimeError, match="Context Translation Fail-Closed"):
            wo.run_full_translation_worker(
                str(tmp_path), bundle_path3, t_cands, r_cands, "live",
                context_translation_enabled=True,
            )


# ---------------------------------------------------------------------------
# 6, 7, 8, 12. Asymmetric Dual-Channel Scheduling, Isolation & Legacy Mode
# ---------------------------------------------------------------------------
def test_06_07_08_12_dual_channel_overlap_strict_channel_b_fixed_order_and_legacy(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(wo, "HAS_OPENCODE", True)
    snap = SimpleNamespace(source="live", fetched_at="2026-11-24T11:00:00", snapshot_sha256="snapsha", warning=None)
    routes = {
        role: [{"model_id": "iceman-contributor-free", "name": "iceman", "model_status": "listed", "pricing_class": "free", "estimated_cost_usd": 0.0}]
        for role in ("translator", "writer", "reviewer", "recovery", "classification")
    }
    monkeypatch.setattr(wo, "_load_runtime_model_routes", lambda root: (snap, {"allow_over_limit": False}, routes))

    bundle_plan = [
        {"slot": 1, "type": "header", "topic_name": "Paper 1"},
        {"slot": 2, "type": "secondary", "topic_name": "Topic 2"},
        {"slot": 3, "type": "secondary", "topic_name": "Topic 3"},
        {"slot": 4, "type": "secondary", "topic_name": "Topic 4"},
    ]
    paper_dir, bundle_path, _, _ = _make_paper_fixture(tmp_path / "p_fixture")

    timings: list[tuple[str, float, float]] = []
    lock = threading.Lock()

    def fake_tr(**kwargs):
        t0 = time.monotonic()
        time.sleep(0.12)
        t1 = time.monotonic()
        tr_dir = paper_dir / "translation"
        tr_dir.mkdir(parents=True, exist_ok=True)
        ft = tr_dir / "full_translation.md"
        fc = tr_dir / "figure_captions_zh.md"
        ft.write_text("译文正文", encoding="utf-8")
        fc.write_text("图注译文", encoding="utf-8")
        with lock:
            timings.append(("translation", t0, t1))
        return {"success": True, "full_translation_path": str(ft), "figure_captions_path": str(fc), "body_chunks": 2, "caption_chunks": 1}

    def fake_writer(project_root, slot_info, output_file, **kwargs):
        slot = int(slot_info["slot"])
        t0 = time.monotonic()
        time.sleep(0.06 if slot != 1 else 0.08)
        content = _make_cn_article(slot, f"文章{slot}", f"seed_{slot}", min_chars=1600)
        Path(output_file).write_text(content, encoding="utf-8")
        t1 = time.monotonic()
        with lock:
            timings.append((f"slot{slot}", t0, t1))
        return {"success": True, "job_id": f"job_s{slot}", "model": "iceman-contributor-free", "terminal_state": "completed", "output_file": str(output_file)}

    monkeypatch.setattr(wo, "run_full_translation_worker", fake_tr)
    monkeypatch.setattr(wo, "run_free_writer_worker", fake_writer)

    run_dir_dc = tmp_path / "dc_run"
    res_dc = wo.orchestrate_writers_and_translation(
        str(tmp_path),
        bundle_plan,
        run_dir_dc,
        paper_bundle_path=bundle_path,
        context_translation_enabled=True,
        dual_channel_enabled=True,
    )
    assert [Path(s["output_file"]).name for s in res_dc["slots"]] == ["slot1.md", "slot2.md", "slot3.md", "slot4.md"]
    t_map = {name: (s, e) for name, s, e in timings}
    chan_a_start, chan_a_end = t_map["translation"][0], t_map["slot1"][1]
    chan_b_start, chan_b_end = t_map["slot2"][0], t_map["slot4"][1]
    assert min(chan_a_end, chan_b_end) > max(chan_a_start, chan_b_start)
    assert t_map["slot3"][0] >= t_map["slot2"][1] - 0.002
    assert t_map["slot4"][0] >= t_map["slot3"][1] - 0.002

    # When Slot 3 fails in Channel B, Slot 4 MUST NOT run and Slot 1 (Channel A) is preserved
    executed_slots_fail: list[int] = []

    def fake_writer_fail_s3(project_root, slot_info, output_file, **kwargs):
        slot = int(slot_info["slot"])
        executed_slots_fail.append(slot)
        if slot == 3:
            return {"success": False, "error": "Slot 3 simulated failure"}
        if slot == 1:
            time.sleep(0.08)
        Path(output_file).write_text(_make_cn_article(slot, f"文章{slot}", f"f_{slot}", min_chars=1600), encoding="utf-8")
        return {"success": True, "job_id": f"job_f{slot}", "model": "iceman", "terminal_state": "completed", "output_file": str(output_file)}

    monkeypatch.setattr(wo, "run_free_writer_worker", fake_writer_fail_s3)
    run_dir_fail = tmp_path / "dc_fail"
    with pytest.raises(RuntimeError, match="Slot 3"):
        wo.orchestrate_writers_and_translation(
            str(tmp_path), bundle_plan, run_dir_fail, paper_bundle_path=bundle_path, dual_channel_enabled=True
        )
    assert 4 not in executed_slots_fail
    assert (run_dir_fail / "slot1.md").is_file()
    assert (run_dir_fail / "slot2.md").is_file()

    # Account flags & legacy sequential scheduling fallback
    assert rdd.load_account_pipeline_features("guoke_lowcarbon", Path("config/pipeline_features.json")) == {
        "context_translation_enabled": True,
        "dual_channel_enabled": True,
    }
    assert rdd.load_account_pipeline_features("research_subscription", Path("config/pipeline_features.json")) == {
        "context_translation_enabled": True,
        "dual_channel_enabled": True,
    }
    assert rdd.load_account_pipeline_features("guoke_lowcarbon", tmp_path / "nonexistent.json") == {
        "context_translation_enabled": False,
        "dual_channel_enabled": False,
    }

    timings.clear()
    monkeypatch.setattr(wo, "run_free_writer_worker", fake_writer)
    run_dir_leg = tmp_path / "legacy_run"
    wo.orchestrate_writers_and_translation(
        str(tmp_path), bundle_plan, run_dir_leg, paper_bundle_path=bundle_path,
        context_translation_enabled=False, dual_channel_enabled=False,
    )
    t_leg = {name: (s, e) for name, s, e in timings}
    assert t_leg["slot1"][0] >= t_leg["translation"][1] - 0.002
    assert t_leg["slot2"][0] >= t_leg["slot1"][1] - 0.002
    assert t_leg["slot3"][0] >= t_leg["slot2"][1] - 0.002


# ---------------------------------------------------------------------------
# 9. Post-Writer content dedup MUST precede Editor Reviewer (no Slot 1 re-translation)
#    plus post-Reviewer guard before HTML render when repair modifies text
# ---------------------------------------------------------------------------
def test_09_post_writer_dedup_before_editor_reviewer_and_preserves_slot1(tmp_path: Path, monkeypatch):
    run_dir = tmp_path / "stage6_run"
    store = pr.PipelineRunStore(run_dir, "guoke_lowcarbon", create=True, metadata={"run_date": "2026-11-24"})
    paper_dir, bundle_path, _, _ = _make_paper_fixture(tmp_path / "p9")
    plan_path = run_dir / "bundle_plan.json"
    assets_manifest_path = run_dir / "uploaded_assets_manifest.json"
    assets_manifest = {
        "covers": {f"slot{i}": {"file_id": f"fid_{i}", "cdn_url": f"https://cdn/{i}.png", "cover_name": f"c{i}.png"} for i in range(1, 5)},
        "figures_cdn": {},
    }
    assets_manifest_path.write_text(json.dumps(assets_manifest), encoding="utf-8")
    ledger_path = tmp_path / "ledger.json"
    ledger_path.write_text(json.dumps({"version": "1.0.0", "records": []}), encoding="utf-8")
    monkeypatch.setattr(dc, "LEDGER_PATH", ledger_path)
    monkeypatch.setattr(dc, "RESERVATIONS_PATH", tmp_path / "reservations.json")

    bundle_plan = [
        {"slot": 1, "type": "header", "topic_name": "Paper Header", "pillar_id": "literature_translation", "collection_pillar_id": "scientific_agents"},
        {"slot": 2, "type": "secondary", "topic_name": "Duplicate Seed Topic", "pillar_id": "computational_chemistry", "collection_pillar_id": "computational_chemistry", "domain_tag": "DFT"},
        {"slot": 3, "type": "secondary", "topic_name": "Unique Topic Three", "pillar_id": "scientific_ml", "collection_pillar_id": "scientific_ml", "domain_tag": "ML"},
        {"slot": 4, "type": "secondary", "topic_name": "Unique Topic Four", "pillar_id": "research_data", "collection_pillar_id": "research_data", "domain_tag": "XRD"},
    ]
    plan_path.write_text(json.dumps(bundle_plan, ensure_ascii=False), encoding="utf-8")

    dup_corpus = "早期传统氢键拓扑网络微扰动建模流程用于催化界面能垒静态评估与溶剂吸附热力学平衡分析方法综述。"
    dc.record_draft_batch("guoke_lowcarbon", [{"slot": 2, "title": "旧文撞车标题", "raw_markdown": _make_custom_cn_article("旧文撞车标题", dup_corpus, "dup_body", 1200)}], "1000001")

    call_log: list[str] = []
    tr_calls = [0]

    def fake_writers(**kwargs):
        r_idx = 0 if kwargs["bundle_plan"][1]["topic_name"] == "Duplicate Seed Topic" else 1
        call_log.append(f"writers_r{r_idx}")
        if r_idx == 0:
            tr_calls[0] += 1
        unique_titles = {
            1: "单原子铜基催化电化学二氧化碳还原稳定转化机理",
            2: "旧文撞车标题" if r_idx == 0 else "从头算分子动力学溶剂化双电层界面氢键重排行为",
            3: "旋转等变图神经网络在高熵合金晶界迁移模拟中的突破",
            4: "同步辐射原位吸收谱图与主成分正交分解数据证据链框架",
        }
        for s in range(1, 5):
            sf = run_dir / f"slot{s}.md"
            sm = run_dir / f"slot{s}.manifest.json"
            if not sf.is_file():
                title = unique_titles[s]
                if s == 2 and r_idx == 0:
                    text_md = _make_custom_cn_article(title, dup_corpus, "dup_body", min_chars=1650)
                else:
                    text_md = _make_cn_article(s, title, f"uniq_{s}_{r_idx}", min_chars=1650)
                sf.write_text(text_md, encoding="utf-8")
                sm.write_text(json.dumps({"slot": s, "validation_status": "WRITER_OUTPUT_VALID"}), encoding="utf-8")
        return {"slots": [{"success": True} for _ in range(4)], "recovery_count": 0, "recovery_details": {}}

    def fake_reviewer(**kwargs):
        call_log.append("editor_reviewer")
        rr = run_dir / "review_report.md"
        rr.write_text("AUDIT_STATUS: PASS\nVerified.\n", encoding="utf-8")
        return {"slots": kwargs["writer_bundle_result"]["slots"], "reviewer": {"review_status": "REVIEW_PASS"}, "recovery_count": 0, "recovery_details": {}}

    monkeypatch.setattr(rdd, "HAS_OPENCODE", True)
    monkeypatch.setattr(wo, "orchestrate_writers_and_translation", fake_writers)
    monkeypatch.setattr(wo, "orchestrate_editor_review", fake_reviewer)
    monkeypatch.setattr(rdd, "_select_candidate_for_slot", lambda s, acc, excl, **kw: {
        "slot": s, "type": "secondary", "topic_name": "Fresh Replaced Topic Two",
        "pillar_id": "computational_chemistry", "collection_pillar_id": "computational_chemistry", "domain_tag": "AIMD"
    })

    orig_render = rdd.render

    def spy_render(body_md, metadata=None):
        call_log.append("render_html")
        return orig_render(body_md, metadata=metadata)

    monkeypatch.setattr(rdd, "render", spy_render)

    articles, _summary = rdd._run_stage6_dedup_cycle(
        run_dir=run_dir, run_id=store.run_id, account_name="guoke_lowcarbon",
        bundle_plan=bundle_plan, plan_path=plan_path, paper_dir=paper_dir,
        bundle_json_path=bundle_path, assets_manifest=assets_manifest,
        assets_manifest_path=assets_manifest_path, fig_cdn_map={}, doi="10.1038/x",
        update_appmsgid=None, run_store=store, use_workers=True,
        context_translation_enabled=True, dual_channel_enabled=True,
    )
    assert len(articles) == 4
    assert call_log[:3] == ["writers_r0", "writers_r1", "editor_reviewer"]
    assert call_log.index("editor_reviewer") < call_log.index("render_html")
    assert tr_calls[0] == 1


def test_09b_post_reviewer_modification_rechecks_dedup_before_render(tmp_path: Path, monkeypatch):
    run_dir = tmp_path / "stage6_post_rev"
    store = pr.PipelineRunStore(run_dir, "guoke_lowcarbon", create=True, metadata={"run_date": "2026-11-24"})
    paper_dir, bundle_path, _, _ = _make_paper_fixture(tmp_path / "p9b")
    plan_path = run_dir / "bundle_plan.json"
    assets_manifest_path = run_dir / "uploaded_assets_manifest.json"
    assets_manifest = {
        "covers": {f"slot{i}": {"file_id": f"fid_{i}", "cdn_url": f"https://cdn/{i}.png", "cover_name": f"c{i}.png"} for i in range(1, 5)},
        "figures_cdn": {},
    }
    assets_manifest_path.write_text(json.dumps(assets_manifest), encoding="utf-8")
    ledger_path = tmp_path / "ledger.json"
    ledger_path.write_text(json.dumps({"version": "1.0.0", "records": []}), encoding="utf-8")
    monkeypatch.setattr(dc, "LEDGER_PATH", ledger_path)
    monkeypatch.setattr(dc, "RESERVATIONS_PATH", tmp_path / "reservations.json")
    bad_hist_corpus = "既往凝固组织演化的传统连续介质有限元简化模拟及其经验公式系数标定研究汇总。"
    dc.record_draft_batch("guoke_lowcarbon", [{"slot": 3, "title": "审后误修引入旧文标题", "raw_markdown": _make_custom_cn_article("审后误修引入旧文标题", bad_hist_corpus, "hist_dup", 1200)}], "1000099")

    bundle_plan = [
        {"slot": 1, "type": "header", "topic_name": "Paper Header", "pillar_id": "literature_translation", "collection_pillar_id": "scientific_agents"},
        {"slot": 2, "type": "secondary", "topic_name": "Unique Topic Two", "pillar_id": "computational_chemistry", "collection_pillar_id": "computational_chemistry", "domain_tag": "DFT"},
        {"slot": 3, "type": "secondary", "topic_name": "Unique Topic Three", "pillar_id": "scientific_ml", "collection_pillar_id": "scientific_ml", "domain_tag": "ML"},
        {"slot": 4, "type": "secondary", "topic_name": "Unique Topic Four", "pillar_id": "research_data", "collection_pillar_id": "research_data", "domain_tag": "XRD"},
    ]
    plan_path.write_text(json.dumps(bundle_plan, ensure_ascii=False), encoding="utf-8")

    round_tracker = [0]
    call_log: list[str] = []

    def fake_writers(**kwargs):
        call_log.append(f"writers_r{round_tracker[0]}")
        clean_titles = {
            1: "铜基配位催化界面微环境促进甲酸路径电还原选择性研究",
            2: "周期性金属电极零电荷电位分布与界面离子扩散行为计算",
            3: "图神经网络跨尺度原子势函数加速高温相变过程模拟" if round_tracker[0] == 0 else "微秒级晶格缺陷演化的等变神经网络势能面新构建方案",
            4: "多源光电子能谱与红外拉曼实验信号非负矩阵融合诊断标准",
        }
        for s in range(1, 5):
            sf = run_dir / f"slot{s}.md"
            sm = run_dir / f"slot{s}.manifest.json"
            if not sf.is_file():
                sf.write_text(_make_cn_article(s, clean_titles[s], f"seed_{s}_{round_tracker[0]}", 1650), encoding="utf-8")
                sm.write_text(json.dumps({"slot": s, "validation_status": "WRITER_OUTPUT_VALID"}), encoding="utf-8")
        return {"slots": [{"success": True} for _ in range(4)], "recovery_count": 0, "recovery_details": {}}

    def fake_reviewer(**kwargs):
        call_log.append(f"reviewer_r{round_tracker[0]}")
        if round_tracker[0] == 0:
            (run_dir / "slot3.md").write_text(_make_custom_cn_article("审后误修引入旧文标题", bad_hist_corpus, "hist_dup", 1650), encoding="utf-8")
            round_tracker[0] += 1
        rr = run_dir / "review_report.md"
        rr.write_text("AUDIT_STATUS: PASS\nVerified.\n", encoding="utf-8")
        return {"slots": kwargs["writer_bundle_result"]["slots"], "reviewer": {"review_status": "REVIEW_PASS"}, "recovery_count": 0, "recovery_details": {}}

    orig_render = rdd.render
    def spy_render(body_md, metadata=None):
        call_log.append("render_html")
        return orig_render(body_md, metadata=metadata)

    monkeypatch.setattr(rdd, "HAS_OPENCODE", True)
    monkeypatch.setattr(wo, "orchestrate_writers_and_translation", fake_writers)
    monkeypatch.setattr(wo, "orchestrate_editor_review", fake_reviewer)
    monkeypatch.setattr(rdd, "_select_candidate_for_slot", lambda s, acc, excl, **kw: {
        "slot": s, "type": "secondary", "topic_name": "Replaced Clean Slot 3",
        "pillar_id": "scientific_ml", "collection_pillar_id": "scientific_ml", "domain_tag": "GNN"
    })
    monkeypatch.setattr(rdd, "render", spy_render)

    articles, _ = rdd._run_stage6_dedup_cycle(
        run_dir=run_dir, run_id=store.run_id, account_name="guoke_lowcarbon",
        bundle_plan=bundle_plan, plan_path=plan_path, paper_dir=paper_dir,
        bundle_json_path=bundle_path, assets_manifest=assets_manifest,
        assets_manifest_path=assets_manifest_path, fig_cdn_map={}, doi="10.1038/x",
        update_appmsgid=None, run_store=store, use_workers=True,
        context_translation_enabled=True, dual_channel_enabled=True,
    )
    assert len(articles) == 4
    # Post-Reviewer guard caught modified duplicate BEFORE any render_html executed!
    assert call_log.index("reviewer_r1") < call_log.index("render_html")
    assert call_log.count("render_html") == 4


# ---------------------------------------------------------------------------
# 10. Stage 3 Global Candidate Reservation & Stale Reclamation
# ---------------------------------------------------------------------------
def test_10_stage3_global_candidate_reservation_and_stale_reclaim(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(dc, "LEDGER_PATH", tmp_path / "ledger.json")
    monkeypatch.setattr(dc, "RESERVATIONS_PATH", tmp_path / "reservations.json")
    (tmp_path / "ledger.json").write_text(json.dumps({"version": "1.0.0", "records": []}), encoding="utf-8")

    lease_guoke = tmp_path / ".lease_guoke.json"
    lease_guoke.write_text(json.dumps({"pid": pr.os.getpid(), "hostname": dc.socket.gethostname()}), encoding="utf-8")

    plan_guoke = [
        {"slot": 1, "type": "header", "doi": "10.1038/s41586-026-0001", "topic_name": "Electrocatalytic CO2 Reduction on Fe-N4", "domain_tag": "catalysis"},
        {"slot": 2, "type": "secondary", "candidate_kind": "source_backed", "source_backed": True, "source_url": "https://example.com/news-1", "source_id": "src-1", "source_title": "AI DFT Workflow Release", "topic_name": "DFT — AI DFT Workflow Release", "domain_tag": "DFT"},
        {"slot": 3, "type": "secondary", "topic_name": "Scientific ML — GNN", "domain_tag": "GNN"},
        {"slot": 4, "type": "secondary", "topic_name": "Research Data — XRD", "domain_tag": "XRD"},
    ]
    ok1, conflicts1 = dc.reserve_bundle_candidates(plan_guoke, "guoke_lowcarbon", "run_guoke_1", lease_path=lease_guoke)
    assert ok1 is True and conflicts1 == []

    plan_res_conflict = [
        {"slot": 1, "type": "header", "doi": "10.1038/s41586-026-0001", "topic_name": "Copied Paper A", "domain_tag": "catalysis"},
        {"slot": 2, "type": "secondary", "candidate_kind": "source_backed", "source_backed": True, "source_url": "https://example.com/news-1?utm_source=x", "source_id": "src-9", "source_title": "Different Name Same URL", "topic_name": "ML — Different", "domain_tag": "ML"},
        {"slot": 3, "type": "secondary", "topic_name": "Solid State — Batteries", "domain_tag": "SSB"},
        {"slot": 4, "type": "secondary", "topic_name": "TEM Kinetics", "domain_tag": "TEM"},
    ]
    ok2, conflicts2 = dc.reserve_bundle_candidates(plan_res_conflict, "research_subscription", "run_res_1")
    assert ok2 is False
    assert {c["slot"] for c in conflicts2} == {1, 2}

    dup_other, _, _ = dc.check_upstream_candidate_duplicate(plan_res_conflict[0], "research_subscription", run_id="run_res_1")
    dup_self, _, _ = dc.check_upstream_candidate_duplicate(plan_guoke[0], "guoke_lowcarbon", run_id="run_guoke_1")
    assert dup_other is True
    assert dup_self is False

    # Different real DOI / URL / title in similar field MUST NOT be over-blocked across accounts
    plan_res_ok = [
        {"slot": 1, "type": "header", "doi": "10.1038/s41586-026-0002", "topic_name": "All-Solid-State Sulfide Electrolyte Interface", "domain_tag": "catalysis"},
        {"slot": 2, "type": "secondary", "candidate_kind": "source_backed", "source_backed": True, "source_url": "https://example.com/news-2", "source_id": "src-2", "source_title": "Cryo-TEM Atomic Lattice Defect Tomography", "topic_name": "TEM — Cryo-TEM Tomography", "domain_tag": "TEM"},
        {"slot": 3, "type": "secondary", "topic_name": "Crystal Growth — Kinetic Model", "domain_tag": "SSB"},
        {"slot": 4, "type": "secondary", "topic_name": "Nucleation — Classical Pathway", "domain_tag": "Nucleation"},
    ]
    ok3, conflicts3 = dc.reserve_bundle_candidates(plan_res_ok, "research_subscription", "run_res_2")
    assert ok3 is True and conflicts3 == []

    # Active DOIs exported to Stage 1 discovery exclude run_guoke_1 unless own run_id
    assert "10.1038/s41586-026-0001" in dc.get_active_reserved_dois(exclude_run_id="run_res_3")
    assert "10.1038/s41586-026-0001" not in dc.get_active_reserved_dois(exclude_run_id="run_guoke_1")

    dc.release_candidate_reservations("run_res_2")
    dup_after_rel, _, _ = dc.check_upstream_candidate_duplicate(plan_res_ok[0], "guoke_lowcarbon", run_id="run_guoke_other")
    dup_guoke_still, _, _ = dc.check_upstream_candidate_duplicate(plan_guoke[0], "research_subscription", run_id="run_res_3")
    assert dup_after_rel is False
    assert dup_guoke_still is True

    # Stale crashed lease reclamation (dead PID) frees dead entry without touching live run
    dead_lease = tmp_path / ".lease_dead.json"
    dead_lease.write_text(json.dumps({"pid": 99999999, "hostname": dc.socket.gethostname()}), encoding="utf-8")
    stale_entry = {"run_id": "run_dead", "account_key": "research_subscription", "slot": 1, "doi": "10.1000/dead", "lease_path": str(dead_lease), "pid": 99999999, "expires_at": time.time() + 1000}
    live_entry = {"run_id": "run_guoke_1", "account_key": "guoke_lowcarbon", "slot": 1, "doi": "10.1038/s41586-026-0001", "lease_path": str(lease_guoke), "pid": pr.os.getpid(), "expires_at": time.time() + 1000}
    pruned = dc._prune_stale_reservations([stale_entry, live_entry])
    assert len(pruned) == 1 and pruned[0]["run_id"] == "run_guoke_1"


# ---------------------------------------------------------------------------
# 11. PipelineRunStore Concurrent Checkpoint Thread Safety
# ---------------------------------------------------------------------------
def test_11_pipeline_run_store_concurrent_checkpoints_no_resume_error(tmp_path: Path):
    run_dir = tmp_path / "concurrent_store"
    store = pr.PipelineRunStore(run_dir, "guoke_lowcarbon", create=True, metadata={"run_date": "2026-11-24"})
    errors: list[Exception] = []

    def worker(slot: int):
        try:
            f = run_dir / f"slot{slot}.md"
            for r in range(15):
                f.write_text(f"content slot {slot} round {r}", encoding="utf-8")
                store.checkpoint_article_stage(
                    slot, "WRITER", "COMPLETED", f"sig_{slot}_{r}", [f], {"round": r}
                )
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(s,)) for s in range(1, 5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []
    state = json.loads(store.state_path.read_text(encoding="utf-8"))
    assert len(state["articles"]) == 4
    lines = store.events_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) >= 60
    for line in lines:
        json.loads(line)
