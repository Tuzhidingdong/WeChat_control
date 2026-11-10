"""OpenCode Go Free Dual-Worker Orchestrator
Uses crouton-alpha-free / beam-free to generate and audit multi-article bundles.
File-Drop pattern: drafts are written directly to disk to eliminate Supervisor output tax.
"""
from __future__ import annotations
import sys
import os
import json
import time
from pathlib import Path
from datetime import datetime

# Insert opencode bridge path
OPENCODE_BRIDGE_DIR = Path(r"E:\AI_Confinguration\opencode-go-bridge")
if OPENCODE_BRIDGE_DIR.exists():
    sys.path.insert(0, str(OPENCODE_BRIDGE_DIR))

try:
    import opencode_go_worker_core as core
    HAS_OPENCODE = True
except ImportError:
    HAS_OPENCODE = False

FREE_MODELS = ["crouton-alpha-free", "beam-free", "iceman-contributor-free"]

def run_free_writer_worker(project_root: str, slot_info: dict, output_file: Path, model_id: str = "crouton-alpha-free") -> dict:
    """Dispatches Worker A (writer) to author an article directly to output_file."""
    if not HAS_OPENCODE:
        return {"success": False, "error": "opencode-go-bridge not available"}

    slot_num = slot_info.get("slot", 1)
    slot_type = slot_info.get("slot_type", "header")
    topic = slot_info.get("topic_name", "")
    micro_tags = slot_info.get("micro_tags", {})
    
    min_chars = 1500 if slot_type == "header" else 1000

    
    prompt = f"""[ROLE: WRITER] [FILE-DROP MANDATE]
You are an authoritative science & technology editor writing for the WeChat Official Account.
Topic: {topic} ({slot_type.upper()})
Domain: {micro_tags.get('domain', '')}
Angle: {micro_tags.get('angle', '')}
Headline Syntax: {micro_tags.get('headline_syntax', '')}
Sentiment: {micro_tags.get('sentiment_archetype', '')}

Write a comprehensive, professional Chinese WeChat article in Markdown format.
CRITICAL WORD COUNT INVARIANT:
- This is a {slot_type.upper()} article.
- Total Chinese character count MUST be strictly at least {min_chars} characters (严格字数红线：主篇 >= 1500字，次篇 >= 1000字，绝不得偷工减料或简写).

Formatting Requirements:
1. Top column tag: `🏷️ 专栏：【论文精读】` (or 【开源工具】/【科技要闻】/【基金政策】).
2. Top-level # Title: Strictly use attractive scholar/journal syntax `[知名学者/团队] 等人 [顶刊名称/重要成果]：[核心机理与突破]` (e.g., 清华大学张强团队最新 Nature Energy：...).
3. An engaging blockquote `> ...` introduction / digest summarizing core insights.
4. 3-4 structured sections with `## ` headers, deep technical depth, detailed mechanisms, clear data/logic.
5. If chemistry/physics/math is involved, use standard LaTeX formulas (`$$ ... $$` for centered equations, `$ ... $` for inline math) with proper Greek letters and notation.
6. Natural technical takeaway without superficial marketing clichés.
7. Authentic Metadata Card:
   - For literature: `文献信息：` with 论文 title, authors (e.g. 马骏，张强 等), 期刊, 真实 DOI, 链接.
   - For open-source tools: `项目信息：` with 项目, 真实开发团队, 官方开源地址.
   - For policies: `文件信息：` with 文件名称, 发布机构, 官方网址.
   - ZERO PROMPT TIPS: Do NOT include "微信不支持外链" or "长按复制" reminders.
   - ZERO PERSONAL INFO LEAKAGE: NEVER mention any private user handles or local workspace paths.
8. Clean human by-lines at the bottom: e.g. `撰文：林晨    审核：张斌    编辑：沈青` (Real 2-3 character Chinese names, NO nicknames, NO parenthetical decorators).

IMPORTANT: Write the entire markdown directly into the target file:
Target file path: {output_file.resolve()}
Do NOT output large blocks of text in your reply message. Simply confirm the file is saved."""

    start_res = core.CLIENT.start_worker(
        raw_root=project_root,
        role="writer",
        task=prompt,
        model_id=model_id,
        worker_slot=f"writer_slot_{slot_num}",
        session_strategy="new"
    )
    job_id = start_res.get("job_id")
    if not job_id:
        return {"success": False, "error": "Failed to start writer worker", "raw": start_res}

    print(f"  [Worker Writer] Job {job_id} started with model {model_id} for Slot {slot_num}...")
    wait_res = core.CLIENT.wait_result(project_root, job_id, timeout_seconds=180, poll_interval=3.0)
    term_res = core.CLIENT.job_result(project_root, job_id)
    return {
        "success": term_res.get("terminal_state") == "completed",
        "job_id": job_id,
        "model": model_id,
        "terminal_state": term_res.get("terminal_state"),
        "output_file": str(output_file),
        "usage": term_res.get("usage", {})
    }

