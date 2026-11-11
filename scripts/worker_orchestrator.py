"""OpenCode Go Free Dual-Worker Orchestrator
Uses crouton-alpha-free / beam-free to generate and audit multi-article bundles.
File-Drop pattern: drafts are written directly to disk to eliminate Supervisor output tax.
Upgraded with Stage 2 -> Stage 3 Grounded Figure & Verbatim Caption Injection for Slot 1.
"""
from __future__ import annotations
import sys
import os
import json
import time
from pathlib import Path
from datetime import datetime

OPENCODE_BRIDGE_DIR = Path(r"E:\AI_Confinguration\opencode-go-bridge")
if OPENCODE_BRIDGE_DIR.exists():
    sys.path.insert(0, str(OPENCODE_BRIDGE_DIR))

try:
    import opencode_go_worker_core as core
    HAS_OPENCODE = True
except ImportError:
    HAS_OPENCODE = False

FREE_MODELS = [
    "crouton-alpha-free",      # 1024k context, 270k max output (Primary Writer)
    "longcat-2.5-free",        # 1000k context, 262k max output (Ultra-long Document & Writer Backup 1)
    "beam-free",               # 1024k context, 131k max output (High-speed Reviewer / Auditor)
    "iceman-contributor-free"  # 256k context, 131k max output (Lightweight Disaster Recovery Backup)
]

def run_free_writer_worker(
    project_root: str,
    slot_info: dict,
    output_file: Path,
    preferred_model: str = "crouton-alpha-free",
    paper_bundle_path: Path | None = None,
    figures_cdn_map: dict[int, str] | None = None
) -> dict:
    """Dispatches Worker A (writer) with automatic 4-stage cascade fallback across all free models."""
    if not HAS_OPENCODE:
        return {"success": False, "error": "opencode-go-bridge not available"}

    slot_num = slot_info.get("slot", 1)
    slot_type = slot_info.get("slot_type", "header")
    topic = slot_info.get("topic_name", "")
    micro_tags = slot_info.get("micro_tags", {})
    min_chars = 1500 if slot_type == "header" else 1000

    stage2_grounding_block = ""
    if slot_num == 1 and paper_bundle_path and paper_bundle_path.exists():
        bundle = json.loads(paper_bundle_path.read_text(encoding="utf-8"))
        meta = bundle.get("meta", {})
        figs = sorted(bundle.get("figures", []), key=lambda x: int(x["fig_id"]))
        fig_lines = []
        for f in figs:
            fid = int(f["fig_id"])
            cdn_u = (figures_cdn_map or {}).get(fid, f"{{{{FIG{fid}_URL}}}}")
            subs = f.get("subpanels_detected", [])
            en_cap = " ".join(f.get("full_caption", "").split())
            fig_lines.append(
                f"  - 图 {fid} (Allowed subpanels ONLY: {subs})\n"
                f"    CDN URL: {cdn_u}\n"
                f"    Original English Caption (MUST translate 1:1 by subpanel letter without omission or invention):\n"
                f"    \"{en_cap}\""
            )
        full_md_file = paper_bundle_path.parent / "full_text_extracted.md"
        stage2_grounding_block = (
            f"\nMANDATORY STAGE 2 & STAGE 3 GROUND-TRUTH LITERATURE REQUIREMENTS (SLOT 1):\n"
            f"- Source Paper Title: {meta.get('title')}\n"
            f"- Journal & Year: {meta.get('journal')} ({meta.get('year')})\n"
            f"- DOI: {meta.get('doi')}\n"
            f"- Authors: {', '.join(meta.get('authors', []))}\n"
            f"- Institutions: {', '.join(meta.get('institutions', []))}\n"
            f"- Full Extracted Text File: {full_md_file.resolve()}\n"
            f"- STRICT NATIVE FIGURE ORDER & 1:1 CAPTION TRANSLATION INVARIANT:\n"
            f"  You MUST embed ALL {len(figs)} figures in strict ascending order (图 1 -> 图 {len(figs)}) using `![图 X ｜ 中文标题。a, ...；b, ...](CDN_URL)`.\n"
            f"  Every single subpanel letter in Allowed subpanels MUST be translated accurately from the Original English Caption below. NEVER invent subpanel letters beyond the allowed list, NEVER swap chemical elements or characterization techniques between subpanels, and NEVER omit tail subpanels:\n"
            + "\n".join(fig_lines) + "\n"
        )

    prompt = f"""[ROLE: WRITER] [FILE-DROP MANDATE]
You are an authoritative science & technology editor writing for the WeChat Official Account.
Topic: {topic} ({slot_type.upper()})
Planned collection pillar id: {slot_info.get("collection_pillar_id", "literature_manuscript" if slot_num == 1 else "scientific_agents")}
Use this exact collection pillar id in the generated metadata; do not invent or infer a different id.
Domain: {micro_tags.get('domain', '')}
Angle: {micro_tags.get('angle', '')}
Headline Syntax: {micro_tags.get('headline_syntax', '')}
Sentiment: {micro_tags.get('sentiment_archetype', '')}
{stage2_grounding_block}
Write a comprehensive, professional Chinese WeChat article in Markdown format.
CRITICAL WORD COUNT INVARIANT:
- This is a {slot_type.upper()} article.
- Total Chinese character count MUST be strictly at least {min_chars} characters (严格字数红线：主篇 >= 1500字，次篇 >= 1000字，绝不得偷工减料或简写).

Collection routing metadata (mandatory, machine-readable, not reader-visible):
- Add exactly one HTML comment near the top: <!-- COLLECTION_PILLAR_ID: <id> -->
- Valid ids: scientific_agents, computational_chemistry, multiscale_simulation, scientific_ml, research_data, literature_manuscript, industrial_rd.

Formatting Requirements:
1. Top column tag: `🏷️ 专栏：【顶刊直译精读】` (or 【科技要闻】/【基金指南】/【计算实战】).
2. Top-level # Title: Strictly use attractive scholar/journal syntax `[知名学者/团队] 等人 [顶刊名称/重要成果]：[核心机理与突破]`.
3. An engaging blockquote `> ...` introduction / digest summarizing core insights.
4. Structured sections with `## ` headers, deep technical depth, detailed mechanisms, clear quantitative data.
5. Use standard LaTeX formulas (`$$ ... $$` for centered equations, `$ ... $` for inline math).
6. Authentic Metadata Card (`文献信息：`, `项目信息：`, or `文件信息：`).
7. Clean human by-lines at the bottom: e.g. `撰文：林晨    审核：张斌    编辑：沈青`.

IMPORTANT: Write the entire markdown directly into the target file:
Target file path: {output_file.resolve()}
Do NOT output large blocks of text in your reply message. Simply confirm the file is saved."""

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
                last_error = str(start_res)
                continue

            core.CLIENT.wait_result(project_root, job_id, timeout_seconds=180, poll_interval=3.0)
            term_res = core.CLIENT.job_result(project_root, job_id)
            if term_res.get("terminal_state") == "completed" and output_file.exists() and output_file.stat().st_size > 50:
                print(f"  [Worker Writer SUCCESS] Article authored by {model_id} ({output_file.stat().st_size} bytes)!")
                return {
                    "success": True,
                    "job_id": job_id,
                    "model": model_id,
                    "terminal_state": "completed",
                    "output_file": str(output_file),
                    "usage": term_res.get("usage", {})
                }
            else:
                last_error = f"Terminal state: {term_res.get('terminal_state')}"
        except Exception as e:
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

