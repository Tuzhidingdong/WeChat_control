"""Direct OpenCode CLI process adapter.

This module deliberately has no dependency on Antigravity, MCP, or a separate
Worker service. It exposes a local CLIENT interface while each Worker executes
as an ordinary OpenCode CLI subprocess.
"""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import sys
import shutil
import subprocess
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MINIMUM_CLI_VERSION = (2, 2, 5)
AGENT_ID = "wechat-worker"
TERMINAL_STATES = {"completed", "failed", "interrupted"}
_JOB_ID_RE = re.compile(r"^cli-[0-9a-f]{32}$")
_VERSION_RE = re.compile(r"(?<!\d)(\d+)\.(\d+)\.(\d+)(?!\d)")
_EXPECTED_AGENT_RULES = (
    ("*", "*", "deny"),
    ("read", "*", "allow"),
    ("glob", "*", "allow"),
    ("external_directory", "*", "deny"),
    ("read", "config/accounts.json", "deny"),
    ("read", "config/browser.json", "deny"),
    ("read", "data/runtime/opencode/**", "deny"),
    ("read", ".git/**", "deny"),
    ("read", "data/browser-profiles/**", "deny"),
    ("read", ".env", "deny"),
    ("read", ".env.*", "deny"),
    ("read", "**/.env", "deny"),
    ("read", "**/.env.*", "deny"),
)


class OpenCodeCLIError(RuntimeError):
    """Raised when the local OpenCode CLI cannot safely execute a Worker."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def _atomic_text(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(value)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def _redact(value: str) -> str:
    value = re.sub(
        r"(?i)(access_token|appsecret|app_secret|cookie|authorization|token)(\s*[=:]\s*)[^&\s,;]+",
        r"\1\2[REDACTED]",
        value or "",
    )
    value = re.sub(r"(?i)(Bearer\s+)[A-Za-z0-9._~+/=-]+", r"\1[REDACTED]", value)
    return value


def resolve_cli() -> str | None:
    configured = os.environ.get("OPENCODE_CLI_PATH", "").strip().strip('"')
    if configured:
        candidate = Path(configured).expanduser()
        return str(candidate.resolve()) if candidate.is_file() else None
    return shutil.which("opencode")


def cli_model_id(model_id: str) -> str:
    """Translate the Go catalogue ID into OpenCode's provider/model notation."""
    value = str(model_id or "").strip()
    if not value:
        raise ValueError("Worker model_id is empty.")
    if value.startswith("opencode-go/"):
        return value
    if "/" in value:
        raise ValueError(
            f"Go catalogue model ID must be unqualified or start with opencode-go/: {value}"
        )
    return f"opencode-go/{value}"


def _command(executable: str, arguments: list[str]) -> list[str]:
    path = Path(executable)
    if os.name == "nt" and path.suffix.lower() in {".cmd", ".bat"}:
        command_line = subprocess.list2cmdline([str(path), *arguments])
        return [os.environ.get("COMSPEC", "cmd.exe"), "/d", "/s", "/c", command_line]
    return [str(path), *arguments]


def _run_capture(
    executable: str, arguments: list[str], timeout: int = 30, cwd: str | Path | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        _command(executable, arguments),
        cwd=str(cwd) if cwd is not None else None,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
    )


def preflight(project_root: str | Path) -> dict[str, Any]:
    """Check CLI version, automation flags, Go authentication and project Agent."""
    root = Path(project_root).resolve()
    executable = resolve_cli()
    if not executable:
        raise OpenCodeCLIError(
            "OpenCode CLI was not found on PATH. Install it or set OPENCODE_CLI_PATH."
        )

    version_result = _run_capture(executable, ["--version"])
    if version_result.returncode != 0:
        raise OpenCodeCLIError(
            "OpenCode CLI version check failed: " + _redact(version_result.stderr[-1200:])
        )
    version_match = _VERSION_RE.search(version_result.stdout + " " + version_result.stderr)
    if not version_match:
        raise OpenCodeCLIError("Could not parse the OpenCode CLI version.")
    version = tuple(int(part) for part in version_match.groups())
    if version < MINIMUM_CLI_VERSION:
        raise OpenCodeCLIError(
            f"OpenCode CLI {version_match.group(0)} is too old; "
            f"version {'.'.join(map(str, MINIMUM_CLI_VERSION))} or newer is required."
        )

    help_result = _run_capture(executable, ["run", "--help"])
    if help_result.returncode != 0:
        raise OpenCodeCLIError(
            "OpenCode run --help failed: " + _redact(help_result.stderr[-1200:])
        )
    help_text = help_result.stdout + "\n" + help_result.stderr
    required_flags = ("--format", "--model", "--agent", "--file", "--standalone")
    missing = [flag for flag in required_flags if flag not in help_text]
    if missing:
        raise OpenCodeCLIError(
            "OpenCode CLI is missing required automation flags: " + ", ".join(missing)
        )

    agent_path = root / ".opencode" / "agents" / f"{AGENT_ID}.md"
    if not agent_path.is_file():
        raise OpenCodeCLIError(f"Required restricted Worker Agent is missing: {agent_path}")
    agent_policy_sha256 = _validate_worker_agent(agent_path)

    auth_result = _run_capture(executable, ["auth", "list", "--format", "json"])
    if auth_result.returncode != 0:
        raise OpenCodeCLIError(
            "Could not read OpenCode authentication status: "
            + _redact(auth_result.stderr[-1200:])
        )
    try:
        auth_payload = json.loads(auth_result.stdout or "[]")
    except json.JSONDecodeError as exc:
        raise OpenCodeCLIError(
            "OpenCode auth list did not return valid JSON; refusing to guess provider readiness."
        ) from exc
    auth_text = json.dumps(auth_payload, ensure_ascii=False).casefold()
    if "opencode-go" not in auth_text:
        raise OpenCodeCLIError(
            "OpenCode Go is not present in the CLI authentication list. "
            "Connect the existing OpenCode Go account once in OpenCode, then retry."
        )

    return {
        "engine": "opencode_cli",
        "executable": str(Path(executable).resolve()) if Path(executable).exists() else executable,
        "version": version_match.group(0),
        "provider": "opencode-go",
        "provider_auth_configured": True,
        "provider_auth_live_verified": False,
        "agent_id": AGENT_ID,
        "agent_path": str(agent_path),
        "agent_policy_sha256": agent_policy_sha256,
        "standalone": True,
        "structured_output": "jsonl",
        "minimum_version": ".".join(map(str, MINIMUM_CLI_VERSION)),
    }


