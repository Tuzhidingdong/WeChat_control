"""Reader process for repro_stdlib.py: hammers plain open/read of a file."""
from __future__ import annotations

import argparse
import json
import os
import time


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", required=True)
    parser.add_argument("--stop-file", required=True)
    parser.add_argument("--deadline-s", type=float, default=120.0)
    args = parser.parse_args()

    ok = 0
    errors = 0
    samples: list[str] = []
    iterations = 0
    started = time.monotonic()
    while time.monotonic() - started < args.deadline_s and not os.path.exists(args.stop_file):
        iterations += 1
        try:
            with open(args.target, "r", encoding="utf-8") as handle:
                handle.read()
            ok += 1
        except OSError as exc:
            errors += 1
            if len(samples) < 3:
                samples.append(f"winerror={getattr(exc, 'winerror', None)}: {exc}")

    print(json.dumps({"iterations": iterations, "ok": ok, "errors": errors, "samples": samples}, ensure_ascii=True))


if __name__ == "__main__":
    main()