"""PR #50 Windows acceptance: instrumented minimal reproduction.

Runs record_model_success in-process while a concurrent reader hammers the
state file, with os.replace wrapped to capture the underlying OSError.

Usage:
  python repro_instrumented.py --worktree W --root R --attempts 200
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
READER = os.path.join(HERE, "stress_reader.py")
CATEGORY = "translator_pdf_text_validation_artifact_provenance"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--worktree", required=True)
    parser.add_argument("--root", required=True)
    parser.add_argument("--attempts", type=int, default=200)
    parser.add_argument("--gap-ms", type=int, default=2)
    args = parser.parse_args()

    sys.path.insert(0, args.worktree)
    import scripts.model_selection_state as mss
    import scripts  # noqa: F401  (ensure package import side effects match worker)

    replace_log: list[dict] = []
    original_replace = os.replace

    def instrumented_replace(source: str, target: str) -> str:
        try:
            return original_replace(source, target)
        except OSError as exc:
            replace_log.append({
                "source": str(source),
                "target": str(target),
                "winerror": getattr(exc, "winerror", None),
                "errno": exc.errno,
                "strerror": exc.strerror,
                "message": str(exc),
            })
            raise

    os.replace = instrumented_replace

    # Seed one record so the reader sees a real file from the start.
    seed = mss.record_model_success(
        args.root,
        role="translator",
        task_scope="repro_seed",
        model_id="provider/repro-seed",
        verification_category=CATEGORY,
        verified=True,
        catalog_snapshot_sha256="c" * 64,
        policy_fingerprint="d" * 64,
    )
    os.replace = original_replace

    stop_file = os.path.join(args.root, "reader_stop.flag")
    if os.path.exists(stop_file):
        os.unlink(stop_file)
    reader = subprocess.Popen(
        [sys.executable, READER, "--root", args.root, "--stop-file", stop_file, "--deadline-s", "120"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
    )

    os.replace = instrumented_replace
    failures = 0
    started = time.perf_counter()
    for index in range(args.attempts):
        ok = mss.record_model_success(
            args.root,
            role="translator",
            task_scope="repro_scope",
            model_id="provider/repro-model",
            verification_category=CATEGORY,
            verified=True,
            catalog_snapshot_sha256="c" * 64,
            policy_fingerprint="d" * 64,
        )
        if not ok:
            failures += 1
        time.sleep(args.gap_ms / 1000.0)
    elapsed = time.perf_counter() - started
    os.replace = original_replace

    with open(stop_file, "w", encoding="utf-8") as handle:
        handle.write("stop")
    out, _err = reader.communicate(timeout=60)
    reader_summary = None
    for line in out.splitlines():
        if line.strip().startswith("{"):
            reader_summary = json.loads(line.strip())

    print(json.dumps({
        "seed_write_ok": seed,
        "attempts": args.attempts,
        "silent_failures": failures,
        "replace_errors": len(replace_log),
        "replace_error_samples": replace_log[:5],
        "elapsed_s": round(elapsed, 3),
        "reader": reader_summary,
    }, ensure_ascii=True))


if __name__ == "__main__":
    main()