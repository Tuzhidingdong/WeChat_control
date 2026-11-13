"""Windows entry point for the independent WeChat draft controller."""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
AUTONOMOUS = ROOT / "scripts" / "run_autonomous.py"
LOG_ROOT = ROOT / "logs" / "launcher"
PREFLIGHT_LAST = ROOT / "data" / "autonomous_runs" / "preflight_last.json"


def _redact(value: str) -> str:
    value = re.sub(
        r"(?i)(access_token|refresh_token|appsecret|app_secret|cookie|authorization|token)(\s*[=:]\s*)[^&\s,;]+",
        r"\1\2[REDACTED]",
        str(value or ""),
    )
    return re.sub(r"(?i)(Bearer\s+)[A-Za-z0-9._~+/=-]+", r"\1[REDACTED]", value)


def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, path)


def _latest_controller_manifest(since_epoch: float) -> tuple[Path | None, dict[str, Any]]:
    root = ROOT / "data" / "autonomous_runs"
    if not root.is_dir():
        return None, {}
    candidates = sorted(
        (
            path for path in root.glob("**/controller_manifest.json")
            if path.stat().st_mtime >= since_epoch - 2.0
        ),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )
    for path in candidates:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        return path, payload
    return None, {}


def _tail(path: Path, lines: int = 80) -> str:
    try:
        content = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return "\n".join(_redact(line) for line in content[-lines:])


def _run_streaming(command: list[str], log_path: Path, mode: str, started_at: str) -> int:
    environment = os.environ.copy()
    environment["PYTHONUTF8"] = "1"
    environment["NO_COLOR"] = "1"
    exit_code = 2
    with log_path.open("a", encoding="utf-8", newline="\n") as log:
        log.write(f"[Launcher] mode={mode} started_at={started_at}\n")
        log.write(f"[Launcher] python={Path(sys.executable).resolve()}\n")
        log.write(f"[Launcher] command={' '.join(command)}\n")
        log.flush()
        process = subprocess.Popen(
            command,
            cwd=str(ROOT),
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            creationflags=(
                getattr(subprocess, "CREATE_NO_WINDOW", 0)
                if mode == "scheduled" and os.name == "nt"
                else 0
            ),
        )
        assert process.stdout is not None
        for line in process.stdout:
            safe = _redact(line)
            log.write(safe)
            log.flush()
            if mode == "manual":
                sys.stdout.write(safe)
                sys.stdout.flush()
        exit_code = int(process.wait())
    return exit_code


def _load_preflight_report() -> dict[str, Any]:
    try:
        if PREFLIGHT_LAST.is_file():
            payload = json.loads(PREFLIGHT_LAST.read_text(encoding="utf-8"))
            return payload if isinstance(payload, dict) else {}
    except Exception:
        return {}
    return {}


def _print_manual_plan(preflight: dict[str, Any]) -> None:
    print("\n=== WeChat Drafts Preflight / Execution Plan ===")
    accounts = preflight.get("accounts", {}) if isinstance(preflight.get("accounts"), dict) else {}
    sessions = preflight.get("wechat_sessions", {}) if isinstance(preflight.get("wechat_sessions"), dict) else {}
    runtime = preflight.get("runtime", {}) if isinstance(preflight.get("runtime"), dict) else {}
    collection_assets = preflight.get("collection_assets", {}) if isinstance(preflight.get("collection_assets"), dict) else {}
    print(f"Project: {preflight.get('project_root', str(ROOT))}")
    print(f"Accounts: {', '.join(accounts.keys()) or 'unknown'}")
    for key, info in accounts.items():
        label = info.get("label", key) if isinstance(info, dict) else key
        session = sessions.get(key, "unknown")
        cols = collection_assets.get(key, {}) if isinstance(collection_assets, dict) else {}
        col_count = cols.get("validated_collection_count") if isinstance(cols, dict) else "?"
        print(f"  - {key} ({label}): session={session}, collections={col_count}, transport={info.get('draft_transport') if isinstance(info, dict) else 'unknown'}")
    edge = runtime.get("edge", {}) if isinstance(runtime, dict) else {}
    print(f"Edge CDP: endpoint={edge.get('endpoint', 'default')} available={edge.get('available', True)} mode={edge.get('connection_mode', 'edge_cdp_existing_browser')}")
    print(f"OpenCode CLI: {runtime.get('opencode_cli', {}).get('version') if isinstance(runtime.get('opencode_cli'), dict) else runtime.get('opencode_cli')}")
    print(f"Model catalog source: {preflight.get('model_catalog_source')}")
    print(f"Model catalog SHA256: {preflight.get('model_catalog_sha256')}")
    print(f"Paid fallback enabled: {preflight.get('paid_fallback_enabled')}")
    print(f"Publication enabled: {preflight.get('publication_enabled')}")
    model_order = preflight.get("model_order", {}) if isinstance(preflight.get("model_order"), dict) else {}
    for role in ("translator", "writer", "reviewer"):
        models = model_order.get(role, [])
        print(f"  - Worker role {role}: candidate models={models}")
    print("Cost estimate: zero-cost/authorized models are selected by policy; exact per-call cost depends on runtime catalog pricing and token usage. No paid fallback is enabled by autonomous policy.")
    print("Worker dispatch permission: only governed OpenCode CLI jobs under current project policy; no publish/schedule/mass-send actions.")
    print("Task status: preflight passed; no draft has been created yet.")
    print("Draft safety: draft creation and collection assignment only, with post-save read-back verification. No publication/mass-send.")
    print("================================================\n")


