"""PR #50 Windows acceptance: cross-process lock stress orchestrator.

Runs scenarios A (distinct scopes), B (same scope), C (profile isolation) and
checks scenario D (atomic integrity) via a concurrent reader process, for a
configurable number of rounds. All state lives under this stress directory,
never in the project's real data/runtime.

Usage:
  python stress_run.py --worktree W --rounds 3 [--stress-root R]
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
ROLE = "translator"
VERIFICATION = "translator_pdf_text_validation_artifact_provenance"
WORKER = os.path.join(HERE, "stress_worker.py")
READER = os.path.join(HERE, "stress_reader.py")


def spawn(cmd: list[str]) -> subprocess.Popen:
    return subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )


def collect(proc: subprocess.Popen, timeout_s: float) -> dict:
    try:
        out, err = proc.communicate(timeout=timeout_s)
        return {"exitcode": proc.returncode, "stdout": out, "stderr": err, "timed_out": False}
    except subprocess.TimeoutExpired:
        proc.kill()
        out, err = proc.communicate()
        return {"exitcode": proc.returncode, "stdout": out, "stderr": err, "timed_out": True}


def worker_cmd(root: str, worktree: str, task_scope: str, profile: str, model: str, writes: int, gap_ms: int) -> list[str]:
    return [
        sys.executable, WORKER,
        "--root", root,
        "--worktree", worktree,
        "--role", ROLE,
        "--task-scope", task_scope,
        "--profile", profile,
        "--model", model,
        "--writes", str(writes),
        "--gap-ms", str(gap_ms),
    ]


def run_workers(cmds: list[list[str]], timeout_s: float = 180.0) -> list[dict]:
    procs = [spawn(cmd) for cmd in cmds]
    results = [collect(proc, timeout_s) for proc in procs]
    parsed = []
    for result in results:
        payload = None
        try:
            for line in result["stdout"].splitlines():
                line = line.strip()
                if line.startswith("{"):
                    payload = json.loads(line)
                    break
        except json.JSONDecodeError:
            payload = None
        parsed.append({
            **result,
            "worker": payload,
            "stderr_tail": result["stderr"][-500:],
        })
    return parsed


def run_reader(root: str, deadline_s: float, enabled: bool = True) -> tuple[subprocess.Popen | None, str]:
    stop_file = os.path.join(root, "reader_stop.flag")
    if os.path.exists(stop_file):
        os.unlink(stop_file)
    if not enabled:
        return None, stop_file
    proc = spawn([sys.executable, READER, "--root", root, "--stop-file", stop_file, "--deadline-s", str(deadline_s)])
    return proc, stop_file


def stop_reader(proc: subprocess.Popen | None, stop_file: str) -> dict:
    if proc is None:
        return {"reader": None, "exitcode": None, "stdout": "", "stderr": "", "timed_out": False}
    with open(stop_file, "w", encoding="utf-8") as handle:
        handle.write("stop")
    result = collect(proc, 60.0)
    payload = None
    for line in result["stdout"].splitlines():
        line = line.strip()
        if line.startswith("{"):
            payload = json.loads(line)
            break
    return {**result, "reader": payload}


def state_files(root: str) -> list[str]:
    directory = os.path.join(root, "data", "runtime", "opencode")
    return sorted(glob.glob(os.path.join(directory, "*")))


def load_record(worktree: str, root: str, task_scope: str, profile: str = "default") -> dict | None:
    sys.path.insert(0, worktree)
    from scripts.model_selection_state import load_success_preference
    return load_success_preference(root, role=ROLE, task_scope=task_scope, profile_scope=profile)


def scenario_a(root: str, worktree: str, procs: int, writes: int, gap_ms: int, use_reader: bool = True) -> dict:
    cmds = [
        worker_cmd(root, worktree, f"stress_a_p{index}", "default", f"provider/stress-a-{index}", writes, gap_ms)
        for index in range(procs)
    ]
    reader_proc, stop_file = run_reader(root, 120.0, use_reader)
    started = time.perf_counter()
    workers = run_workers(cmds)
    reader = stop_reader(reader_proc, stop_file)
    elapsed = time.perf_counter() - started

    checks = {}
    for index, worker in enumerate(workers):
        checks[f"worker_{index}_exit0"] = worker["exitcode"] == 0 and not worker["timed_out"]
        payload = worker.get("worker") or {}
        checks[f"worker_{index}_all_writes_ok"] = payload.get("writes_ok") == writes and payload.get("writes_failed") == 0
    for index in range(procs):
        record = load_record(worktree, root, f"stress_a_p{index}")
        checks[f"scope_p{index}_preserved"] = (
            record is not None
            and record.get("model_id") == f"provider/stress-a-{index}"
            and record.get("success_count") == writes
        )
    reader_summary = reader.get("reader") or {}
    checks["reader_zero_torn_reads"] = (reader_summary.get("torn_reads") == 0) if reader_summary else True
    checks["reader_zero_odd_content"] = (reader_summary.get("odd_content") == 0) if reader_summary else True
    leftovers = [path for path in state_files(root) if path.endswith(".tmp") or ".tmp." in os.path.basename(path)]
    checks["no_tmp_leftovers"] = not leftovers
    return {
        "name": "A_distinct_scopes",
        "root": root,
        "procs": procs,
        "writes_per_proc": writes,
        "total_writes": procs * writes,
        "elapsed_s": round(elapsed, 3),
        "workers": workers,
        "reader": reader_summary,
        "tmp_leftovers": leftovers,
        "checks": checks,
        "all_passed": all(checks.values()),
    }


def scenario_b(root: str, worktree: str, procs: int, writes: int, gap_ms: int, use_reader: bool = True) -> dict:
    scope = "stress_b_shared"
    model = "provider/stress-b-shared"
    cmds = [worker_cmd(root, worktree, scope, "default", model, writes, gap_ms) for _ in range(procs)]
    reader_proc, stop_file = run_reader(root, 120.0, use_reader)
    started = time.perf_counter()
    workers = run_workers(cmds)
    reader = stop_reader(reader_proc, stop_file)
    elapsed = time.perf_counter() - started

    expected_count = procs * writes
    checks = {}
    for index, worker in enumerate(workers):
        checks[f"worker_{index}_exit0"] = worker["exitcode"] == 0 and not worker["timed_out"]
        payload = worker.get("worker") or {}
        checks[f"worker_{index}_all_writes_ok"] = payload.get("writes_ok") == writes and payload.get("writes_failed") == 0
    record = load_record(worktree, root, scope)
    checks["success_count_exact"] = record is not None and record.get("success_count") == expected_count
    checks["model_intact"] = record is not None and record.get("model_id") == model
    timestamp_ok = False
    if record is not None:
        try:
            datetime.fromisoformat(str(record["last_success_at"]).replace("Z", "+00:00"))
            timestamp_ok = True
        except (TypeError, ValueError):
            timestamp_ok = False
    checks["last_success_at_valid"] = timestamp_ok

    # Lock must be free again: one more write must succeed.
    release_proc = spawn(worker_cmd(root, worktree, "stress_b_release_probe", "default", "provider/stress-b-release", 1, 0))
    release = collect(release_proc, 60.0)
    payload = None
    for line in release["stdout"].splitlines():
        if line.strip().startswith("{"):
            payload = json.loads(line.strip())
            break
    checks["lock_released_post_run"] = (
        release["exitcode"] == 0 and not release["timed_out"] and payload is not None and payload.get("writes_ok") == 1
    )
    reader_summary = reader.get("reader") or {}
    checks["reader_zero_torn_reads"] = (reader_summary.get("torn_reads") == 0) if reader_summary else True
    leftovers = [path for path in state_files(root) if path.endswith(".tmp") or ".tmp." in os.path.basename(path)]
    checks["no_tmp_leftovers"] = not leftovers
    return {
        "name": "B_same_scope",
        "root": root,
        "procs": procs,
        "writes_per_proc": writes,
        "total_writes": expected_count,
        "elapsed_s": round(elapsed, 3),
        "final_success_count": (record or {}).get("success_count"),
        "workers": workers,
        "reader": reader_summary,
        "release_probe": release,
        "tmp_leftovers": leftovers,
        "checks": checks,
        "all_passed": all(checks.values()),
    }


def scenario_c(root: str, worktree: str, procs_per_profile: int, writes: int, gap_ms: int, use_reader: bool = True) -> dict:
    scope = "stress_c_profile"
    cmds = []
    plan = []
    for index in range(procs_per_profile):
        cmds.append(worker_cmd(root, worktree, scope, "research_subscription", "provider/stress-research", writes, gap_ms))
        plan.append(("research_subscription", "provider/stress-research"))
    for index in range(procs_per_profile):
        cmds.append(worker_cmd(root, worktree, scope, "guoke_lowcarbon", "provider/stress-guoke", writes, gap_ms))
        plan.append(("guoke_lowcarbon", "provider/stress-guoke"))

    reader_proc, stop_file = run_reader(root, 120.0, use_reader)
    started = time.perf_counter()
    workers = run_workers(cmds)
    reader = stop_reader(reader_proc, stop_file)
    elapsed = time.perf_counter() - started

    checks = {}
    for index, worker in enumerate(workers):
        checks[f"worker_{index}_exit0"] = worker["exitcode"] == 0 and not worker["timed_out"]
        payload = worker.get("worker") or {}
        checks[f"worker_{index}_all_writes_ok"] = payload.get("writes_ok") == writes and payload.get("writes_failed") == 0
    research = load_record(worktree, root, scope, "research_subscription")
    guoke = load_record(worktree, root, scope, "guoke_lowcarbon")
    checks["research_model_isolated"] = (
        research is not None
        and research.get("model_id") == "provider/stress-research"
        and research.get("success_count") == procs_per_profile * writes
    )
    checks["guoke_model_isolated"] = (
        guoke is not None
        and guoke.get("model_id") == "provider/stress-guoke"
        and guoke.get("success_count") == procs_per_profile * writes
    )
    checks["profiles_not_crossed"] = research is not None and guoke is not None and research.get("model_id") != guoke.get("model_id")
    reader_summary = reader.get("reader") or {}
    checks["reader_zero_torn_reads"] = (reader_summary.get("torn_reads") == 0) if reader_summary else True
    leftovers = [path for path in state_files(root) if path.endswith(".tmp") or ".tmp." in os.path.basename(path)]
    checks["no_tmp_leftovers"] = not leftovers
    return {
        "name": "C_profile_isolation",
        "root": root,
        "procs": procs_per_profile * 2,
        "writes_per_proc": writes,
        "total_writes": procs_per_profile * 2 * writes,
        "elapsed_s": round(elapsed, 3),
        "research_record": research,
        "guoke_record": guoke,
        "workers": workers,
        "reader": reader_summary,
        "tmp_leftovers": leftovers,
        "checks": checks,
        "all_passed": all(checks.values()),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--worktree", required=True)
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--stress-root", default=os.path.join(HERE, "runs"))
    parser.add_argument("--a-procs", type=int, default=8)
    parser.add_argument("--a-writes", type=int, default=5)
    parser.add_argument("--b-procs", type=int, default=4)
    parser.add_argument("--b-writes", type=int, default=10)
    parser.add_argument("--c-procs", type=int, default=2)
    parser.add_argument("--c-writes", type=int, default=5)
    parser.add_argument("--gap-ms", type=int, default=5)
    parser.add_argument("--skip-reader", action="store_true", help="disable the concurrent integrity reader (control group)")
    args = parser.parse_args()
    use_reader = not args.skip_reader

    report = {
        "started_at": datetime.now(timezone.utc).isoformat(),
        "worktree": args.worktree,
        "python": sys.executable,
        "python_version": sys.version,
        "os_name": os.name,
        "reader_enabled": use_reader,
        "rounds": [],
    }
    overall = True
    for round_index in range(1, args.rounds + 1):
        round_root = os.path.join(args.stress_root, f"round_{round_index}")
        os.makedirs(round_root, exist_ok=True)
        entry = {"round": round_index, "scenarios": []}
        for scenario, root_name, procs, writes in (
            ("a", "a", args.a_procs, args.a_writes),
            ("b", "b", args.b_procs, args.b_writes),
            ("c", "c", args.c_procs, args.c_writes),
        ):
            root = os.path.join(round_root, root_name)
            if scenario == "a":
                result = scenario_a(root, args.worktree, procs, writes, args.gap_ms, use_reader)
            elif scenario == "b":
                result = scenario_b(root, args.worktree, procs, writes, args.gap_ms, use_reader)
            else:
                result = scenario_c(root, args.worktree, procs, writes, args.gap_ms, use_reader)
            failed = [name for name, ok in result["checks"].items() if not ok]
            print(
                f"round {round_index} {result['name']}: "
                f"procs={result['procs']} writes={result['total_writes']} "
                f"elapsed={result['elapsed_s']}s passed={result['all_passed']} "
                f"failed_checks={failed}"
            )
            entry["scenarios"].append(result)
            overall = overall and result["all_passed"]
        report["rounds"].append(entry)

    report["finished_at"] = datetime.now(timezone.utc).isoformat()
    report["overall_passed"] = overall
    out_path = os.path.join(HERE, "stress_report.json")
    with open(out_path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
    print(f"OVERALL: {'PASS' if overall else 'FAIL'}  report={out_path}")
    sys.exit(0 if overall else 1)


if __name__ == "__main__":
    main()