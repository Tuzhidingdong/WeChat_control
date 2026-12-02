"""PR #50 Windows acceptance: pure-stdlib control reproduction.

Same os.replace-vs-concurrent-reader interaction using only the Python
standard library (no repository code involved). Demonstrates that the observed
write failures under a concurrent reader are Windows file-sharing semantics,
not logic inside PR #50.

Usage:
  python repro_stdlib.py --root R --attempts 200
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))


def reader_proc(target: str, stop_file: str, deadline: float) -> list[str]:
    return [sys.executable, os.path.join(HERE, "stdlib_reader.py"), "--target", target,
            "--stop-file", stop_file, "--deadline-s", str(deadline)]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True)
    parser.add_argument("--attempts", type=int, default=200)
    parser.add_argument("--gap-ms", type=int, default=2)
    args = parser.parse_args()

    target = os.path.join(args.root, "plain_state.json")
    with open(target, "w", encoding="utf-8") as handle:
        json.dump({"schema_version": 1, "records": {}}, handle)

    stop_file = os.path.join(args.root, "reader_stop.flag")
    if os.path.exists(stop_file):
        os.unlink(stop_file)
    reader = subprocess.Popen(
        reader_proc(target, stop_file, 120.0),
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
    )

    replace_errors: list[dict] = []
    started = time.perf_counter()
    for index in range(args.attempts):
        payload = {"schema_version": 1, "records": {f"k{index}": {"n": index}}}
        try:
            fd, temporary = tempfile.mkstemp(prefix=".repro.", suffix=".tmp", dir=args.root)
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
                json.dump(payload, stream)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, target)
        except OSError as exc:
            replace_errors.append({
                "winerror": getattr(exc, "winerror", None),
                "errno": exc.errno,
                "strerror": exc.strerror,
            })
        time.sleep(args.gap_ms / 1000.0)
    elapsed = time.perf_counter() - started

    with open(stop_file, "w", encoding="utf-8") as handle:
        handle.write("stop")
    out, _err = reader.communicate(timeout=60)
    reader_summary = None
    for line in out.splitlines():
        if line.strip().startswith("{"):
            reader_summary = json.loads(line.strip())

    print(json.dumps({
        "attempts": args.attempts,
        "replace_errors": len(replace_errors),
        "replace_error_samples": replace_errors[:5],
        "elapsed_s": round(elapsed, 3),
        "reader": reader_summary,
    }, ensure_ascii=True))


if __name__ == "__main__":
    main()