def run_free_reviewer_worker(project_root: str, run_dir: Path, model_id: str = "beam-free") -> dict:
    """Dispatches Worker B (reviewer) to audit the written articles and write review_report.md."""
    if not HAS_OPENCODE:
        return {"success": False, "error": "opencode-go-bridge not available"}

    report_file = run_dir / "review_report.md"
    prompt = f"""[ROLE: REVIEWER] [THOROUGHNESS: VERY THOROUGH] [FILE-DROP MANDATE]
Inspect all slot markdown files in {run_dir.resolve()} (slot1.md, slot2.md, slot3.md, slot4.md).
Perform an exhaustive editorial, safety, and compliance audit across 4 mandatory dimensions:

1. 微信内容安全与合规词审查 (CONTENT SAFETY & COMPLIANCE):
   - 广告法绝对化违规词过滤：严禁出现“最顶级”、“绝对首创”、“天花板”、“国家级绝密”等夸大性词汇。
   - 政策与学术严肃性：杜绝任何对国家未公开政策的妄自揣测、涉政敏感隐喻或商业引流误导。
2. 事实忠实度与严防虚构编造 (GROUNDING & ZERO-HALLUCINATION):
   - 严禁凭空捏造任何子图、插图或未在原文出现的实验发现（如虚构插图对比模型、虚构非原文子图标号）。
   - 核验所有实验量化指标（电导率、阻抗斜率、容量保持率、扩散系数）必须真实自洽，人名机构不得张冠李戴。
3. 严格字数红线审查 (WORD COUNT COMPLIANCE):
   - slot1.md (主篇头条): 中文字符必须严格 >= 1500 字。
   - slot2.md, slot3.md, slot4.md (次篇次条): 每篇中文字符必须严格 >= 1000 字。
   - 任何字数不达标者，直接标记为 [WORD_COUNT_VIOLATION]。
4. 微信排版与格式完整性审查 (TYPOGRAPHY & FORMATTING):
   - 标点排版规范：严禁段首/行首出现孤立全角冒号；图注必须遵循 Nature 级竖线标准（图 X ｜ 标题）。
   - 格式闭合性：严禁出现未闭合的占位符（如 {{FIG_URL}}）、破损代码块或 LaTeX 语法断裂。

AUDIT VERDICT MANDATE:
At the very top of your report, provide an unambiguous machine-parseable verdict:
AUDIT_STATUS: PASS (if all slots pass all 4 dimensions)
or
AUDIT_STATUS: FAIL (with explicit bullet points detailing violations)

Drop your structured inspection report directly into:
{report_file.resolve()}
Confirm completion with a concise status message (<= 50 words)."""

    start_res = core.CLIENT.start_worker(
        raw_root=project_root,
        role="reviewer",
        task=prompt,
        model_id=model_id,
        worker_slot="lead_reviewer",
        session_strategy="new"
    )
    job_id = start_res.get("job_id")
    if not job_id:
        return {"success": False, "error": "Failed to start reviewer worker", "raw": start_res}

    print(f"  [Worker Reviewer] Job {job_id} started with model {model_id} for Run Dir Review...")
    wait_res = core.CLIENT.wait_result(project_root, job_id, timeout_seconds=150, poll_interval=3.0)
    term_res = core.CLIENT.job_result(project_root, job_id)
    return {
        "success": term_res.get("terminal_state") == "completed",
        "job_id": job_id,
        "model": model_id,
        "terminal_state": term_res.get("terminal_state"),
        "report_file": str(report_file),
        "usage": term_res.get("usage", {})
    }

def orchestrate_daily_bundle(project_root: str, bundle_plan: list[dict], target_dir: Path) -> dict:
    """Orchestrates dual-worker generation for 1 Header + 3 Sub articles."""
    target_dir.mkdir(parents=True, exist_ok=True)
    results = {"slots": [], "reviewer": None}
    
    print(f"\n[Orchestrator] Starting dual-worker generation in {target_dir}...")
    for idx, item in enumerate(bundle_plan, 1):
        slot_file = target_dir / f"slot{idx}.md"
        print(f"\n[Orchestrator] Dispatching Writer for Slot {idx}: {item.get('topic_name')}...")
        writer_res = run_free_writer_worker(project_root, item, slot_file, model_id="crouton-alpha-free")
        results["slots"].append(writer_res)
        
    print(f"\n[Orchestrator] Dispatching Reviewer for quality assurance...")
    rev_res = run_free_reviewer_worker(project_root, target_dir, model_id="beam-free")
    results["reviewer"] = rev_res
    return results

if __name__ == "__main__":
    print(f"OpenCode Go Dual-Worker Orchestrator ready. Bridge loaded: {HAS_OPENCODE}")
