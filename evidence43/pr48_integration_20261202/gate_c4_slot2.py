import json
import sys
from pathlib import Path

root = Path(r"E:\Agent\WeChat_issue26_qa")
sys.path.insert(0, str(root))
from scripts import opencode_cli_runner as cli
import scripts.run_autonomous as ra

target_job = "cli-67d7cd4908544bfb8b0c5cb228c32d1b"
print("=== C4: classify the Writer slot2 blocker with the MERGED code ===")
jp = root / "data" / "runtime" / "opencode" / "cli_jobs" / target_job / "job.json"
if not jp.is_file():
    print(f"{target_job}: job.json NOT FOUND")
else:
    rec = json.loads(jp.read_text(encoding="utf-8"))
    print(f"job.json: role={rec.get('role')} slot={rec.get('worker_slot')} model={rec.get('model_id')}")
    print(f"          state={rec.get('state')} input_signature={rec.get('input_signature')}")
    print(f"          artifact_path={rec.get('artifact_path')}")
    print(f"          result_path={rec.get('result_path')}")
    sidecar = root / "data" / "runtime" / "opencode" / "cli_jobs" / target_job / f"{target_job}.supervisor.json"
    if sidecar.is_file():
        sc = json.loads(sidecar.read_text(encoding="utf-8"))
        print(f"sidecar: schema={sc.get('schema_version')} pid={sc.get('supervisor_pid')} child={sc.get('child_pid')} "
              f"has_sup_token={'supervisor_start_token' in sc} has_child_token={'child_start_token' in sc}")
        print(f"         remote={sc.get('remote_state')} local={sc.get('local_state')}")
    obs = cli.inspect_cli_job_lifecycle(root, target_job)
    print(f"OBSERVED: state={obs.get('state')}")
    print(f"          reason={obs.get('reason')}")
    print(f"          artifact_ready={obs.get('artifact_ready')} result_path_ready={obs.get('result_path_ready')}")
    print(f"          final_text_sha256={obs.get('final_text_sha256')}")

print()
print("=== resolve resume arg (read-only) ===")
for arg in ("20261201T093908-a0f3579e", "20261201T093908-523ab243"):
    try:
        resolved = ra._resolve_resume_run_arg(arg)
        print(f"_resolve_resume_run_arg({arg!r}) -> {resolved}")
    except Exception as exc:
        print(f"_resolve_resume_run_arg({arg!r}) raised {type(exc).__name__}: {exc}")

print()
print("=== run_autonomous --help (first 60 lines) ===")
import subprocess
out = subprocess.run([sys.executable, "-X", "utf8", str(root / "scripts" / "run_autonomous.py"), "--help"],
                     cwd=str(root), capture_output=True, text=True, encoding="utf-8")
text = (out.stdout or "") + (out.stderr or "")
print("\n".join(text.splitlines()[:60]))
print("exit:", out.returncode)