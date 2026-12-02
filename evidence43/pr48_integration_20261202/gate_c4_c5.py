import json
import os
import sys
from pathlib import Path

root = Path(r"E:\Agent\WeChat_issue26_qa")
sys.path.insert(0, str(root))
from scripts import opencode_cli_runner as cli

print("=== C4: old CLI Jobs read-only classification ===")
jobs = root / "data" / "runtime" / "opencode" / "cli_jobs"
if not jobs.is_dir():
    print("no cli_jobs dir")
else:
    for d in sorted(p for p in jobs.iterdir() if p.is_dir()):
        rec_path = d / "job.json"
        if not rec_path.is_file():
            continue
        job_id = d.name
        try:
            rec = json.loads(rec_path.read_text(encoding="utf-8"))
        except Exception as exc:
            print(f"{job_id}: unreadable {exc}")
            continue
        try:
            obs = cli.inspect_cli_job_lifecycle(root, job_id)
        except Exception as exc:
            print(f"{job_id}: inspect raised {type(exc).__name__}: {exc}")
            continue
        print(
            f"{job_id}: role={rec.get('role')} slot={rec.get('worker_slot')} model={rec.get('model_id')}\n"
            f"    record_state={rec.get('state')} -> observed={obs.get('state')} reason={obs.get('reason')}\n"
            f"    artifact_ready={obs.get('artifact_ready')} result_path_ready={obs.get('result_path_ready')} "
            f"recovered_path={obs.get('recovered_result_path')}"
        )

print()
print("=== slot manifests in the pipeline run dir ===")
run_dir = root / "data" / "daily_runs" / "2026-12-01" / "research_subscription" / "20261201T093908-523ab243"
for name in ("slot2.md.job.json", "slot3.md.job.json", "slot4.manifest.json", "slot4.md.worker.ready.json"):
    p = run_dir / name
    if p.is_file():
        try:
            print(f"--- {name} ---")
            print(json.dumps(json.loads(p.read_text(encoding="utf-8")), ensure_ascii=False, indent=1)[:1200])
        except Exception as exc:
            print(f"{name}: {exc}")
    else:
        print(f"--- {name} --- (absent)")

print()
print("=== C5: runtime config ===")
rt = root / "config" / "windows_runtime.json"
cfg = json.loads(rt.read_text(encoding="utf-8"))
for key in sorted(cfg.keys()):
    v = cfg[key]
    if isinstance(v, (str, int, float, bool)) or v is None:
        print(f"  {key} = {v}")
    else:
        print(f"  {key} = <{type(v).__name__}> keys={sorted(v.keys())[:8] if isinstance(v, dict) else ''}")