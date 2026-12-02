import json
import sys
from pathlib import Path

root = Path(r"E:\Agent\WeChat_issue26_qa")
sys.path.insert(0, str(root))
from scripts import opencode_cli_runner as cli

jid = "cli-770465b46f6c44459d16e32c3115d6f2"
rec = json.loads((root / "data" / "runtime" / "opencode" / "cli_jobs" / jid / "job.json").read_text(encoding="utf-8"))
print("=== historical blocking job identity fields ===")
for k in ("role", "worker_slot", "model_id", "input_signature", "task_sha256", "agent_policy_sha256",
         "artifact_path", "requested_session_id", "final_text_sha256", "state"):
    print(f"  {k} = {rec.get(k)}")

print()
print("=== current environment values (read-only) ===")
for agent_file, label in (
    ("wechat-translator.md", "translator"),
    ("wechat-worker.md", "worker"),
):
    p = root / ".opencode" / "agents" / agent_file
    if p.is_file():
        try:
            print(f"  policy[{label}] agent_policy_sha256 = {cli._validate_worker_agent(p)}")
        except Exception as exc:
            print(f"  policy[{label}] -> {type(exc).__name__}: {exc}")
    else:
        print(f"  policy[{label}] file missing: {p}")

print()
print("=== note ===")
print("  request input_sha256 (from chunks_manifest) = a8422ce52bc86e7624db462f913b45b54120d0c880bfc9a6df4cad6ca7710f42")
print("  requested_session_id in current manifest attempt = ses_dce8b2912ffeJB4ds9FFT5kZCg")