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
    command = [sys.executable, "-u", str(AUTONOMOUS)]
    environment = os.environ.copy()
    environment["PYTHONUTF8"] = "1"
    environment["NO_COLOR"] = "1"

    exit_code = 2
    launch_error = None
    try:
        with log_path.open("a", encoding="utf-8", newline="\n") as log:
            log.write(f"[Launcher] mode={args.mode} started_at={started_at}\n")
            log.write(f"[Launcher] python={Path(sys.executable).resolve()}\n")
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
                    if args.mode == "scheduled" and os.name == "nt"
                    else 0
                ),
            )
            assert process.stdout is not None
            for line in process.stdout:
                safe = _redact(line)
                log.write(safe)
                log.flush()
                if args.mode == "manual":
                    sys.stdout.write(safe)
                    sys.stdout.flush()
            exit_code = int(process.wait())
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
