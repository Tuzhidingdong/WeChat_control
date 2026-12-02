"""PR #50 Windows acceptance: atomic-integrity reader process (test D).

Continuously parses the shared state JSON while writers hammer it, counting
parse successes and failures. Stops when the stop file appears or the deadline
expires. Prints a JSON summary.

Usage:
  python stress_reader.py --root R --stop-file F --deadline-s S
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True)
    parser.add_argument("--stop-file", required=True)
    parser.add_argument("--deadline-s", type=float, default=60.0)
    args = parser.parse_args()

    state_path = os.path.join(
        args.root, "data", "runtime", "opencode", "model_selection_state.json"
    )

    parses_ok = 0
    json_decode_errors = 0
    unicode_decode_errors = 0
    os_errors = 0
    missing = 0
    odd_content = 0
    os_error_samples: list[str] = []
    json_error_samples: list[str] = []
    iterations = 0
    started = time.monotonic()
    stop = os.path.join(args.root, os.path.basename(args.stop_file))
    while True:
        now = time.monotonic()
        if now - started >= args.deadline_s:
            break
        if os.path.exists(stop):
            break
        iterations += 1
        try:
            with open(state_path, "r", encoding="utf-8") as handle:
                payload = json.load(handle)
            if payload.get("schema_version") == 1 and isinstance(payload.get("records"), dict):
                parses_ok += 1
            else:
                odd_content += 1
        except FileNotFoundError:
            missing += 1
        except json.JSONDecodeError as exc:
            json_decode_errors += 1
            if len(json_error_samples) < 3:
                json_error_samples.append(f"line {exc.lineno} col {exc.colno}: {exc.msg}")
        except UnicodeDecodeError as exc:
            unicode_decode_errors += 1
            if len(json_error_samples) < 3:
                json_error_samples.append(f"unicode: {exc.reason}")
        except OSError as exc:
            os_errors += 1
            if len(os_error_samples) < 3:
                os_error_samples.append(f"winerror={getattr(exc, 'winerror', None)} errno={exc.errno}: {exc}")

    print(json.dumps({
        "pid": os.getpid(),
        "iterations": iterations,
        "parses_ok": parses_ok,
        "json_decode_errors": json_decode_errors,
        "unicode_decode_errors": unicode_decode_errors,
        "os_errors": os_errors,
        "missing_before_first_write": missing,
        "odd_content": odd_content,
        "os_error_samples": os_error_samples,
        "json_error_samples": json_error_samples,
        "torn_reads": json_decode_errors + unicode_decode_errors + odd_content,
    }))


if __name__ == "__main__":
    main()