def _validate_worker_agent(agent_path: Path) -> str:
    """Fail closed unless the project Agent has the exact approved read-only policy."""
    try:
        raw = agent_path.read_bytes()
        content = raw.decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise OpenCodeCLIError(f"Restricted Worker Agent is unreadable: {agent_path}") from exc
    match = re.match(r"\A---\s*\r?\n(.*?)\r?\n---(?:\s*\r?\n|$)", content, re.DOTALL)
    if not match:
        raise OpenCodeCLIError("Restricted Worker Agent has no valid YAML frontmatter.")
    frontmatter = match.group(1)
    if not re.search(r"(?m)^mode:\s*primary\s*$", frontmatter):
        raise OpenCodeCLIError("Restricted Worker Agent must use mode: primary.")
    rules = tuple(
        (action, resource, effect)
        for action, resource, effect in re.findall(
            r'(?m)^  - action: "([^"]+)"\r?\n    resource: "([^"]+)"\r?\n    effect: (allow|deny|ask)\s*

def _read_events(path: Path) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    if not path.is_file():
        return events
    try:
        with path.open("r", encoding="utf-8", errors="replace") as stream:
            for line in stream:
                line = line.strip()
                if not line:
                    continue
                try:
                    value = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(value, dict):
                    events.append(value)
    except OSError:
        return []
    return events


def _session_id(events: list[dict[str, Any]]) -> str | None:
    for event in events:
        value = event.get("sessionID") or event.get("session_id") or event.get("sessionId")
        if isinstance(value, str) and value.startswith("ses_"):
            return value
    return None


def _final_text(events: list[dict[str, Any]]) -> str:
    texts = []
    for event in events:
        if event.get("type") != "text":
            continue
        part = event.get("part")
        value = part.get("text") if isinstance(part, dict) else None
        if isinstance(value, str) and value.strip():
            texts.append(value)
    return texts[-1].strip() if texts else ""


def _usage(events: list[dict[str, Any]]) -> dict[str, Any]:
    totals = {
        "input_tokens": 0,
        "output_tokens": 0,
        "reasoning_tokens": 0,
        "cache_read_tokens": 0,
        "cache_write_tokens": 0,
        "cost_usd": 0.0,
    }
    found = False
    finish_count = 0
    finished_events = [event for event in events if event.get("type") == "step_finish"]
    selected_events = finished_events or [event for event in events if event.get("type") == "result"]
    for event in selected_events:
        part = event.get("part") if isinstance(event.get("part"), dict) else event
        tokens = part.get("tokens") if isinstance(part.get("tokens"), dict) else {}
        cache = tokens.get("cache") if isinstance(tokens.get("cache"), dict) else {}
        for source, target in (
            ("input", "input_tokens"),
            ("output", "output_tokens"),
            ("reasoning", "reasoning_tokens"),
        ):
            value = tokens.get(source)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                totals[target] += int(value)
                found = True
        for source, target in (("read", "cache_read_tokens"), ("write", "cache_write_tokens")):
            value = cache.get(source)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                totals[target] += int(value)
                found = True
        cost = part.get("cost")
        if isinstance(cost, (int, float)) and not isinstance(cost, bool):
            totals["cost_usd"] += float(cost)
            found = True
        if event.get("type") == "step_finish":
            finish_count += 1
    if not found:
        return {}
    totals["finish_event_count"] = finish_count
    return totals


def _terminal_reason(events: list[dict[str, Any]]) -> str | None:
    reasons = []
    for event in events:
        if event.get("type") == "step_finish":
            part = event.get("part") if isinstance(event.get("part"), dict) else {}
            reason = part.get("reason")
            if isinstance(reason, str):
                reasons.append(reason.casefold())
    return reasons[-1] if reasons else None



def _session_export_summary(
    executable: str, session_id: str | None, project_root: Path | None = None
) -> dict[str, Any]:
    """Read authoritative final assistant state and session usage without persisting a transcript."""
    if not session_id or not session_id.startswith("ses_"):
        return {}
    try:
        exported = _run_capture(
            executable, ["session", "export", session_id], timeout=45, cwd=project_root
        )
        if exported.returncode != 0:
            return {}
        payload = json.loads(exported.stdout or "{}")
    except (subprocess.TimeoutExpired, OSError, json.JSONDecodeError):
        return {}
    if not isinstance(payload, dict):
        return {}

    session_info = payload.get("info") if isinstance(payload.get("info"), dict) else {}
    messages = payload.get("messages") if isinstance(payload.get("messages"), list) else []
    assistant_messages = []
    for message in messages:
        if not isinstance(message, dict):
            continue
        info = message.get("info") if isinstance(message.get("info"), dict) else message
        if info.get("role") != "assistant":
            continue
        parts = message.get("parts") if isinstance(message.get("parts"), list) else []
        text_parts = [
            part.get("text")
            for part in parts
            if isinstance(part, dict) and part.get("type") == "text"
            and isinstance(part.get("text"), str)
        ]
        assistant_messages.append({
            "text": "\n".join(text_parts).strip(),
            "finish": info.get("finish"),
            "tokens": info.get("tokens") if isinstance(info.get("tokens"), dict) else {},
            "cost": info.get("cost"),
            "error": info.get("error"),
        })

    final_message = next(
        (message for message in reversed(assistant_messages) if message.get("text")),
        assistant_messages[-1] if assistant_messages else {},
    )
    usage = {}
    session_tokens = session_info.get("tokens")
    if isinstance(session_tokens, dict):
        usage = {
            "input_tokens": session_tokens.get("input", 0),
            "output_tokens": session_tokens.get("output", 0),
            "reasoning_tokens": session_tokens.get("reasoning", 0),
            "cache_read_tokens": (
                session_tokens.get("cache", {}).get("read", 0)
                if isinstance(session_tokens.get("cache"), dict) else 0
            ),
            "cache_write_tokens": (
                session_tokens.get("cache", {}).get("write", 0)
                if isinstance(session_tokens.get("cache"), dict) else 0
            ),
            "cost_usd": session_info.get("cost", 0.0),
            "usage_source": "session_export",
        }
    elif assistant_messages:
        totals = {
            "input_tokens": 0, "output_tokens": 0, "reasoning_tokens": 0,
            "cache_read_tokens": 0, "cache_write_tokens": 0, "cost_usd": 0.0,
        }
        found = False
        for item in assistant_messages:
            tokens = item.get("tokens", {})
            cache = tokens.get("cache") if isinstance(tokens.get("cache"), dict) else {}
            for source, target in (
                ("input", "input_tokens"), ("output", "output_tokens"),
                ("reasoning", "reasoning_tokens"),
            ):
                value = tokens.get(source)
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    totals[target] += int(value)
                    found = True
            for source, target in (("read", "cache_read_tokens"), ("write", "cache_write_tokens")):
                value = cache.get(source)
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    totals[target] += int(value)
                    found = True
            cost = item.get("cost")
            if isinstance(cost, (int, float)) and not isinstance(cost, bool):
                totals["cost_usd"] += float(cost)
                found = True
        if found:
            usage = {**totals, "usage_source": "assistant_message_export"}

    return {
        "session_id": session_id,
        "final_text": final_message.get("text") or "",
        "finish": final_message.get("finish"),
        "usage": usage,
        "error": final_message.get("error"),
    }


def _event_error(events: list[dict[str, Any]]) -> str | None:
    for event in reversed(events):
        if event.get("type") != "error":
            continue
        error = event.get("error")
        if isinstance(error, dict):
            data = error.get("data") if isinstance(error.get("data"), dict) else {}
            message = data.get("message") or error.get("message")
            if message:
                return _redact(str(message))[:1200]
        if isinstance(error, str):
            return _redact(error)[:1200]
    return None


def _pid_running(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except (OSError, ProcessLookupError):
        return False


def _process_start_token(pid: int) -> str | None:
    """Return a stable OS process-creation token for safe PID reattachment."""
    if pid <= 0:
        return None
    if os.name == "nt":
        try:
            from ctypes import wintypes

            class FILETIME(ctypes.Structure):
                _fields_ = [
                    ("dwLowDateTime", wintypes.DWORD),
                    ("dwHighDateTime", wintypes.DWORD),
                ]

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            open_process = kernel32.OpenProcess
            open_process.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            open_process.restype = wintypes.HANDLE
            handle = open_process(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
            if not handle:
                return None
            try:
                created, exited, kernel, user = FILETIME(), FILETIME(), FILETIME(), FILETIME()
                get_times = kernel32.GetProcessTimes
                get_times.argtypes = [
                    wintypes.HANDLE,
                    ctypes.POINTER(FILETIME),
                    ctypes.POINTER(FILETIME),
                    ctypes.POINTER(FILETIME),
                    ctypes.POINTER(FILETIME),
                ]
                get_times.restype = wintypes.BOOL
                if not get_times(
                    handle,
                    ctypes.byref(created),
                    ctypes.byref(exited),
                    ctypes.byref(kernel),
                    ctypes.byref(user),
                ):
                    return None
                ticks = (int(created.dwHighDateTime) << 32) | int(created.dwLowDateTime)
                return f"windows:{ticks}"
            finally:
                close_handle = kernel32.CloseHandle
                close_handle.argtypes = [wintypes.HANDLE]
                close_handle.restype = wintypes.BOOL
                close_handle(handle)
        except Exception:
            return None
    if sys.platform.startswith("linux"):
        try:
            # /proc/<pid>/stat field 22 is the process start time in clock ticks.
            remainder = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8").rsplit(")", 1)[1]
            fields = remainder.split()
            return f"linux:{fields[19]}" if len(fields) > 19 else None
        except (OSError, IndexError):
            return None
    try:
        import psutil  # Optional; Windows uses the native API above.
        return f"psutil:{psutil.Process(pid).create_time():.6f}"
    except Exception:
        return None


def _recorded_pid_matches(record: dict[str, Any]) -> bool:
    """A PID is trusted only when its persisted creation token still matches."""
    try:
        pid = int(record.get("pid") or 0)
    except (TypeError, ValueError):
        return False
    expected = record.get("process_start_token")
    return bool(
        isinstance(expected, str)
        and expected
        and _pid_running(pid)
        and _process_start_token(pid) == expected
    )


class OpenCodeCLIClient:
    """Local process client; no external service is started."""

    def __init__(self) -> None:
        self._processes: dict[str, subprocess.Popen] = {}

    def _job_paths(self, root: Path, job_id: str) -> dict[str, Path]:
        if not _JOB_ID_RE.fullmatch(job_id):
            raise ValueError("Invalid local OpenCode CLI job ID.")
        directory = root / "data" / "runtime" / "opencode" / "cli_jobs" / job_id
        return {
            "directory": directory,
            "record": directory / "job.json",
            "task": directory / "task.md",
            "events": directory / "events.jsonl",
            "stderr": directory / "stderr.log",
        }

    def _load_record(self, root: Path, job_id: str) -> tuple[dict[str, Path], dict[str, Any]]:
        paths = self._job_paths(root, job_id)
        if not paths["record"].is_file():
            raise OpenCodeCLIError(f"Local OpenCode CLI job record is missing: {job_id}")
        try:
            record = json.loads(paths["record"].read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise OpenCodeCLIError(f"Local OpenCode CLI job record is unreadable: {job_id}") from exc
        return paths, record

    def start_worker(
        self,
        *,
        raw_root: str,
        role: str,
        task: str,
        model_id: str,
        worker_slot: str,
        session_strategy: str = "new",
        allow_over_limit: bool = False,
        artifact_path: str | None = None,
        input_signature: str | None = None,
        result_path: str | None = None,
        **_ignored: Any,
    ) -> dict[str, Any]:
        del session_strategy, allow_over_limit
        executable = resolve_cli()
        if not executable:
            raise OpenCodeCLIError("OpenCode CLI was not found on PATH.")
        root = Path(raw_root).resolve()
        job_id = "cli-" + uuid.uuid4().hex
        paths = self._job_paths(root, job_id)
        paths["directory"].mkdir(parents=True, exist_ok=False)
        task_bytes = str(task).encode("utf-8")
        _atomic_text(paths["task"], str(task))

        selected_model = cli_model_id(model_id)
        record: dict[str, Any] = {
            "schema_version": 1,
            "engine": "opencode_cli",
            "job_id": job_id,
            "role": str(role),
            "worker_slot": str(worker_slot),
            "model_id": str(model_id),
            "cli_model_id": selected_model,
            "input_signature": input_signature,
            "task_sha256": _sha256(task_bytes),
            "task_file": str(paths["task"].resolve()),
            "events_path": str(paths["events"].resolve()),
            "stderr_path": str(paths["stderr"].resolve()),
            "project_root": str(root),
            "artifact_path": str(Path(artifact_path).resolve()) if artifact_path else None,
            "result_path": str(Path(result_path).resolve()) if result_path else None,
            "pid": None,
            "session_id": None,
            "state": "starting",
            "created_at": _now(),
            "started_at": None,
            "finished_at": None,
            "exit_code": None,
            "usage": {},
            "error": None,
        }
        _atomic_json(paths["record"], record)

        arguments = [
            "run",
            "--standalone",
            "--format", "json",
            "--agent", AGENT_ID,
            "--model", selected_model,
            "--file", str(paths["task"].resolve()),
            "Follow the attached task instructions. Return the complete deliverable as the final assistant message, without a preamble or code fence.",
        ]
        command = _command(executable, arguments)
        environment = os.environ.copy()
        environment["NO_COLOR"] = "1"
        try:
            with paths["events"].open("wb") as stdout_file, paths["stderr"].open("wb") as stderr_file:
                process = subprocess.Popen(
                    command,
                    cwd=str(root),
                    stdin=subprocess.DEVNULL,
                    stdout=stdout_file,
                    stderr=stderr_file,
                    env=environment,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
                )
        except Exception as exc:
            record["state"] = "failed"
            record["error"] = _redact(f"OpenCode CLI process could not start: {type(exc).__name__}: {exc}")
            record["finished_at"] = _now()
            _atomic_json(paths["record"], record)
            return {"state": "failed", "error": record["error"]}

        process_token = _process_start_token(int(process.pid))
        self._processes[job_id] = process
        record["pid"] = int(process.pid)
        record["process_start_token"] = process_token
        record["state"] = "running"
        record["started_at"] = _now()
        record["command"] = command
        _atomic_json(paths["record"], record)
        return {
            "job_id": job_id,
            "session_id": None,
            "sessionId": None,
            "pid": int(process.pid),
            "state": "running",
            "engine": "opencode_cli",
        }

    def _refresh(self, root: Path, job_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
        paths, record = self._load_record(root, job_id)
        if record.get("state") in TERMINAL_STATES:
            return paths, record

        process = self._processes.get(job_id)
        exit_code = process.poll() if process is not None else None
        if process is not None and exit_code is None:
            events = _read_events(paths["events"])
            session_id = _session_id(events)
            if session_id and session_id != record.get("session_id"):
                record["session_id"] = session_id
                _atomic_json(paths["record"], record)
            return paths, record

        if process is None and _recorded_pid_matches(record):
            events = _read_events(paths["events"])
            session_id = _session_id(events)
            if session_id and session_id != record.get("session_id"):
                record["session_id"] = session_id
                _atomic_json(paths["record"], record)
            return paths, record

        events = _read_events(paths["events"])
        session_id = _session_id(events) or record.get("session_id")
        exported = _session_export_summary(resolve_cli() or "", session_id, project_root=root)
        final_text = exported.get("final_text") or _final_text(events)
        usage = exported.get("usage") or _usage(events)
        event_error = _event_error(events) or (
            _redact(str(exported.get("error")))[:1200] if exported.get("error") else None
        )
        terminal_reason = exported.get("finish") or _terminal_reason(events)
        recovered_without_exit_code = process is None and record.get("exit_code") is None

        if process is not None:
            exit_code = int(exit_code)
        else:
            saved_code = record.get("exit_code")
            exit_code = int(saved_code) if isinstance(saved_code, int) else None

        if exit_code == 0 and final_text and terminal_reason != "error":
            state = "completed"
        elif exit_code is not None:
            state = "failed"
        elif recovered_without_exit_code and final_text and terminal_reason in {"stop", "complete", "completed"}:
            state = "completed"
        elif event_error:
            state = "failed"
        else:
            state = "outcome_unknown"

        if state == "completed":
            if record.get("artifact_path"):
                from scripts.worker_artifacts import prepare_worker_artifact
                prepare_worker_artifact(
                    record["artifact_path"],
                    content=final_text,
                    role=record["role"],
                    model_id=record["model_id"],
                    input_signature=str(record.get("input_signature") or ""),
                )
            if record.get("result_path"):
                _atomic_text(Path(record["result_path"]), final_text)

        error = event_error
        if state == "failed" and not error:
            try:
                error = _redact(paths["stderr"].read_text(encoding="utf-8", errors="replace")[-1800:])
            except OSError:
                error = None
            if not error:
                error = f"OpenCode CLI exited with code {exit_code}."

        record.update({
            "state": state,
            "session_id": session_id,
            "exit_code": exit_code,
            "usage": usage,
            "error": error,
            "terminal_reason": terminal_reason,
            "finished_at": _now() if state in TERMINAL_STATES else None,
            "final_text_sha256": _sha256(final_text.encode("utf-8")) if final_text else None,
        })
        _atomic_json(paths["record"], record)
        if process is not None:
            self._processes.pop(job_id, None)
        return paths, record

    def wait_result(
        self,
        *,
        job_id: str,
        raw_root: str,
        timeout_seconds: int = 45,
        poll_interval: float = 2.0,
        **_ignored: Any,
    ) -> dict[str, Any]:
        root = Path(raw_root).resolve()
        deadline = time.monotonic() + max(0, float(timeout_seconds))
        while True:
            paths, record = self._refresh(root, job_id)
            state = str(record.get("state") or "outcome_unknown")
            if state in TERMINAL_STATES or state == "outcome_unknown":
                return {
                    "job_id": job_id,
                    "session_id": record.get("session_id"),
                    "state": state,
                    "terminal_state": state,
                    "exit_code": record.get("exit_code"),
                }
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return {
                    "job_id": job_id,
                    "session_id": record.get("session_id"),
                    "state": "running",
                    "terminal_state": "running",
                    "pid": record.get("pid"),
                }
            time.sleep(min(max(0.1, float(poll_interval)), remaining))

    def job_result(self, *, job_id: str, raw_root: str, **_ignored: Any) -> dict[str, Any]:
        paths, record = self._refresh(Path(raw_root).resolve(), job_id)
        state = str(record.get("state") or "outcome_unknown")
        events = _read_events(paths["events"])
        result = _final_text(events)
        if not result and state == "completed":
            result_path = record.get("result_path")
            if result_path:
                try:
                    result = Path(result_path).read_text(encoding="utf-8")
                except OSError:
                    result = ""
            if not result and record.get("artifact_path"):
                try:
                    from scripts.worker_artifacts import worker_artifact_paths
                    staging = worker_artifact_paths(record["artifact_path"])["staging"]
                    result = staging.read_text(encoding="utf-8") if staging.is_file() else ""
                except (OSError, ValueError):
                    result = ""
        usage = record.get("usage") if isinstance(record.get("usage"), dict) else _usage(events)
        return {
            "job_id": job_id,
            "session_id": record.get("session_id") or _session_id(events),
            "state": state,
            "terminal_state": state,
            "result": result,
            "output": result,
            "usage": usage,
            "usage_so_far": usage,
            "error": record.get("error"),
            "exit_code": record.get("exit_code"),
            "engine": "opencode_cli",
        }

    def cancel_worker(self, *, job_id: str, raw_root: str, **_ignored: Any) -> dict[str, Any]:
        root = Path(raw_root).resolve()
        paths, record = self._load_record(root, job_id)
        process = self._processes.get(job_id)
        pid = int(record.get("pid") or 0)

        # An in-memory Popen handle is authoritative. After a controller restart,
        # a PID may be touched only when its OS creation token still matches.
        if process is None or process.poll() is not None:
            paths, record = self._refresh(root, job_id)
            state = str(record.get("state") or "outcome_unknown")
            if state in TERMINAL_STATES or state == "outcome_unknown":
                return {"job_id": job_id, "state": state, "terminated": False}
            if _pid_running(pid) and not _recorded_pid_matches(record):
                record["state"] = "outcome_unknown"
                record["finished_at"] = None
                record["error"] = (
                    "A process still owns the recorded PID, but its creation identity "
                    "cannot be verified. It was left untouched to avoid terminating "
                    "an unrelated process."
                )
                _atomic_json(paths["record"], record)
                return {"job_id": job_id, "state": "outcome_unknown", "terminated": False}
            if not _recorded_pid_matches(record):
                record["state"] = "outcome_unknown"
                record["finished_at"] = None
                record["error"] = (
                    "Worker process identity is unavailable after controller restart; "
                    "no process was terminated."
                )
                _atomic_json(paths["record"], record)
                return {"job_id": job_id, "state": "outcome_unknown", "terminated": False}

        try:
            if os.name == "nt":
                killed = subprocess.run(
                    ["taskkill", "/PID", str(pid), "/T", "/F"],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=10,
                    check=False,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                if killed.returncode != 0 and _pid_running(pid):
                    raise OpenCodeCLIError(
                        "Windows could not confirm termination of the OpenCode Worker process tree."
                    )
            else:
                os.kill(pid, 15)
            if process is not None:
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
        finally:
            self._processes.pop(job_id, None)

        record["state"] = "interrupted"
        record["finished_at"] = _now()
        record["error"] = "Worker was cancelled by the local controller."
        _atomic_json(paths["record"], record)
        return {"job_id": job_id, "state": "interrupted", "terminated": True}


CLIENT = OpenCodeCLIClient()
core = type("OpenCodeCLI", (), {"CLIENT": CLIENT, "__file__": __file__})()
,
            frontmatter,
        )
    )
    if rules != _EXPECTED_AGENT_RULES:
        raise OpenCodeCLIError(
            "Restricted Worker Agent permissions differ from the approved read/glob-only policy; "
            "Worker dispatch is blocked."
        )
    return _sha256(raw)


def available() -> bool:
    return bool(resolve_cli())


def _read_events(path: Path) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    if not path.is_file():
        return events
    try:
        with path.open("r", encoding="utf-8", errors="replace") as stream:
            for line in stream:
                line = line.strip()
                if not line:
                    continue
                try:
                    value = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(value, dict):
                    events.append(value)
    except OSError:
        return []
    return events


def _session_id(events: list[dict[str, Any]]) -> str | None:
    for event in events:
        value = event.get("sessionID") or event.get("session_id") or event.get("sessionId")
        if isinstance(value, str) and value.startswith("ses_"):
            return value
    return None


def _final_text(events: list[dict[str, Any]]) -> str:
    texts = []
    for event in events:
        if event.get("type") != "text":
            continue
        part = event.get("part")
        value = part.get("text") if isinstance(part, dict) else None
        if isinstance(value, str) and value.strip():
            texts.append(value)
    return texts[-1].strip() if texts else ""


def _usage(events: list[dict[str, Any]]) -> dict[str, Any]:
    totals = {
        "input_tokens": 0,
        "output_tokens": 0,
        "reasoning_tokens": 0,
        "cache_read_tokens": 0,
        "cache_write_tokens": 0,
        "cost_usd": 0.0,
    }
    found = False
    finish_count = 0
    finished_events = [event for event in events if event.get("type") == "step_finish"]
    selected_events = finished_events or [event for event in events if event.get("type") == "result"]
    for event in selected_events:
        part = event.get("part") if isinstance(event.get("part"), dict) else event
        tokens = part.get("tokens") if isinstance(part.get("tokens"), dict) else {}
        cache = tokens.get("cache") if isinstance(tokens.get("cache"), dict) else {}
        for source, target in (
            ("input", "input_tokens"),
            ("output", "output_tokens"),
            ("reasoning", "reasoning_tokens"),
        ):
            value = tokens.get(source)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                totals[target] += int(value)
                found = True
        for source, target in (("read", "cache_read_tokens"), ("write", "cache_write_tokens")):
            value = cache.get(source)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                totals[target] += int(value)
                found = True
        cost = part.get("cost")
        if isinstance(cost, (int, float)) and not isinstance(cost, bool):
            totals["cost_usd"] += float(cost)
            found = True
        if event.get("type") == "step_finish":
            finish_count += 1
    if not found:
        return {}
    totals["finish_event_count"] = finish_count
    return totals


def _terminal_reason(events: list[dict[str, Any]]) -> str | None:
    reasons = []
    for event in events:
        if event.get("type") == "step_finish":
            part = event.get("part") if isinstance(event.get("part"), dict) else {}
            reason = part.get("reason")
            if isinstance(reason, str):
                reasons.append(reason.casefold())
    return reasons[-1] if reasons else None



def _session_export_summary(
    executable: str, session_id: str | None, project_root: Path | None = None
) -> dict[str, Any]:
    """Read authoritative final assistant state and session usage without persisting a transcript."""
    if not session_id or not session_id.startswith("ses_"):
        return {}
    try:
        exported = _run_capture(
            executable, ["session", "export", session_id], timeout=45, cwd=project_root
        )
        if exported.returncode != 0:
            return {}
        payload = json.loads(exported.stdout or "{}")
    except (subprocess.TimeoutExpired, OSError, json.JSONDecodeError):
        return {}
    if not isinstance(payload, dict):
        return {}

    session_info = payload.get("info") if isinstance(payload.get("info"), dict) else {}
    messages = payload.get("messages") if isinstance(payload.get("messages"), list) else []
    assistant_messages = []
    for message in messages:
        if not isinstance(message, dict):
            continue
        info = message.get("info") if isinstance(message.get("info"), dict) else message
        if info.get("role") != "assistant":
            continue
        parts = message.get("parts") if isinstance(message.get("parts"), list) else []
        text_parts = [
            part.get("text")
            for part in parts
            if isinstance(part, dict) and part.get("type") == "text"
            and isinstance(part.get("text"), str)
        ]
        assistant_messages.append({
            "text": "\n".join(text_parts).strip(),
            "finish": info.get("finish"),
            "tokens": info.get("tokens") if isinstance(info.get("tokens"), dict) else {},
            "cost": info.get("cost"),
            "error": info.get("error"),
        })

    final_message = next(
        (message for message in reversed(assistant_messages) if message.get("text")),
        assistant_messages[-1] if assistant_messages else {},
    )
    usage = {}
    session_tokens = session_info.get("tokens")
    if isinstance(session_tokens, dict):
        usage = {
            "input_tokens": session_tokens.get("input", 0),
            "output_tokens": session_tokens.get("output", 0),
            "reasoning_tokens": session_tokens.get("reasoning", 0),
            "cache_read_tokens": (
                session_tokens.get("cache", {}).get("read", 0)
                if isinstance(session_tokens.get("cache"), dict) else 0
            ),
            "cache_write_tokens": (
                session_tokens.get("cache", {}).get("write", 0)
                if isinstance(session_tokens.get("cache"), dict) else 0
            ),
            "cost_usd": session_info.get("cost", 0.0),
            "usage_source": "session_export",
        }
    elif assistant_messages:
        totals = {
            "input_tokens": 0, "output_tokens": 0, "reasoning_tokens": 0,
            "cache_read_tokens": 0, "cache_write_tokens": 0, "cost_usd": 0.0,
        }
        found = False
        for item in assistant_messages:
            tokens = item.get("tokens", {})
            cache = tokens.get("cache") if isinstance(tokens.get("cache"), dict) else {}
            for source, target in (
                ("input", "input_tokens"), ("output", "output_tokens"),
                ("reasoning", "reasoning_tokens"),
            ):
                value = tokens.get(source)
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    totals[target] += int(value)
                    found = True
            for source, target in (("read", "cache_read_tokens"), ("write", "cache_write_tokens")):
                value = cache.get(source)
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    totals[target] += int(value)
                    found = True
            cost = item.get("cost")
            if isinstance(cost, (int, float)) and not isinstance(cost, bool):
                totals["cost_usd"] += float(cost)
                found = True
        if found:
            usage = {**totals, "usage_source": "assistant_message_export"}

    return {
        "session_id": session_id,
        "final_text": final_message.get("text") or "",
        "finish": final_message.get("finish"),
        "usage": usage,
        "error": final_message.get("error"),
    }


def _event_error(events: list[dict[str, Any]]) -> str | None:
    for event in reversed(events):
        if event.get("type") != "error":
            continue
        error = event.get("error")
        if isinstance(error, dict):
            data = error.get("data") if isinstance(error.get("data"), dict) else {}
            message = data.get("message") or error.get("message")
            if message:
                return _redact(str(message))[:1200]
        if isinstance(error, str):
            return _redact(error)[:1200]
    return None


def _pid_running(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except (OSError, ProcessLookupError):
        return False


def _process_start_token(pid: int) -> str | None:
    """Return a stable OS process-creation token for safe PID reattachment."""
    if pid <= 0:
        return None
    if os.name == "nt":
        try:
            from ctypes import wintypes

            class FILETIME(ctypes.Structure):
                _fields_ = [
                    ("dwLowDateTime", wintypes.DWORD),
                    ("dwHighDateTime", wintypes.DWORD),
                ]

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            open_process = kernel32.OpenProcess
            open_process.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            open_process.restype = wintypes.HANDLE
            handle = open_process(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
            if not handle:
                return None
            try:
                created, exited, kernel, user = FILETIME(), FILETIME(), FILETIME(), FILETIME()
                get_times = kernel32.GetProcessTimes
                get_times.argtypes = [
                    wintypes.HANDLE,
                    ctypes.POINTER(FILETIME),
                    ctypes.POINTER(FILETIME),
                    ctypes.POINTER(FILETIME),
                    ctypes.POINTER(FILETIME),
                ]
                get_times.restype = wintypes.BOOL
                if not get_times(
                    handle,
                    ctypes.byref(created),
                    ctypes.byref(exited),
                    ctypes.byref(kernel),
                    ctypes.byref(user),
                ):
                    return None
                ticks = (int(created.dwHighDateTime) << 32) | int(created.dwLowDateTime)
                return f"windows:{ticks}"
            finally:
                close_handle = kernel32.CloseHandle
                close_handle.argtypes = [wintypes.HANDLE]
                close_handle.restype = wintypes.BOOL
                close_handle(handle)
        except Exception:
            return None
    if sys.platform.startswith("linux"):
        try:
            # /proc/<pid>/stat field 22 is the process start time in clock ticks.
            remainder = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8").rsplit(")", 1)[1]
            fields = remainder.split()
            return f"linux:{fields[19]}" if len(fields) > 19 else None
        except (OSError, IndexError):
            return None
    try:
        import psutil  # Optional; Windows uses the native API above.
        return f"psutil:{psutil.Process(pid).create_time():.6f}"
    except Exception:
        return None


def _recorded_pid_matches(record: dict[str, Any]) -> bool:
    """A PID is trusted only when its persisted creation token still matches."""
    try:
        pid = int(record.get("pid") or 0)
    except (TypeError, ValueError):
        return False
    expected = record.get("process_start_token")
    return bool(
        isinstance(expected, str)
        and expected
        and _pid_running(pid)
        and _process_start_token(pid) == expected
    )


class OpenCodeCLIClient:
    """Local process client; no external service is started."""

    def __init__(self) -> None:
        self._processes: dict[str, subprocess.Popen] = {}

    def _job_paths(self, root: Path, job_id: str) -> dict[str, Path]:
        if not _JOB_ID_RE.fullmatch(job_id):
            raise ValueError("Invalid local OpenCode CLI job ID.")
        directory = root / "data" / "runtime" / "opencode" / "cli_jobs" / job_id
        return {
            "directory": directory,
            "record": directory / "job.json",
            "task": directory / "task.md",
            "events": directory / "events.jsonl",
            "stderr": directory / "stderr.log",
        }

    def _load_record(self, root: Path, job_id: str) -> tuple[dict[str, Path], dict[str, Any]]:
        paths = self._job_paths(root, job_id)
        if not paths["record"].is_file():
            raise OpenCodeCLIError(f"Local OpenCode CLI job record is missing: {job_id}")
        try:
            record = json.loads(paths["record"].read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise OpenCodeCLIError(f"Local OpenCode CLI job record is unreadable: {job_id}") from exc
        return paths, record

    def start_worker(
        self,
        *,
        raw_root: str,
        role: str,
        task: str,
        model_id: str,
        worker_slot: str,
        session_strategy: str = "new",
        allow_over_limit: bool = False,
        artifact_path: str | None = None,
        input_signature: str | None = None,
        result_path: str | None = None,
        **_ignored: Any,
    ) -> dict[str, Any]:
        del session_strategy, allow_over_limit
        executable = resolve_cli()
        if not executable:
            raise OpenCodeCLIError("OpenCode CLI was not found on PATH.")
        root = Path(raw_root).resolve()
        job_id = "cli-" + uuid.uuid4().hex
        paths = self._job_paths(root, job_id)
        paths["directory"].mkdir(parents=True, exist_ok=False)
        task_bytes = str(task).encode("utf-8")
        _atomic_text(paths["task"], str(task))

        selected_model = cli_model_id(model_id)
        record: dict[str, Any] = {
            "schema_version": 1,
            "engine": "opencode_cli",
            "job_id": job_id,
            "role": str(role),
            "worker_slot": str(worker_slot),
            "model_id": str(model_id),
            "cli_model_id": selected_model,
            "input_signature": input_signature,
            "task_sha256": _sha256(task_bytes),
            "task_file": str(paths["task"].resolve()),
            "events_path": str(paths["events"].resolve()),
            "stderr_path": str(paths["stderr"].resolve()),
            "project_root": str(root),
            "artifact_path": str(Path(artifact_path).resolve()) if artifact_path else None,
            "result_path": str(Path(result_path).resolve()) if result_path else None,
            "pid": None,
            "session_id": None,
            "state": "starting",
            "created_at": _now(),
            "started_at": None,
            "finished_at": None,
            "exit_code": None,
            "usage": {},
            "error": None,
        }
        _atomic_json(paths["record"], record)

        arguments = [
            "run",
            "--standalone",
            "--format", "json",
            "--agent", AGENT_ID,
            "--model", selected_model,
            "--file", str(paths["task"].resolve()),
            "Follow the attached task instructions. Return the complete deliverable as the final assistant message, without a preamble or code fence.",
        ]
        command = _command(executable, arguments)
        environment = os.environ.copy()
        environment["NO_COLOR"] = "1"
        try:
            with paths["events"].open("wb") as stdout_file, paths["stderr"].open("wb") as stderr_file:
                process = subprocess.Popen(
                    command,
                    cwd=str(root),
                    stdin=subprocess.DEVNULL,
                    stdout=stdout_file,
                    stderr=stderr_file,
                    env=environment,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
                )
        except Exception as exc:
            record["state"] = "failed"
            record["error"] = _redact(f"OpenCode CLI process could not start: {type(exc).__name__}: {exc}")
            record["finished_at"] = _now()
            _atomic_json(paths["record"], record)
            return {"state": "failed", "error": record["error"]}

        process_token = _process_start_token(int(process.pid))
        self._processes[job_id] = process
        record["pid"] = int(process.pid)
        record["process_start_token"] = process_token
        record["state"] = "running"
        record["started_at"] = _now()
        record["command"] = command
        _atomic_json(paths["record"], record)
        return {
            "job_id": job_id,
            "session_id": None,
            "sessionId": None,
            "pid": int(process.pid),
            "state": "running",
            "engine": "opencode_cli",
        }

    def _refresh(self, root: Path, job_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
        paths, record = self._load_record(root, job_id)
        if record.get("state") in TERMINAL_STATES:
            return paths, record

        process = self._processes.get(job_id)
        exit_code = process.poll() if process is not None else None
        if process is not None and exit_code is None:
            events = _read_events(paths["events"])
            session_id = _session_id(events)
            if session_id and session_id != record.get("session_id"):
                record["session_id"] = session_id
                _atomic_json(paths["record"], record)
            return paths, record

        if process is None and _recorded_pid_matches(record):
            events = _read_events(paths["events"])
            session_id = _session_id(events)
            if session_id and session_id != record.get("session_id"):
                record["session_id"] = session_id
                _atomic_json(paths["record"], record)
            return paths, record

        events = _read_events(paths["events"])
        session_id = _session_id(events) or record.get("session_id")
        exported = _session_export_summary(resolve_cli() or "", session_id, project_root=root)
        final_text = exported.get("final_text") or _final_text(events)
        usage = exported.get("usage") or _usage(events)
        event_error = _event_error(events) or (
            _redact(str(exported.get("error")))[:1200] if exported.get("error") else None
        )
        terminal_reason = exported.get("finish") or _terminal_reason(events)
        recovered_without_exit_code = process is None and record.get("exit_code") is None

        if process is not None:
            exit_code = int(exit_code)
        else:
            saved_code = record.get("exit_code")
            exit_code = int(saved_code) if isinstance(saved_code, int) else None

        if exit_code == 0 and final_text and terminal_reason != "error":
            state = "completed"
        elif exit_code is not None:
            state = "failed"
        elif recovered_without_exit_code and final_text and terminal_reason in {"stop", "complete", "completed"}:
            state = "completed"
        elif event_error:
            state = "failed"
        else:
            state = "outcome_unknown"

        if state == "completed":
            if record.get("artifact_path"):
                from scripts.worker_artifacts import prepare_worker_artifact
                prepare_worker_artifact(
                    record["artifact_path"],
                    content=final_text,
                    role=record["role"],
                    model_id=record["model_id"],
                    input_signature=str(record.get("input_signature") or ""),
                )
            if record.get("result_path"):
                _atomic_text(Path(record["result_path"]), final_text)

        error = event_error
        if state == "failed" and not error:
            try:
                error = _redact(paths["stderr"].read_text(encoding="utf-8", errors="replace")[-1800:])
            except OSError:
                error = None
            if not error:
                error = f"OpenCode CLI exited with code {exit_code}."

        record.update({
            "state": state,
            "session_id": session_id,
            "exit_code": exit_code,
            "usage": usage,
            "error": error,
            "terminal_reason": terminal_reason,
            "finished_at": _now() if state in TERMINAL_STATES else None,
            "final_text_sha256": _sha256(final_text.encode("utf-8")) if final_text else None,
        })
        _atomic_json(paths["record"], record)
        if process is not None:
            self._processes.pop(job_id, None)
        return paths, record

    def wait_result(
        self,
        *,
        job_id: str,
        raw_root: str,
        timeout_seconds: int = 45,
        poll_interval: float = 2.0,
        **_ignored: Any,
    ) -> dict[str, Any]:
        root = Path(raw_root).resolve()
        deadline = time.monotonic() + max(0, float(timeout_seconds))
        while True:
            paths, record = self._refresh(root, job_id)
            state = str(record.get("state") or "outcome_unknown")
            if state in TERMINAL_STATES or state == "outcome_unknown":
                return {
                    "job_id": job_id,
                    "session_id": record.get("session_id"),
                    "state": state,
                    "terminal_state": state,
                    "exit_code": record.get("exit_code"),
                }
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return {
                    "job_id": job_id,
                    "session_id": record.get("session_id"),
                    "state": "running",
                    "terminal_state": "running",
                    "pid": record.get("pid"),
                }
            time.sleep(min(max(0.1, float(poll_interval)), remaining))

    def job_result(self, *, job_id: str, raw_root: str, **_ignored: Any) -> dict[str, Any]:
        paths, record = self._refresh(Path(raw_root).resolve(), job_id)
        state = str(record.get("state") or "outcome_unknown")
        events = _read_events(paths["events"])
        result = _final_text(events)
        if not result and state == "completed":
            result_path = record.get("result_path")
            if result_path:
                try:
                    result = Path(result_path).read_text(encoding="utf-8")
                except OSError:
                    result = ""
            if not result and record.get("artifact_path"):
                try:
                    from scripts.worker_artifacts import worker_artifact_paths
                    staging = worker_artifact_paths(record["artifact_path"])["staging"]
                    result = staging.read_text(encoding="utf-8") if staging.is_file() else ""
                except (OSError, ValueError):
                    result = ""
        usage = record.get("usage") if isinstance(record.get("usage"), dict) else _usage(events)
        return {
            "job_id": job_id,
            "session_id": record.get("session_id") or _session_id(events),
            "state": state,
            "terminal_state": state,
            "result": result,
            "output": result,
            "usage": usage,
            "usage_so_far": usage,
            "error": record.get("error"),
            "exit_code": record.get("exit_code"),
            "engine": "opencode_cli",
        }

    def cancel_worker(self, *, job_id: str, raw_root: str, **_ignored: Any) -> dict[str, Any]:
        root = Path(raw_root).resolve()
        paths, record = self._load_record(root, job_id)
        process = self._processes.get(job_id)
        pid = int(record.get("pid") or 0)

        # An in-memory Popen handle is authoritative. After a controller restart,
        # a PID may be touched only when its OS creation token still matches.
        if process is None or process.poll() is not None:
            paths, record = self._refresh(root, job_id)
            state = str(record.get("state") or "outcome_unknown")
            if state in TERMINAL_STATES or state == "outcome_unknown":
                return {"job_id": job_id, "state": state, "terminated": False}
            if _pid_running(pid) and not _recorded_pid_matches(record):
                record["state"] = "outcome_unknown"
                record["finished_at"] = None
                record["error"] = (
                    "A process still owns the recorded PID, but its creation identity "
                    "cannot be verified. It was left untouched to avoid terminating "
                    "an unrelated process."
                )
                _atomic_json(paths["record"], record)
                return {"job_id": job_id, "state": "outcome_unknown", "terminated": False}
            if not _recorded_pid_matches(record):
                record["state"] = "outcome_unknown"
                record["finished_at"] = None
                record["error"] = (
                    "Worker process identity is unavailable after controller restart; "
                    "no process was terminated."
                )
                _atomic_json(paths["record"], record)
                return {"job_id": job_id, "state": "outcome_unknown", "terminated": False}

        try:
            if os.name == "nt":
                killed = subprocess.run(
                    ["taskkill", "/PID", str(pid), "/T", "/F"],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=10,
                    check=False,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                if killed.returncode != 0 and _pid_running(pid):
                    raise OpenCodeCLIError(
                        "Windows could not confirm termination of the OpenCode Worker process tree."
                    )
            else:
                os.kill(pid, 15)
            if process is not None:
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
        finally:
            self._processes.pop(job_id, None)

        record["state"] = "interrupted"
        record["finished_at"] = _now()
        record["error"] = "Worker was cancelled by the local controller."
        _atomic_json(paths["record"], record)
        return {"job_id": job_id, "state": "interrupted", "terminated": True}


CLIENT = OpenCodeCLIClient()
core = type("OpenCodeCLI", (), {"CLIENT": CLIENT, "__file__": __file__})()
