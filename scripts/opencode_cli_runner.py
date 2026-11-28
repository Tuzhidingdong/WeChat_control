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
TRANSLATOR_AGENT_ID = "wechat-translator"


def _agent_id_for_role(role: str | None) -> str:
    return TRANSLATOR_AGENT_ID if (role or "").strip().lower() == "translator" else AGENT_ID
TERMINAL_STATES = {"completed", "failed", "interrupted"}
_JOB_ID_RE = re.compile(r"^cli-[0-9a-f]{32}$")
_VERSION_RE = re.compile(r"(?<!\d)(\d+)\.(\d+)\.(\d+)(?!\d)")
_EXPECTED_TRANSLATOR_RULES = (
    ("*", "*", "deny"),
    ("external_directory", "*", "deny"),
    ("read", "**/translation_context.json", "allow"),
    ("read", "translation_context.json", "allow"),
)
_EXPECTED_AGENT_RULES = (
    ("*", "*", "deny"),
    ("read", "*", "allow"),
    ("glob", "*", "allow"),
    ("external_directory", "*", "deny"),
    ("read", "config/accounts.json", "deny"),
    ("read", "config/browser.json", "deny"),
    ("read", "config/windows_runtime.json", "deny"),
    ("read", "**/accounts.json", "deny"),
    ("read", "**/browser.json", "deny"),
    ("read", "data/runtime/**", "deny"),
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


def _is_zero_cost_go_model(entry: dict[str, Any]) -> bool:
    """Return True only when an OpenCode Go catalogue entry has explicit all-zero pricing metadata."""
    if not isinstance(entry, dict):
        return False
    cost = entry.get("cost")
    if not isinstance(cost, dict) or not cost:
        return False
    # Real /inference/go/v1/models nested schema: cost.text.{input.price, output.price, input.cache.read}
    text_cost = cost.get("text")
    if isinstance(text_cost, dict):
        inp = text_cost.get("input")
        out = text_cost.get("output")
        inp_price = inp.get("price") if isinstance(inp, dict) else inp
        out_price = out.get("price") if isinstance(out, dict) else out
        if inp_price is None or out_price is None:
            return False
        try:
            if float(inp_price) != 0.0 or float(out_price) != 0.0:
                return False
            if isinstance(inp, dict) and isinstance(inp.get("cache"), dict):
                for ck in ("read", "write"):
                    cv = inp["cache"].get(ck)
                    if cv is not None and float(cv) != 0.0:
                        return False
        except (TypeError, ValueError):
            return False
        return True
    # Flat schema fallback
    input_cost = cost.get("input")
    output_cost = cost.get("output")
    if input_cost is None or output_cost is None:
        return False
    try:
        if float(input_cost) != 0.0 or float(output_cost) != 0.0:
            return False
        for extra_key in ("cache_read", "cache_write", "reasoning"):
            val = cost.get(extra_key)
            if val is not None and float(val) != 0.0:
                return False
    except (TypeError, ValueError):
        return False
    return True


PREFERRED_FREE_MODEL_ORDER: tuple[str, ...] = (
    "iceman-contributor-free",
    "beam-free",
    "longcat-2.5-free",
)
_DYNAMIC_AUTH_SNAPSHOT: dict[str, Any] | None = None


def _order_eligible_free_models(eligible: set[str] | frozenset[str]) -> tuple[str, ...]:
    preferred = [m for m in PREFERRED_FREE_MODEL_ORDER if m in eligible]
    rest = sorted(m for m in eligible if m not in PREFERRED_FREE_MODEL_ORDER)
    return tuple(preferred + rest)


def get_dynamic_free_model_snapshot(
    catalog_path: Path | None = None,
    *,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Fetch once per process and return an immutable dynamic free-model authorization snapshot."""
    global _DYNAMIC_AUTH_SNAPSHOT
    if _DYNAMIC_AUTH_SNAPSHOT is not None and not force_refresh and catalog_path is None:
        return _DYNAMIC_AUTH_SNAPSHOT

    import hashlib
    from datetime import datetime, timezone

    catalog_url = "https://opencode.ai/inference/go/v1/models"
    entries: list[Any] = []
    source = "live"
    raw_bytes = b""
    if catalog_path is None:
        try:
            import urllib.request
            req = urllib.request.Request(catalog_url, headers={"User-Agent": "WeChatControl/1.0"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                raw_bytes = resp.read()
                raw = json.loads(raw_bytes.decode("utf-8"))
                entries = raw if isinstance(raw, list) else (raw.get("data") or raw.get("models") or [])
        except Exception:
            entries = []
    if not entries:
        source = "cache"
        path = catalog_path or (Path(__file__).resolve().parent.parent / "data" / "runtime" / "opencode" / "go_models_cost.json")
        if path.exists():
            try:
                raw_bytes = path.read_bytes()
                raw = json.loads(raw_bytes.decode("utf-8"))
                entries = raw if isinstance(raw, list) else (raw.get("data") or raw.get("models") or [])
            except Exception:
                entries = []

    eligible_set: set[str] = set()
    excluded: dict[str, str] = {}
    for m in (entries if isinstance(entries, list) else []):
        if not isinstance(m, dict):
            continue
        mid = str(m.get("id", "")).strip()
        if not mid:
            continue
        if _is_zero_cost_go_model(m):
            eligible_set.add(mid)
        else:
            excluded[mid] = "non_zero_or_unknown_cost"

    snapshot = {
        "provider": "opencode-go",
        "catalog_url": catalog_url,
        "catalog_source": source,
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "catalog_sha256": hashlib.sha256(raw_bytes).hexdigest() if raw_bytes else "",
        "eligible_models": _order_eligible_free_models(eligible_set),
        "excluded_models": excluded,
    }
    if catalog_path is None:
        _DYNAMIC_AUTH_SNAPSHOT = snapshot
    return snapshot


def _load_dynamic_free_models(catalog_path: Path | None = None) -> frozenset[str]:
    """Return eligible zero-cost OpenCode Go model IDs from the process-wide authorization snapshot."""
    return frozenset(get_dynamic_free_model_snapshot(catalog_path=catalog_path)["eligible_models"])


def cli_model_id(
    model_id: str,
    allowed_models: set[str] | frozenset[str] | None = None,
) -> str:
    """Translate the Go catalogue ID into OpenCode's provider/model notation and enforce dynamic free-model eligibility."""
    value = str(model_id or "").strip()
    if not value:
        raise ValueError("Worker model_id is empty.")
    if value.startswith("opencode-go/"):
        bare_id = value[len("opencode-go/"):]
        qualified = value
    elif "/" in value:
        raise ValueError(
            f"Go catalogue model ID must be unqualified or start with opencode-go/: {value}"
        )
    else:
        bare_id = value
        qualified = f"opencode-go/{value}"
    eligible = frozenset(allowed_models) if allowed_models is not None else _load_dynamic_free_models()
    if bare_id not in eligible:
        raise ValueError(
            f"Model '{value}' is blocked by dynamic free-model authorization. "
            f"Eligible zero-cost models: {sorted(eligible)}"
        )
    return qualified


def _command(executable: str, arguments: list[str]) -> list[str]:
    path = Path(executable)
    if os.name == "nt" and path.suffix.lower() in {".cmd", ".bat"}:
        command_line = subprocess.list2cmdline([str(path), *arguments])
        return [os.environ.get("COMSPEC", "cmd.exe"), "/d", "/s", "/c", command_line]
    return [str(path), *arguments]


def _run_capture(
    executable: str,
    arguments: list[str],
    timeout: int = 30,
    cwd: str | Path | None = None,
    extra_env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    environment = os.environ.copy()
    if extra_env:
        environment.update(extra_env)
        if "OPENCODE_CONFIG_CONTENT" in extra_env:
            # Do not let an inherited permission override weaken the verified policy.
            environment.pop("OPENCODE_PERMISSION", None)
    if cwd is not None:
        # OpenCode v2 resolves the run location from PWD before process.cwd().
        # PowerShell may preserve a stale inherited PWD, so pin it to this job.
        environment["PWD"] = str(Path(cwd).resolve())
    return subprocess.run(
        _command(executable, arguments),
        cwd=str(cwd) if cwd is not None else None,
        env=environment,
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


def _worker_permission_config() -> dict[str, Any]:
    return {
        "$schema": "https://opencode.ai/config.json",
        "permissions": [
            {"action": action, "resource": resource, "effect": effect}
            for action, resource, effect in _EXPECTED_AGENT_RULES
        ],
    }


def _verify_effective_worker_permissions(executable: str, root: Path) -> None:
    """Verify the CLI's resolved config contains the exact deny-by-default policy.

    The resolved config can contain unrelated local settings or secrets. Never
    include its raw output in logs or exception messages.
    """
    try:
        result = _run_capture(
            executable,
            ["debug", "--standalone", "config"],
            timeout=30,
            cwd=root,
            extra_env={
                "OPENCODE_CONFIG_CONTENT": json.dumps(
                    _worker_permission_config(),
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
            },
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise OpenCodeCLIError(
            "Could not verify OpenCode's resolved read-only permission policy; Worker dispatch is blocked."
        ) from exc
    if result.returncode != 0:
        raise OpenCodeCLIError(
            "OpenCode could not resolve its effective permission configuration; Worker dispatch is blocked."
        )
    try:
        entries = json.loads(result.stdout or "")
    except json.JSONDecodeError as exc:
        raise OpenCodeCLIError(
            "OpenCode debug config did not return parseable JSON; effective permissions cannot be verified."
        ) from exc
    # v2.2.5 debug config returns Config.Entry[] in source precedence order.
    # Config.latest(entries, "permissions") selects the last document that
    # actually defines this field. A managed override therefore fails closed.
    effective_permissions = None
    if isinstance(entries, list):
        for entry in entries:
            if not isinstance(entry, dict) or entry.get("type") != "document":
                continue
            info = entry.get("info")
            if isinstance(info, dict) and "permissions" in info:
                effective_permissions = info.get("permissions")
    expected = _worker_permission_config()["permissions"]
    if effective_permissions != expected:
        raise OpenCodeCLIError(
            "OpenCode's resolved permissions do not match the approved read/glob-only policy; Worker dispatch is blocked."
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

    session_help = _run_capture(executable, ["session", "--help"])
    if session_help.returncode != 0:
        raise OpenCodeCLIError(
            "OpenCode session --help failed; session export is required for safe recovery: "
            + _redact(session_help.stderr[-1200:])
        )
    session_help_text = session_help.stdout + "\n" + session_help.stderr
    if not re.search(r"(?i)\bexport\b", session_help_text):
        raise OpenCodeCLIError(
            "OpenCode CLI does not advertise session export; safe completion recovery is unavailable."
        )
    # `auth list` and `debug config` are server-backed in v2.2.5. Run them
    # against a private server so they inherit this process environment and
    # inspect the same isolated config context as `opencode run --standalone`.
    auth_result = _run_capture(
        executable, ["auth", "--standalone", "list", "--format", "json"], cwd=root
    )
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

    agent_path = root / ".opencode" / "agents" / f"{AGENT_ID}.md"
    if not agent_path.is_file():
        raise OpenCodeCLIError(f"Required restricted Worker Agent is missing: {agent_path}")
    agent_policy_sha256 = _validate_worker_agent(agent_path)
    _verify_effective_worker_permissions(executable, root)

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


def _validate_worker_agent(agent_path: Path, agent_id: str | None = None) -> str:
    """Fail closed unless the project Agent has the exact approved policy for its role."""
    try:
        raw = agent_path.read_bytes()
        content = raw.decode("utf-8").replace(chr(13) + chr(10), chr(10))
    except (OSError, UnicodeDecodeError) as exc:
        raise OpenCodeCLIError(f"Restricted Worker Agent is unreadable: {agent_path}") from exc
    if not content.startswith("---" + chr(10)):
        raise OpenCodeCLIError("Restricted Worker Agent has no valid YAML frontmatter.")
    end = content.find(chr(10) + "---" + chr(10), 4)
    if end < 0:
        raise OpenCodeCLIError("Restricted Worker Agent has no closing YAML frontmatter marker.")
    frontmatter = content[4:end]
    if "mode: primary" not in frontmatter.splitlines():
        raise OpenCodeCLIError("Restricted Worker Agent must use mode: primary.")
    if "permissions:" not in frontmatter.splitlines():
        raise OpenCodeCLIError("Restricted Worker Agent must declare V2 permissions.")
    if frontmatter.splitlines().count("mode: primary") != 1:
        raise OpenCodeCLIError("Restricted Worker Agent must declare mode: primary exactly once.")
    if frontmatter.splitlines().count("permissions:") != 1:
        raise OpenCodeCLIError("Restricted Worker Agent must declare permissions exactly once.")
    rules = []
    current = None
    description_seen = False
    for line in frontmatter.splitlines():
        if not line.strip():
            continue
        if line.startswith("description: ") and not description_seen:
            description_seen = True
            continue
        if line in {"mode: primary", "permissions:"}:
            continue
        if line.startswith("  - action: "):
            if current is not None:
                rules.append((current.get("action"), current.get("resource"), current.get("effect")))
            current = {"action": line.split(":", 1)[1].strip().strip('"').strip("'")}
        elif current is not None and line.startswith("    resource: "):
            current["resource"] = line.split(":", 1)[1].strip().strip('"').strip("'")
        elif current is not None and line.startswith("    effect: "):
            current["effect"] = line.split(":", 1)[1].strip()
        else:
            raise OpenCodeCLIError(
                "Restricted Worker Agent contains an unapproved frontmatter field or permission entry."
            )
    if current is not None:
        rules.append((current.get("action"), current.get("resource"), current.get("effect")))
    if not description_seen:
        raise OpenCodeCLIError("Restricted Worker Agent description is missing.")
    expected_id = agent_id or (
        TRANSLATOR_AGENT_ID if agent_path.name == f"{TRANSLATOR_AGENT_ID}.md" else AGENT_ID
    )
    if expected_id == TRANSLATOR_AGENT_ID:
        if agent_path.name != f"{TRANSLATOR_AGENT_ID}.md":
            raise OpenCodeCLIError(
                f"Agent ID and path mismatch: expected {TRANSLATOR_AGENT_ID}.md, got {agent_path.name}"
            )
        if tuple(rules) != _EXPECTED_TRANSLATOR_RULES:
            raise OpenCodeCLIError(
                "Restricted Translator Agent permissions differ from the approved glossary-read-only policy; "
                "Worker dispatch is blocked."
            )
    else:
        if agent_path.name != f"{AGENT_ID}.md":
            raise OpenCodeCLIError(
                f"Agent ID and path mismatch: expected {AGENT_ID}.md, got {agent_path.name}"
            )
        if tuple(rules) != _EXPECTED_AGENT_RULES:
            raise OpenCodeCLIError(
                "Restricted Worker Agent permissions differ from the approved read/glob-only policy; "
                "Worker dispatch is blocked."
            )
    return _sha256(raw)


def _resolve_project_output_path(root: Path, value: str | Path | None, label: str) -> str | None:
    if value is None or not str(value).strip():
        return None
    candidate = Path(value).expanduser()
    if not candidate.is_absolute():
        candidate = root / candidate
    resolved = candidate.resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise OpenCodeCLIError(
            f"Worker {label} must remain inside the project root: {resolved}"
        ) from exc
    return str(resolved)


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


def _last_message_id(events: list[dict[str, Any]]) -> str | None:
    last_id: str | None = None
    for event in events:
        part = event.get("part") if isinstance(event.get("part"), dict) else {}
        cand = (
            part.get("messageID")
            or part.get("message_id")
            or event.get("messageID")
            or event.get("message_id")
        )
        if isinstance(cand, str) and cand.strip():
            last_id = cand.strip()
    return last_id


def _final_text(events: list[dict[str, Any]]) -> str:
    """Reassemble all text parts from the final assistant message in CLI JSONL."""
    entries: list[tuple[str | None, str]] = []
    last_message_id: str | None = None
    for event in events:
        if event.get("type") != "text":
            continue
        part = event.get("part")
        if not isinstance(part, dict):
            continue
        value = part.get("text")
        if not isinstance(value, str) or not value.strip():
            continue
        message_id = part.get("messageID") or part.get("message_id")
        message_id = message_id if isinstance(message_id, str) and message_id else None
        entries.append((message_id, value))
        if message_id:
            last_message_id = message_id

    if not entries:
        return ""
    if last_message_id:
        final_parts = [value for message_id, value in entries if message_id == last_message_id]
        return "\n".join(final_parts).strip()
    # Older/custom event producers may omit message IDs. Preserve the legacy
    # fallback rather than concatenating potentially unrelated assistant turns.
    return entries[-1][1].strip()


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
    executable: str,
    session_id: str | None,
    project_root: Path | None = None,
    *,
    target_message_id: str | None = None,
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
        # OpenCode v2.2.5 SessionTransfer.Data contains SessionMessage.Info
        # records directly: {type: "assistant", content: [...], tokens, ...}.
        # Keep compatibility with the older {info: {role}, parts: [...]} form.
        info = message.get("info") if isinstance(message.get("info"), dict) else message
        message_type = info.get("role") or info.get("type") or message.get("type")
        if message_type != "assistant":
            continue
        msg_id = info.get("id") or message.get("id")
        content = message.get("content")
        parts = content if isinstance(content, list) else message.get("parts")
        if not isinstance(parts, list):
            parts = []
        text_parts = [
            part.get("text")
            for part in parts
            if isinstance(part, dict)
            and part.get("type") == "text"
            and isinstance(part.get("text"), str)
        ]
        assistant_messages.append({
            "id": msg_id if isinstance(msg_id, str) else None,
            "text": "\n".join(text_parts).strip(),
            "finish": info.get("finish"),
            "tokens": info.get("tokens") if isinstance(info.get("tokens"), dict) else {},
            "cost": info.get("cost"),
            "error": info.get("error"),
        })

    if target_message_id:
        matching = [m for m in assistant_messages if m.get("id") == target_message_id]
        last_assistant = matching[-1] if matching else {}
    else:
        last_assistant = assistant_messages[-1] if assistant_messages else {}
    usage = {}
    session_tokens = session_info.get("tokens")
    session_cache = session_tokens.get("cache") if isinstance(session_tokens, dict) else {}
    session_token_values = [
        session_tokens.get("input") if isinstance(session_tokens, dict) else None,
        session_tokens.get("output") if isinstance(session_tokens, dict) else None,
        session_tokens.get("reasoning") if isinstance(session_tokens, dict) else None,
        session_cache.get("read") if isinstance(session_cache, dict) else None,
        session_cache.get("write") if isinstance(session_cache, dict) else None,
    ]
    has_session_tokens = any(
        isinstance(value, (int, float)) and not isinstance(value, bool)
        for value in session_token_values
    )
    if isinstance(session_tokens, dict) and has_session_tokens:
        usage = {
            "input_tokens": session_tokens.get("input", 0),
            "output_tokens": session_tokens.get("output", 0),
            "reasoning_tokens": session_tokens.get("reasoning", 0),
            "cache_read_tokens": session_cache.get("read", 0) if isinstance(session_cache, dict) else 0,
            "cache_write_tokens": session_cache.get("write", 0) if isinstance(session_cache, dict) else 0,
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

    session_cost = session_info.get("cost")
    if isinstance(session_cost, (int, float)) and not isinstance(session_cost, bool):
        usage = dict(usage)
        usage["cost_usd"] = float(session_cost)
        usage["cost_source"] = "session_export"

    return {
        "session_id": session_id,
        "last_message_id": last_assistant.get("id"),
        "assistant_message_count": len(assistant_messages),
        "final_text": last_assistant.get("text") or "",
        "finish": last_assistant.get("finish"),
        "usage": usage,
        "error": last_assistant.get("error"),
    }


def _long_rate_limit_retry_error(
    events: list[dict[str, Any]], max_retry_after_ms: int = 120_000
) -> str | None:
    """Detect when OpenCode CLI is sleeping on a multi-minute/multi-hour 429 retry."""
    if not events:
        return None
    last_event = events[-1]
    if last_event.get("type") != "retry":
        return None
    error = last_event.get("error")
    if not isinstance(error, dict):
        return None
    error_type = str(error.get("type") or "")
    status = error.get("status")
    retry_after_ms = last_event.get("retryAfterMs")
    if not isinstance(retry_after_ms, (int, float)):
        retry_after_ms = error.get("retryAfterMs")
    if (error_type == "provider.rate-limit" or status == 429) and isinstance(
        retry_after_ms, (int, float)
    ) and retry_after_ms > max_retry_after_ms:
        message = error.get("message") or "Rate limit exceeded."
        return _redact(
            f"Provider rate-limit exceeded ({message}; retryAfterMs={int(retry_after_ms)})."
        )[:1200]
    return None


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
    except (OSError, ProcessLookupError, SystemError):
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

    def _find_active_worker(
        self,
        root: Path,
        *,
        role: str,
        worker_slot: str,
        model_id: str,
        input_signature: str | None,
        task_sha256: str,
        agent_policy_sha256: str,
        artifact_path: str | None,
        result_path: str | None,
        requested_session_id: str | None = None,
    ) -> dict[str, Any] | None:
        """Reattach an orphaned dispatch instead of creating a duplicate Worker."""
        jobs_root = root / "data" / "runtime" / "opencode" / "cli_jobs"
        if not jobs_root.is_dir():
            return None
        unresolved = []
        completed_matches = []
        expected_artifact = str(Path(artifact_path).resolve()) if artifact_path else None
        expected_result = str(Path(result_path).resolve()) if result_path else None

        for record_path in jobs_root.glob("*/job.json"):
            try:
                record = json.loads(record_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(record, dict):
                continue
            if record.get("role") != role or record.get("worker_slot") != worker_slot:
                continue
            state = record.get("state")
            if state in {"starting", "running", "outcome_unknown"}:
                unresolved.append((record_path, record))
            elif state == "completed":
                same_completed_input = (
                    record.get("model_id") == model_id
                    and record.get("input_signature") == input_signature
                    and record.get("task_sha256") == task_sha256
                    and record.get("agent_policy_sha256") == agent_policy_sha256
                    and record.get("artifact_path") == expected_artifact
                    and record.get("result_path") == expected_result
                    and record.get("requested_session_id") == requested_session_id
                )
                if same_completed_input:
                    completed_matches.append((record_path, record))

        if len(unresolved) > 1:
            ids = ", ".join(str(item[1].get("job_id") or item[0].parent.name) for item in unresolved[:5])
            raise OpenCodeCLIError(
                f"Multiple unresolved CLI Jobs occupy worker slot {worker_slot!r}: {ids}. "
                "No new Worker was dispatched."
            )

        if unresolved:
            record_path, record = unresolved[0]
            same_input = (
                record.get("model_id") == model_id
                and record.get("input_signature") == input_signature
                and record.get("task_sha256") == task_sha256
                and record.get("agent_policy_sha256") == agent_policy_sha256
                and record.get("artifact_path") == expected_artifact
                and record.get("result_path") == expected_result
                and record.get("requested_session_id") == requested_session_id
            )
            if not same_input:
                raise OpenCodeCLIError(
                    f"Unresolved CLI Job {record.get('job_id') or record_path.parent.name} already "
                    f"occupies worker slot {worker_slot!r} with different model/input/task/Agent-policy/output identity. "
                    "Reconcile that exact Job before dispatching changed input."
                )
            job_id = str(record.get("job_id") or record_path.parent.name)
            paths, refreshed = self._refresh(root, job_id)
            state = str(refreshed.get("state") or "outcome_unknown")
            return {
                "job_id": job_id,
                "session_id": refreshed.get("session_id"),
                "sessionId": refreshed.get("session_id"),
                "requested_session_id": refreshed.get("requested_session_id"),
                "session_continued": bool(refreshed.get("session_continued", False)),
                "session_mismatch": bool(refreshed.get("session_mismatch", False)),
                "last_message_id": refreshed.get("last_message_id"),
                "pid": refreshed.get("pid"),
                "state": state,
                "engine": "opencode_cli",
                "recovered_existing": True,
                "start_failed": bool(refreshed.get("start_failed", False)),
                "error": refreshed.get("error"),
            }

        if len(completed_matches) > 1:
            ids = ", ".join(str(item[1].get("job_id") or item[0].parent.name) for item in completed_matches[:5])
            raise OpenCodeCLIError(
                f"Multiple completed CLI Jobs match worker slot {worker_slot!r} and its exact inputs: {ids}. "
                "No new Worker was dispatched; reconcile the existing artifacts."
            )
        if completed_matches:
            record_path, record = completed_matches[0]
            job_id = str(record.get("job_id") or record_path.parent.name)
            events_path = Path(str(record.get("events_path") or record_path.with_name("events.jsonl")))
            if record.get("artifact_path"):
                from scripts.worker_artifacts import prepare_worker_artifact, worker_artifact_paths
                art_paths = worker_artifact_paths(record["artifact_path"])
                if not art_paths["ready"].is_file() or not art_paths["staging"].is_file():
                    events = _read_events(events_path)
                    final_text = _final_text(events)
                    if not final_text:
                        sess_id = _session_id(events) or record.get("session_id")
                        final_text = _session_export_summary(resolve_cli() or "", sess_id, project_root=root).get("final_text") or ""
                    if final_text:
                        prepare_worker_artifact(
                            record["artifact_path"],
                            content=final_text,
                            role=str(record.get("role") or role),
                            model_id=str(record.get("model_id") or model_id),
                            input_signature=str(record.get("input_signature") or ""),
                        )
            if record.get("result_path") and not Path(record["result_path"]).is_file():
                events = _read_events(events_path)
                final_text = _final_text(events)
                if not final_text:
                    sess_id = _session_id(events) or record.get("session_id")
                    final_text = _session_export_summary(resolve_cli() or "", sess_id, project_root=root).get("final_text") or ""
                if final_text:
                    _atomic_text(Path(record["result_path"]), final_text)
            return {
                "job_id": job_id,
                "session_id": record.get("session_id"),
                "sessionId": record.get("session_id"),
                "requested_session_id": record.get("requested_session_id"),
                "session_continued": bool(record.get("session_continued", False)),
                "session_mismatch": bool(record.get("session_mismatch", False)),
                "last_message_id": record.get("last_message_id"),
                "pid": record.get("pid"),
                "state": "completed",
                "engine": "opencode_cli",
                "recovered_existing": True,
                "start_failed": False,
                "error": record.get("error"),
            }
        return None

    def start_worker(
        self,
        *,
        raw_root: str,
        role: str,
        task: str,
        model_id: str,
        worker_slot: str,
        session_strategy: str = "new",
        session_id: str | None = None,
        allow_over_limit: bool = False,
        artifact_path: str | None = None,
        input_signature: str | None = None,
        result_path: str | None = None,
        **_ignored: Any,
    ) -> dict[str, Any]:
        requested_session_id = (
            str(session_id).strip()
            if session_id is not None and str(session_id).strip()
            else None
        )
        strategy = str(session_strategy or ("reuse" if requested_session_id else "new")).casefold()
        if strategy not in {"new", "reuse"} or (strategy == "reuse" and not requested_session_id):
            raise OpenCodeCLIError(
                f"OpenCode CLI adapter supports session_strategy='new' or 'reuse' with explicit session_id only; "
                f"received session_strategy={session_strategy!r}, session_id={requested_session_id!r}."
            )
        del allow_over_limit  # Model admission is governed by the selected Go catalogue/policy.
        executable = resolve_cli()
        if not executable:
            raise OpenCodeCLIError("OpenCode CLI was not found on PATH.")
        root = Path(raw_root).resolve()
        artifact_target = _resolve_project_output_path(root, artifact_path, "artifact_path")
        result_target = _resolve_project_output_path(root, result_path, "result_path")
        agent_id = _agent_id_for_role(role)
        agent_path = root / ".opencode" / "agents" / f"{agent_id}.md"
        if not agent_path.is_file():
            raise OpenCodeCLIError(f"Required restricted Worker Agent is missing: {agent_path}")
        agent_policy_sha256 = _validate_worker_agent(agent_path)
        task_bytes = str(task).encode("utf-8")
        task_sha256 = _sha256(task_bytes)
        selected_model = cli_model_id(model_id)

        existing = self._find_active_worker(
            root,
            role=str(role),
            worker_slot=str(worker_slot),
            model_id=str(model_id),
            input_signature=input_signature,
            task_sha256=task_sha256,
            agent_policy_sha256=agent_policy_sha256,
            artifact_path=artifact_target,
            result_path=result_target,
            requested_session_id=requested_session_id,
        )
        if existing is not None:
            return existing

        job_id = "cli-" + uuid.uuid4().hex
        paths = self._job_paths(root, job_id)
        paths["directory"].mkdir(parents=True, exist_ok=False)
        _atomic_text(paths["task"], str(task))
        record: dict[str, Any] = {
            "schema_version": 1,
            "engine": "opencode_cli",
            "job_id": job_id,
            "role": str(role),
            "worker_slot": str(worker_slot),
            "model_id": str(model_id),
            "cli_model_id": selected_model,
            "input_signature": input_signature,
            "task_sha256": task_sha256,
            "agent_policy_sha256": agent_policy_sha256,
            "task_file": str(paths["task"].resolve()),
            "events_path": str(paths["events"].resolve()),
            "stderr_path": str(paths["stderr"].resolve()),
            "project_root": str(root),
            "artifact_path": artifact_target,
            "result_path": result_target,
            "pid": None,
            "session_id": None,
            "requested_session_id": requested_session_id,
            "session_continued": False,
            "session_mismatch": False,
            "last_message_id": None,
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
            "--agent", agent_id,
            "--model", selected_model,
        ]
        if requested_session_id:
            arguments.extend(["--session", requested_session_id])
        arguments.extend([
            "--file", str(paths["task"].resolve()),
            "Follow the attached task instructions. Return the complete deliverable as the final assistant message, without a preamble or code fence.",
        ])
        command = _command(executable, arguments)
        environment = os.environ.copy()
        environment["NO_COLOR"] = "1"
        # The inline policy is authoritative for this Worker; ignore any
        # inherited permission override that could change its effective rules.
        environment.pop("OPENCODE_PERMISSION", None)
        # Pin OpenCode's workspace explicitly. On Windows, inherited PWD can
        # differ from the actual process cwd and redirect the session elsewhere.
        environment["PWD"] = str(root)
        # Enforce the read-only boundary through OpenCode's inline config
        # permissions as well as the Markdown Agent frontmatter. This config
        # layer is applied after project config; machine-managed policy remains
        # the administrator-controlled final authority.
        environment["OPENCODE_CONFIG_CONTENT"] = json.dumps(
            _worker_permission_config(),
            ensure_ascii=False,
            separators=(",", ":"),
        )
        try:
            sup_res = run_supervised_cli_job(
                state_dir=paths["record"].parent,
                attempt_id=job_id,
                job_id=job_id,
                output_path=paths["events"],
                command=command,
                stdout_path=paths["events"],
                stderr_path=paths["stderr"],
                cwd=str(root),
            )
            process = None
            record["supervisor_pid"] = sup_res.get("supervisor_pid")
        except Exception as exc:
            record["state"] = "failed"
            record["error"] = _redact(f"OpenCode CLI process could not start: {type(exc).__name__}: {exc}")
            record["finished_at"] = _now()
            record["start_failed"] = True
            _atomic_json(paths["record"], record)
            # Popen raising proves no Worker process was created. Return the
            # durable Job ID so the orchestrator can read this terminal failure
            # and safely move to the next authorized model.
            return {
                "job_id": job_id,
                "session_id": None,
                "sessionId": None,
                "requested_session_id": requested_session_id,
                "session_continued": False,
                "session_mismatch": False,
                "last_message_id": None,
                "pid": None,
                "state": "failed",
                "start_failed": True,
                "error": record["error"],
                "engine": "opencode_cli",
            }

        if process is not None:
            effective_pid: int | None = int(process.pid)
            process_token = _process_start_token(effective_pid)
            self._processes[job_id] = process
        else:
            raw_sup_pid = sup_res.get("supervisor_pid")
            effective_pid = int(raw_sup_pid) if raw_sup_pid else None
            process_token = _process_start_token(effective_pid) if effective_pid else None
        record["pid"] = effective_pid
        record["process_start_token"] = process_token
        record["state"] = "running"
        record["started_at"] = _now()
        record["command"] = command
        _atomic_json(paths["record"], record)
        return {
            "job_id": job_id,
            "session_id": None,
            "sessionId": None,
            "requested_session_id": requested_session_id,
            "session_continued": False,
            "session_mismatch": False,
            "last_message_id": None,
            "pid": effective_pid,
            "supervisor_pid": sup_res.get("supervisor_pid"),
            "state": "running",
            "engine": "opencode_cli",
        }

    def _terminate_verified_pid(
        self, pid: int, *, process: subprocess.Popen | None, job_id: str
    ) -> None:
        try:
            if pid > 0 and _pid_running(pid):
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
            rate_limit_err = _long_rate_limit_retry_error(events)
            if rate_limit_err:
                self._terminate_verified_pid(int(process.pid), process=process, job_id=job_id)
                record.update({
                    "state": "failed",
                    "error": rate_limit_err,
                    "finished_at": _now(),
                })
                _atomic_json(paths["record"], record)
            return paths, record

        sup_state: dict[str, Any] | None = None
        sup_warning: str | None = None
        sup_path = paths["record"].parent / f"{job_id}.supervisor.json"
        if sup_path.is_file():
            try:
                cand = json.loads(sup_path.read_text(encoding="utf-8"))
                if isinstance(cand, dict):
                    rec_sup_pid = record.get("supervisor_pid")
                    cand_sup_pid = cand.get("supervisor_pid")
                    rec_created = str(record.get("created_at") or "")
                    cand_updated = str(cand.get("updated_at") or "")
                    rec_att = str(record.get("attempt_id") or "")
                    cand_att = str(cand.get("attempt_id") or "")
                    if str(cand.get("job_id") or "") != job_id:
                        sup_warning = "supervisor_job_id_mismatch"
                    elif rec_att and cand_att and rec_att != cand_att:
                        sup_warning = f"stale_supervisor_attempt:{cand_att}!={rec_att}"
                    elif rec_sup_pid and cand_sup_pid and int(rec_sup_pid) != int(cand_sup_pid):
                        sup_warning = f"stale_supervisor_pid:{cand_sup_pid}!={rec_sup_pid}"
                    elif rec_created and cand_updated and cand_updated < rec_created:
                        sup_warning = f"stale_supervisor_timestamp:{cand_updated}<{rec_created}"
                    else:
                        sup_state = cand
            except (OSError, json.JSONDecodeError, ValueError):
                sup_warning = "supervisor_json_unreadable"

        sup_has_exit = sup_state is not None and isinstance(sup_state.get("child_exit_code"), int)

        unverified_live_pid = False
        if process is None and not sup_has_exit:
            recorded_pid = int(record.get("pid") or 0)
            if _recorded_pid_matches(record):
                events = _read_events(paths["events"])
                session_id = _session_id(events)
                if session_id and session_id != record.get("session_id"):
                    record["session_id"] = session_id
                    _atomic_json(paths["record"], record)
                rate_limit_err = _long_rate_limit_retry_error(events)
                if rate_limit_err:
                    self._terminate_verified_pid(recorded_pid, process=None, job_id=job_id)
                    record.update({
                        "state": "failed",
                        "error": rate_limit_err,
                        "finished_at": _now(),
                    })
                    _atomic_json(paths["record"], record)
                return paths, record
            # A live PID with a different/unavailable creation token is
            # ambiguous: it may be a reused PID, not the original Worker.
            unverified_live_pid = _pid_running(recorded_pid)

        if unverified_live_pid and record.get("exit_code") is None:
            # A live but unverifiable PID may be the original Worker or a reused
            # PID. Do not start session-export servers, reconcile, terminate, or
            # dispatch a duplicate until process ownership can be established.
            record["state"] = "outcome_unknown"
            record["finished_at"] = None
            record["error"] = (
                "A process still owns the recorded PID, but its creation identity "
                "cannot be verified. No process was touched; reconcile this exact Job."
            )
            _atomic_json(paths["record"], record)
            return paths, record

        events = _read_events(paths["events"])
        session_id = _session_id(events) or record.get("session_id")
        req_session_id = record.get("requested_session_id")
        if req_session_id and not session_id:
            session_id = _session_id(events)
        last_message_id = _last_message_id(events) or record.get("last_message_id")
        exported = _session_export_summary(
            resolve_cli() or "",
            session_id,
            project_root=root,
            target_message_id=last_message_id if req_session_id else None,
        )
        if not last_message_id and exported.get("last_message_id") and not req_session_id:
            last_message_id = exported.get("last_message_id")
        events_final_text = _final_text(events)
        if req_session_id:
            # On continued multi-turn sessions, prefer this Job's own event text
            # or message-matched export so prior turns can never leak through.
            final_text = events_final_text or (exported.get("final_text") if last_message_id else "")
            usage = _usage(events) or exported.get("usage")
        else:
            final_text = exported.get("final_text") or events_final_text
            usage = exported.get("usage") or _usage(events)
        event_error = _event_error(events) or (
            _redact(str(exported.get("error")))[:1200] if exported.get("error") else None
        )
        terminal_reason = (exported.get("finish") if (not req_session_id or last_message_id) else None) or _terminal_reason(events)
        recovered_without_exit_code = process is None and record.get("exit_code") is None

        if process is not None:
            exit_code = int(exit_code)
        else:
            saved_code = record.get("exit_code")
            if isinstance(saved_code, int):
                exit_code = int(saved_code)
            elif sup_has_exit:
                exit_code = int(sup_state["child_exit_code"])
            else:
                exit_code = None
        if sup_warning:
            record["supervisor_identity_warning"] = sup_warning
            record["recovery_required"] = True

        if exit_code == 0:
            if final_text and terminal_reason != "error":
                state = "completed"
            elif event_error or terminal_reason == "error":
                state = "failed"
            else:
                # A clean CLI exit without a recoverable final response does not
                # prove the Worker task failed; do not trigger a blind retry.
                state = "outcome_unknown"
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

        session_continued = bool(req_session_id and session_id == req_session_id)
        session_mismatch = bool(req_session_id and session_id and session_id != req_session_id)
        record.update({
            "state": state,
            "session_id": session_id,
            "requested_session_id": req_session_id,
            "session_continued": session_continued,
            "session_mismatch": session_mismatch,
            "last_message_id": last_message_id,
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
                    "requested_session_id": record.get("requested_session_id"),
                    "session_continued": bool(record.get("session_continued", False)),
                    "session_mismatch": bool(record.get("session_mismatch", False)),
                    "last_message_id": record.get("last_message_id"),
                    "state": state,
                    "terminal_state": state,
                    "exit_code": record.get("exit_code"),
                }
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return {
                    "job_id": job_id,
                    "session_id": record.get("session_id"),
                    "requested_session_id": record.get("requested_session_id"),
                    "session_continued": bool(record.get("session_continued", False)),
                    "session_mismatch": bool(record.get("session_mismatch", False)),
                    "last_message_id": record.get("last_message_id"),
                    "state": "running",
                    "terminal_state": "running",
                    "pid": record.get("pid"),
                }
            time.sleep(min(max(0.1, float(poll_interval)), remaining))

    def job_result(self, *, job_id: str, raw_root: str, **_ignored: Any) -> dict[str, Any]:
        paths, record = self._refresh(Path(raw_root).resolve(), job_id)
        state = str(record.get("state") or "outcome_unknown")
        events = _read_events(paths["events"])
        result = ""
        if state == "completed":
            # Python's atomic result/staging files are populated from the
            # Session Export final assistant message and outrank event fragments.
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
        if not result:
            result = _final_text(events)
        usage = record.get("usage") if isinstance(record.get("usage"), dict) else _usage(events)
        return {
            "job_id": job_id,
            "session_id": record.get("session_id") or _session_id(events),
            "requested_session_id": record.get("requested_session_id"),
            "session_continued": bool(record.get("session_continued", False)),
            "session_mismatch": bool(record.get("session_mismatch", False)),
            "last_message_id": record.get("last_message_id") or _last_message_id(events),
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


def run_supervised_cli_job(
    *,
    state_dir: Path,
    attempt_id: str,
    job_id: str,
    output_path: Path,
    command: list[str],
    stdout_path: Path | None = None,
    stderr_path: Path | None = None,
    cwd: str | None = None,
) -> dict[str, Any]:
    """Dispatch or reconnect to a detached LocalWorkerSupervisor owning the CLI subprocess."""
    from scripts.local_worker_supervisor import LocalWorkerSupervisor, spawn_detached_supervisor

    sup = LocalWorkerSupervisor(state_dir)
    can, reason = sup.can_dispatch(attempt_id)
    if not can:
        st = sup.reconcile_on_reconnect(attempt_id)
        return {
            "dispatched": False,
            "reason": reason,
            "attempt_id": attempt_id,
            "job_id": job_id,
            "local_state": st.local_state if st else "unknown",
            "remote_state": st.remote_state if st else "unknown",
        }
    sup_pid = spawn_detached_supervisor(
        state_dir=state_dir,
        chunk_id=attempt_id,
        attempt_id=attempt_id,
        job_id=job_id,
        output_path=output_path,
        child_cmd=command,
        stdout_path=stdout_path,
        stderr_path=stderr_path,
        cwd=cwd,
    )
    return {
        "dispatched": True,
        "reason": "started",
        "attempt_id": attempt_id,
        "job_id": job_id,
        "supervisor_pid": sup_pid,
    }