def _confirm_worker_dispatch() -> bool:
    """Require explicit confirmation before any real Worker dispatch in manual mode."""
    if not sys.stdin.isatty():
        print("[Launcher] Non-interactive stdin: cannot obtain explicit Worker-dispatch confirmation.", file=sys.stderr)
        return False
    print("Real OpenCode Worker dispatch may start after confirmation (as authorized by project policy).")
    answer = input("Type YES to start the full draft workflow now, or anything else to cancel: ").strip()
    return answer == "YES"


def main() -> int:
    parser = argparse.ArgumentParser(description="Start the independent WeChat draft workflow.")
    parser.add_argument("--mode", choices=("manual", "scheduled"), default="manual")
    args = parser.parse_args()

    if not AUTONOMOUS.is_file():
        print(f"Controller entry point is missing: {AUTONOMOUS}", file=sys.stderr)
        return 2
    LOG_ROOT.mkdir(parents=True, exist_ok=True)
    run_stamp = datetime.now().astimezone().strftime("%Y%m%dT%H%M%S")
    log_path = LOG_ROOT / f"{run_stamp}-{os.getpid()}.log"
    started_epoch = time.time()
    started_at = datetime.now().astimezone().isoformat(timespec="seconds")

    exit_code = 2
    launch_error = None
    try:
        # Manual flow: run full checks first and require explicit confirmation before Worker dispatch.
        if args.mode == "manual":
            preflight_cmd = [sys.executable, "-u", str(AUTONOMOUS), "--preflight-only"]
            print("[Launcher] Running preflight checks (Python/OpenCode/runtime/Edge CDP/accounts/collections/models/workers)...")
            preflight_code = _run_streaming(preflight_cmd, log_path, "manual", started_at)
            preflight = _load_preflight_report()
            if preflight_code != 0 or preflight.get("status") != "PREFLIGHT_PASSED":
                print(f"[Launcher] PREFLIGHT FAILED. Report: {PREFLIGHT_LAST}", file=sys.stderr)
                exit_code = preflight_code or 2
            else:
                _print_manual_plan(preflight)
                if not _confirm_worker_dispatch():
                    print("[Launcher] Cancelled by user before Worker dispatch. No draft workflow was started.")
                    _atomic_json(LOG_ROOT / "latest_run.json", {
                        "schema_version": 1, "mode": args.mode, "started_at": started_at,
                        "finished_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                        "exit_code": 1, "success": False, "controller_status": "CANCELLED_BEFORE_DISPATCH",
                        "launcher_log": str(log_path), "preflight_report": str(PREFLIGHT_LAST),
                    })
                    return 1
                print("[Launcher] Confirmation received. Starting full draft workflow...")
                command = [sys.executable, "-u", str(AUTONOMOUS)]
                exit_code = _run_streaming(command, log_path, "manual", started_at)
        else:
            command = [sys.executable, "-u", str(AUTONOMOUS)]
            exit_code = _run_streaming(command, log_path, args.mode, started_at)
    except Exception as exc:
        launch_error = _redact(f"{type(exc).__name__}: {exc}")
        exit_code = 2

    finished_at = datetime.now().astimezone().isoformat(timespec="seconds")
    manifest_path, manifest = _latest_controller_manifest(started_epoch)
    controller_status = str(manifest.get("status") or "NOT_STARTED")
    run_dir = str(manifest_path.parent) if manifest_path else None
    success = exit_code == 0 and controller_status == "COMPLETED"

    latest = {
        "schema_version": 1,
        "mode": args.mode,
        "started_at": started_at,
        "finished_at": finished_at,
        "exit_code": exit_code,
        "success": success,
        "controller_status": controller_status,
        "controller_run_id": manifest.get("controller_run_id"),
        "controller_run_dir": run_dir,
        "controller_manifest": str(manifest_path) if manifest_path else None,
        "launcher_log": str(log_path),
        "python_executable": str(Path(sys.executable).resolve()),
        "launch_error": launch_error,
        "preflight_report": str(PREFLIGHT_LAST),
    }
    _atomic_json(LOG_ROOT / "latest_run.json", latest)

    if not success:
        error_lines = [
            "WECHAT DRAFT AUTOMATION FAILED",
            f"Mode: {args.mode}",
            f"Started: {started_at}",
            f"Finished: {finished_at}",
            f"Exit code: {exit_code}",
            f"Controller status: {controller_status}",
        ]
        if latest.get("controller_run_id"):
            error_lines.append(f"Controller run ID: {latest['controller_run_id']}")
        if run_dir:
            error_lines.append(f"Controller run directory: {run_dir}")
        error_lines.append(f"Launcher log: {log_path}")
        error_lines.append(f"Preflight report: {PREFLIGHT_LAST}")
        if launch_error:
            error_lines.append(f"Launcher error: {launch_error}")
        tail = _tail(log_path)
        if tail:
            error_lines.extend(["", "---- Sanitized log tail ----", tail])
        (LOG_ROOT / "latest_error.txt").write_text(
            "\n".join(error_lines) + "\n", encoding="utf-8"
        )
        print(f"[Launcher] FAILED. Diagnostics: {LOG_ROOT / 'latest_error.txt'}", file=sys.stderr)
    else:
        (LOG_ROOT / "latest_error.txt").unlink(missing_ok=True)
        print(f"[Launcher] SUCCESS. Both account runs completed. Log: {log_path}")

    return exit_code if exit_code else (0 if success else 2)


if __name__ == "__main__":
    raise SystemExit(main())