1. 微信内容安全与合规词审查 (CONTENT SAFETY & COMPLIANCE)
2. 事实忠实度与严防虚构编造 (GROUNDING & ZERO-HALLUCINATION):
   - 核验 slot1.md 是否严格按 图 1 .. 图 N 顺序嵌入全部原图，且图注子图编号（a, b, c...）与原图注 100% 吻合，无任何虚构子图或元素错配。
3. 严格字数红线审查 (WORD COUNT COMPLIANCE):
   - slot1.md >= 1500 中文字符；slot2.md, slot3.md, slot4.md >= 1000 中文字符。
4. 微信排版与格式完整性审查 (TYPOGRAPHY & FORMATTING):
   - 图注必须遵循 `图 X ｜ 标题` 规范，严禁未替换占位符。

At the very top of your report, output:
AUDIT_STATUS: PASS
or
AUDIT_STATUS: FAIL

Drop your structured inspection report directly into:
{report_file.resolve()}"""

    cascade_chain = [preferred_model] + [m for m in FREE_MODELS if m != preferred_model]
    last_error = ""

    for attempt_idx, model_id in enumerate(cascade_chain, 1):
        try:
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
                last_error = str(start_res)
                continue

            core.CLIENT.wait_result(project_root, job_id, timeout_seconds=150, poll_interval=3.0)
            term_res = core.CLIENT.job_result(project_root, job_id)
            if term_res.get("terminal_state") == "completed" and report_file.exists():
                return {
                    "success": True,
                    "job_id": job_id,
                    "model": model_id,
                    "terminal_state": "completed",
                    "report_file": str(report_file),
                    "usage": term_res.get("usage", {})
                }
            else:
                last_error = f"Terminal state: {term_res.get('terminal_state')}"
        except Exception as e:
            last_error = str(e)

    return {"success": False, "error": f"All free models exhausted for reviewer. Last error: {last_error}"}

def orchestrate_daily_bundle(
    project_root: str,
    bundle_plan: list[dict],
    target_dir: Path,
    paper_bundle_path: Path | None = None,
    figures_cdn_map: dict[int, str] | None = None
) -> dict:
    """Orchestrates dual-worker generation for 1 Header + 3 Sub articles."""
    target_dir.mkdir(parents=True, exist_ok=True)
    results = {"slots": [], "reviewer": None}
    
    print(f"\n[Orchestrator] Starting dual-worker generation in {target_dir}...")
    for idx, item in enumerate(bundle_plan, 1):
        slot_file = target_dir / f"slot{idx}.md"
        print(f"\n[Orchestrator] Dispatching Writer for Slot {idx}: {item.get('topic_name')}...")
        writer_res = run_free_writer_worker(
            project_root,
            item,
            slot_file,
            preferred_model="crouton-alpha-free",
            paper_bundle_path=paper_bundle_path if idx == 1 else None,
            figures_cdn_map=figures_cdn_map if idx == 1 else None
        )
        results["slots"].append(writer_res)
        
    print(f"\n[Orchestrator] Dispatching Reviewer for quality assurance...")
    rev_res = run_free_reviewer_worker(project_root, target_dir, preferred_model="beam-free")
    results["reviewer"] = rev_res
    return results

if __name__ == "__main__":
    print(f"OpenCode Go Dual-Worker Orchestrator ready. Bridge loaded: {HAS_OPENCODE}")
