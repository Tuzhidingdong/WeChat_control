"""PR #50 Windows acceptance: stress-test child process.

Performs N verified record_model_success writes against an isolated temporary
state root. Prints a single JSON summary line on stdout.

Usage:
  python stress_worker.py --root R --role R --task-scope S --profile P
      --model M --writes N [--gap-ms G] [--worktree W]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

VERIFICATION = {
    "translator": "translator_pdf_text_validation_artifact_provenance",
    "writer": "writer_artifact_receipt_content_structure",
    "reviewer": "reviewer_structured_report_hash_validation",
}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True)
    parser.add_argument("--role", default="translator")
    parser.add_argument("--task-scope", required=True)
    parser.add_argument("--profile", default="default")
    parser.add_argument("--model", required=True)
    parser.add_argument("--writes", type=int, default=1)
    parser.add_argument("--gap-ms", type=int, default=5)
    parser.add_argument("--worktree", required=True)
    args = parser.parse_args()

    sys.path.insert(0, args.worktree)
    from scripts.model_selection_state import record_model_success

    ok = 0
    failed = 0
    max_ms = 0.0
    error = None
    for i in range(args.writes):
        started = time.perf_counter()
        try:
            result = record_model_success(
                args.root,
                role=args.role,
                task_scope=args.task_scope,
                profile_scope=args.profile,
                model_id=args.model,
                verification_category=VERIFICATION[args.role],
                verified=True,
                catalog_snapshot_sha256="c" * 64,
                policy_fingerprint="d" * 64,
            )
        except Exception as exc:  # noqa: BLE001 - report and fail loudly
            result = False
            error = f"{type(exc).__name__}: {exc}"
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        max_ms = max(max_ms, elapsed_ms)
        if result:
            ok += 1
        else:
            failed += 1
            if error is None:
                error = "record_model_success returned False"
        if args.gap_ms:
            time.sleep(args.gap_ms / 1000.0)

    print(json.dumps({
        "pid": os.getpid(),
        "task_scope": args.task_scope,
        "profile": args.profile,
        "model": args.model,
        "writes_requested": args.writes,
        "writes_ok": ok,
        "writes_failed": failed,
        "max_write_ms": round(max_ms, 2),
        "error": error,
    }))


if __name__ == "__main__":
    main()