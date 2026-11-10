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

# All 4 verified active free models in user's OpenCode Go subscription ($0.00 / token)
FREE_MODELS = [
    "crouton-alpha-free",      # 1024k context, 270k max output (Primary Writer)
    "longcat-2.5-free",        # 1000k context, 262k max output (Ultra-long Document & Writer Backup 1)
    "beam-free",               # 1024k context, 131k max output (High-speed Reviewer / Auditor)
    "iceman-contributor-free"  # 256k context, 131k max output (Lightweight Disaster Recovery Backup)
]

def run_free_writer_worker(project_root: str, slot_info: dict, output_file: Path, preferred_model: str = "crouton-alpha-free") -> dict:
    """Dispatches Worker A (writer) with automatic 4-stage cascade fallback across all free models."""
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
Required collection pillar id: {slot_info.get("collection_pillar_id", slot_info.get("pillar_id", "MISSING - must be assigned by the editorial planner"))}
Use this exact collection pillar id in the generated metadata; do not invent or infer a different id.
Domain: {micro_tags.get('domain', '')}
Angle: {micro_tags.get('angle', '')}
Headline Syntax: {micro_tags.get('headline_syntax', '')}
Sentiment: {micro_tags.get('sentiment_archetype', '')}

Write a comprehensive, professional Chinese WeChat article in Markdown format.
CRITICAL WORD COUNT INVARIANT:
- This is a {slot_type.upper()} article.
- Total Chinese character count MUST be strictly at least {min_chars} characters (严格字数红线：主篇 >= 1500字，次篇 >= 1000字，绝不得偷工减料或简写).

Collection routing metadata (mandatory, machine-readable, not reader-visible):
- Add exactly one HTML comment near the top: <!-- COLLECTION_PILLAR_ID: <id> -->
- Valid ids: scientific_agents, computational_chemistry, multiscale_simulation, scientific_ml, research_data, literature_manuscript, industrial_rd.
- Choose the pillar that best matches the article's central subject. If slot_info contains collection_pillar_id, use that exact id; otherwise classify the finished article and use one valid id. Do not use the older topic-taxonomy id as a collection id.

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

    # Automatic cascade retry chain across free models
    cascade_chain = [preferred_model] + [m for m in FREE_MODELS if m != preferred_model]
    last_error = ""

    for attempt_idx, model_id in enumerate(cascade_chain, 1):
        try:
            print(f"  [Worker Writer Attempt {attempt_idx}/{len(cascade_chain)}] Trying free model '{model_id}' for Slot {slot_num}...")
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
                print(f"  [Worker Writer Warning] Failed to start with {model_id}: {start_res.get('error')}. Cascading...")
                last_error = str(start_res)
                continue

            wait_res = core.CLIENT.wait_result(project_root, job_id, timeout_seconds=180, poll_interval=3.0)
            term_res = core.CLIENT.job_result(project_root, job_id)
            if term_res.get("terminal_state") == "completed" and output_file.exists() and output_file.stat().st_size > 50:
                print(f"  [Worker Writer SUCCESS] Article authored successfully by {model_id} ({output_file.stat().st_size} bytes)!")
                return {
                    "success": True,
                    "job_id": job_id,
                    "model": model_id,
                    "terminal_state": "completed",
                    "output_file": str(output_file),
                    "usage": term_res.get("usage", {})
                }
            else:
                print(f"  [Worker Writer Warning] {model_id} completed with state '{term_res.get('terminal_state')}'. Falling back to next free model...")
                last_error = f"Terminal state: {term_res.get('terminal_state')}"
        except Exception as e:
            print(f"  [Worker Writer Exception] {model_id} failed with {e}. Cascading...")
            last_error = str(e)

    return {"success": False, "error": f"All free models exhausted. Last error: {last_error}"}

def run_free_reviewer_worker(project_root: str, run_dir: Path, preferred_model: str = "beam-free") -> dict:
    """Dispatches Worker B (reviewer) with automatic cascade fallback across free models."""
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

    cascade_chain = [preferred_model] + [m for m in FREE_MODELS if m != preferred_model]
    last_error = ""

    for attempt_idx, model_id in enumerate(cascade_chain, 1):
        try:
            print(f"  [Worker Reviewer Attempt {attempt_idx}/{len(cascade_chain)}] Auditing with free model '{model_id}'...")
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
                print(f"  [Worker Reviewer Warning] Failed to start with {model_id}. Cascading...")
                last_error = str(start_res)
                continue

            wait_res = core.CLIENT.wait_result(project_root, job_id, timeout_seconds=150, poll_interval=3.0)
            term_res = core.CLIENT.job_result(project_root, job_id)
            if term_res.get("terminal_state") == "completed" and report_file.exists():
                print(f"  [Worker Reviewer SUCCESS] Safety audit report generated by {model_id}!")
                return {
                    "success": True,
                    "job_id": job_id,
                    "model": model_id,
                    "terminal_state": "completed",
                    "report_file": str(report_file),
                    "usage": term_res.get("usage", {})
                }
            else:
                print(f"  [Worker Reviewer Warning] {model_id} returned state '{term_res.get('terminal_state')}'. Cascading...")
                last_error = f"Terminal state: {term_res.get('terminal_state')}"
        except Exception as e:
            print(f"  [Worker Reviewer Exception] {model_id} failed with {e}. Cascading...")
            last_error = str(e)

    return {"success": False, "error": f"All free models exhausted for reviewer. Last error: {last_error}"}

def orchestrate_daily_bundle(project_root: str, bundle_plan: list[dict], target_dir: Path) -> dict:
    """Orchestrates dual-worker generation for 1 Header + 3 Sub articles."""
    target_dir.mkdir(parents=True, exist_ok=True)
    results = {"slots": [], "reviewer": None}
    
    print(f"\n[Orchestrator] Starting dual-worker generation in {target_dir}...")
    for idx, item in enumerate(bundle_plan, 1):
        slot_file = target_dir / f"slot{idx}.md"
        print(f"\n[Orchestrator] Dispatching Writer for Slot {idx}: {item.get('topic_name')}...")
        writer_res = run_free_writer_worker(project_root, item, slot_file, preferred_model="crouton-alpha-free")
        results["slots"].append(writer_res)
        
    print(f"\n[Orchestrator] Dispatching Reviewer for quality assurance...")
    rev_res = run_free_reviewer_worker(project_root, target_dir, preferred_model="beam-free")
    results["reviewer"] = rev_res
    return results

if __name__ == "__main__":
    print(f"OpenCode Go Dual-Worker Orchestrator ready. Bridge loaded: {HAS_OPENCODE}")
