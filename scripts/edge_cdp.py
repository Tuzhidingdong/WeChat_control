"""Unified Microsoft Edge CDP connector for reusing an already-running, logged-in browser.

Safety invariants:
- Connects to an existing Edge instance over CDP; never launches a persistent profile.
- Never copies, clears, recreates or migrates the user's Edge profile.
- Never opens QR/login windows or attempts reauthentication.
- Never closes user browser windows, contexts or tabs. Disconnect only detaches
  Playwright's CDP client from the running browser.
- Fails closed when the endpoint, target page, or account identity is ambiguous.
"""
from __future__ import annotations

import json
import os
import re
import socket
import sys
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

try:
    from .common import ROOT, read_json
    from .browser_control import (
        _read_configured_account_identity,
        classify_auth_state,
        normalize_text,
        page_probe,
        safe_auth_snapshot,
    )
    from .pipeline_resume import _process_is_alive
    from .wechat_api import load_account
except ImportError:
    from common import ROOT, read_json
    from browser_control import (
        _read_configured_account_identity,
        classify_auth_state,
        normalize_text,
        page_probe,
        safe_auth_snapshot,
    )
    from pipeline_resume import _process_is_alive
    from wechat_api import load_account

DEFAULT_CDP_ENDPOINT = "http://127.0.0.1:9222"
DEFAULT_CONNECT_TIMEOUT_SECONDS = 10.0
DEFAULT_PAGE_READY_TIMEOUT_MS = 45000
OFFICIAL_HOST = "mp.weixin.qq.com"

if os.name == "nt":
    import msvcrt
else:
    import fcntl



class EdgeCDPError(RuntimeError):
    """Base error for CDP connection and tab/account selection failures."""


class EdgeCDPEndpointUnavailable(EdgeCDPError):
    """The configured Edge remote-debugging endpoint is not reachable."""


class EdgeCDPAccountTabNotFound(EdgeCDPError):
    """No unique, positively identified WeChat tab exists for the account."""


class EdgeCDPAccountIdentityUnverified(EdgeCDPError):
    """The page exists but the configured account identity cannot be proven."""


class EdgeCDPUnsavedContent(EdgeCDPError):
    """The target tab has unsaved content and must not be navigated away."""


class EdgeCDPConcurrentOperation(EdgeCDPError):
    """Another automation process already holds the account operation lock."""


@dataclass
class EdgeCDPSession:
    playwright: Any
    browser: Any
    endpoint: str
    account_key: str | None = None
    account_display_name: str | None = None
    page: Any | None = None
    context: Any | None = None
    _lock_fd: int | None = None
    _lock_path: Path | None = None

    def disconnect(self) -> None:
        """Detach from Edge without closing user contexts, pages, or the browser.

        For Playwright's connect_over_cdp browser object, close() disconnects the
        automation client; it does not terminate the user's Edge process. We still
        never touch contexts/pages and swallow disconnect errors because the user's
        browser must remain usable regardless of automation cleanup.
        """
        try:
            browser = getattr(self, "browser", None)
            if browser is not None:
                try:
                    browser.close()
                except Exception:
                    pass
        finally:
            self.browser = None
            self.context = None
            self.page = None
            playwright = getattr(self, "playwright", None)
            if playwright is not None:
                try:
                    playwright.stop()
                except Exception:
                    pass
                self.playwright = None
            self._release_lock()

    def _release_lock(self) -> None:
        fd = self._lock_fd
        if fd is not None:
            try:
                _unlock_file(fd)
            finally:
                try:
                    os.close(fd)
                except OSError:
                    pass
            self._lock_fd = None
        self._lock_path = None


def _redact_url(url: str) -> str:
    """Drop query/fragment so diagnostics never leak tokens."""
    try:
        from urllib.parse import urlsplit, urlunsplit
        parts = urlsplit(url or "")
        return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
    except Exception:
        return "<unavailable>"


def endpoint_http_base(endpoint: str) -> str:
    value = (endpoint or DEFAULT_CDP_ENDPOINT).strip()
    if value.startswith("ws://"):
        value = "http://" + value[len("ws://"):]
    elif value.startswith("wss://"):
        value = "https://" + value[len("wss://"):]
    return value.rstrip("/")


def resolve_cdp_endpoint(
    browser_config: dict | None = None,
    runtime_config_path: str | Path | None = None,
) -> str:
    """Resolve the CDP endpoint from local gitignored runtime config or browser config.

    Precedence: explicit runtime config file -> config/edge_cdp.json ->
    browser config cdp_endpoint/cdp.endpoint -> safe default localhost:9222.
    """
    runtime_path = Path(runtime_config_path) if runtime_config_path else ROOT / "config" / "edge_cdp.json"
    if not runtime_path.is_absolute():
        runtime_path = ROOT / runtime_path
    for candidate in (runtime_path,):
        if candidate.is_file():
            try:
                payload = read_json(candidate, default={})
                if isinstance(payload, dict):
                    for key in ("cdp_endpoint", "endpoint", "url"):
                        value = payload.get(key)
                        if isinstance(value, str) and value.strip():
                            return value.strip()
                    nested = payload.get("cdp")
                    if isinstance(nested, dict):
                        for key in ("endpoint", "url"):
                            value = nested.get(key)
                            if isinstance(value, str) and value.strip():
                                return value.strip()
            except Exception:
                pass
    cfg = browser_config or {}
    value = cfg.get("cdp_endpoint")
    if isinstance(value, str) and value.strip():
        return value.strip()
    nested = cfg.get("cdp")
    if isinstance(nested, dict):
        for key in ("endpoint", "url"):
            value = nested.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return DEFAULT_CDP_ENDPOINT


def check_cdp_endpoint(endpoint: str | None = None, timeout: float = 3.0) -> dict[str, Any]:
    """Return endpoint availability details without launching Playwright."""
    endpoint = endpoint or DEFAULT_CDP_ENDPOINT
    base = endpoint_http_base(endpoint)
    url = base + "/json/version"
    try:
        request = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read(65536)
        try:
            payload = json.loads(raw.decode("utf-8", errors="replace"))
        except Exception:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        return {
            "available": True,
            "endpoint": endpoint,
            "version_url": url,
            "browser": payload.get("Browser") or payload.get("browser"),
            "protocol_version": payload.get("Protocol-Version") or payload.get("protocolVersion"),
            "websocket_debugger_url_present": bool(payload.get("webSocketDebuggerUrl")),
        }
    except Exception as exc:
        return {
            "available": False,
            "endpoint": endpoint,
            "version_url": url,
            "error_type": type(exc).__name__,
            "error": str(exc)[:300],
            "user_action": (
                "Open Microsoft Edge, visit edge://inspect/#remote-debugging, "
                "enable Remote debugging, confirm the server is running at 127.0.0.1:9222, "
                "then retry."
            ),
        }


def load_browser_config(browser_config_path: str | Path | None = None) -> dict:
    path = Path(browser_config_path) if browser_config_path else ROOT / "config" / "browser.json"
    if not path.is_absolute():
        path = ROOT / path
    if not path.is_file():
        return {}
    payload = read_json(path, default={})
    return payload if isinstance(payload, dict) else {}


def _lock_file(fd: int) -> None:
    if os.name == "nt":
        # Lock 1 byte at offset 0; non-blocking. Held until unlocked or process exit.
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    else:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock_file(fd: int) -> None:
    try:
        if os.name == "nt":
            try:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
        else:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
    except Exception:
        pass


def _acquire_account_lock(account_key: str) -> tuple[int, Path]:
    """Acquire an OS-level exclusive account lock bound to this process.

    The lock is not time-based: a live holder cannot be stolen, and an abnormal
    process exit releases the OS lock so a later process can acquire it.
    """
    lock_dir = ROOT / "data" / "runtime" / "edge_cdp_locks"
    lock_dir.mkdir(parents=True, exist_ok=True)
    safe_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", account_key)
    lock_path = lock_dir / f"{safe_name}.lock"
    fd = None
    try:
        fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
        try:
            _lock_file(fd)
        except (BlockingIOError, OSError):
            raise EdgeCDPConcurrentOperation(
                f"Another process is operating on account {account_key!r}. "
                f"Refusing concurrent browser automation. Lock: {lock_path}"
            )
        lease = {
            "pid": os.getpid(),
            "hostname": socket.gethostname(),
            "account_key": account_key,
            "created_at": time.time(),
        }
        try:
            os.ftruncate(fd, 0)
            os.lseek(fd, 0, os.SEEK_SET)
            os.write(fd, json.dumps(lease, ensure_ascii=False).encode("utf-8"))
            try:
                os.fsync(fd)
            except OSError:
                pass
        except OSError:
            # Metadata is diagnostic only; the OS lock is the concurrency guard.
            pass
        return fd, lock_path
    except Exception:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        raise


def connect_existing_edge(
    endpoint: str | None = None,
    *,
    timeout_seconds: float = DEFAULT_CONNECT_TIMEOUT_SECONDS,
    browser_config: dict | None = None,
) -> EdgeCDPSession:
    """Connect to an existing Edge browser over CDP. Never launches a browser."""
    resolved_endpoint = endpoint or resolve_cdp_endpoint(browser_config)
    availability = check_cdp_endpoint(resolved_endpoint, timeout=min(timeout_seconds, 5.0))
    if not availability.get("available"):
        raise EdgeCDPEndpointUnavailable(
            "Cannot connect to the existing Microsoft Edge remote debugging endpoint "
            f"{resolved_endpoint!r}: {availability.get('error_type')}: {availability.get('error')}. "
            + str(availability.get("user_action") or "")
        )
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise EdgeCDPError(
            'Playwright is not installed. Install: python -m pip install -e ".[browser]"'
        ) from exc

    playwright = sync_playwright().start()
    browser = None
    try:
        browser = playwright.chromium.connect_over_cdp(
            resolved_endpoint,
            timeout=int(timeout_seconds * 1000),
        )
        return EdgeCDPSession(
            playwright=playwright,
            browser=browser,
            endpoint=resolved_endpoint,
        )
    except Exception as exc:
        try:
            if browser is not None:
                browser.close()
        except Exception:
            pass
        try:
            playwright.stop()
        except Exception:
            pass
        availability = check_cdp_endpoint(resolved_endpoint, timeout=min(timeout_seconds, 5.0))
        action = availability.get("user_action") or (
            "Confirm Edge remote debugging is enabled and reachable, then retry."
        )
        raise EdgeCDPEndpointUnavailable(
            "Failed to attach Playwright to the running Edge instance at "
            f"{resolved_endpoint!r}: {type(exc).__name__}: {str(exc)[:300]}. {action}"
        ) from exc


def iter_browser_pages(browser) -> Iterable[tuple[Any, Any]]:
    for context in list(getattr(browser, "contexts", []) or []):
        for page in list(getattr(context, "pages", []) or []):
            try:
                if page.is_closed():
                    continue
            except Exception:
                continue
            yield context, page


def _page_is_official_wechat(page) -> bool:
    try:
        url = str(page.url or "")
    except Exception:
        return False
    return "://" in url and OFFICIAL_HOST in url


def find_authenticated_account_page(
    browser,
    *,
    account_key: str,
    account_display_name: str,
    account_selector: str,
    required_url_contains: str | None = None,
    required_appmsgid: str | None = None,
) -> tuple[Any, Any, dict[str, Any]]:
    """Return (context, page, identity) for the unique verified account tab.

    Selection is fail-closed: the tab must be on mp.weixin.qq.com, positively
    authenticated, and show the exact configured account identity.
    """
    if not isinstance(account_selector, str) or not account_selector.strip():
        raise EdgeCDPAccountIdentityUnverified(
            "config/browser.json must define selectors.account_name so the logged-in "
            "WeChat account can be positively identified before any automation."
        )

    matches: list[tuple[Any, Any, dict[str, Any]]] = []
    inspected: list[dict[str, Any]] = []
    unknown_reasons: list[dict[str, Any]] = []
    for context, page in iter_browser_pages(browser):
        if not _page_is_official_wechat(page):
            continue
        url = str(getattr(page, "url", "") or "")
        if required_url_contains and required_url_contains not in url:
            inspected.append({"url": _redact_url(url), "reason": "url_filter_mismatch"})
            continue
        if required_appmsgid:
            try:
                from urllib.parse import parse_qs, urlsplit
                appmsgid = (parse_qs(urlsplit(url).query).get("appmsgid") or [""])[0]
            except Exception:
                appmsgid = ""
            if str(appmsgid) != str(required_appmsgid):
                inspected.append({"url": _redact_url(url), "reason": "appmsgid_mismatch"})
                continue
        try:
            snapshot = page_probe(page)
        except Exception:
            inspected.append({"url": _redact_url(url), "reason": "page_probe_failed"})
            continue
        observed_account, identity_problem = _read_configured_account_identity(page, account_selector)
        auth_state, auth_reason = classify_auth_state(
            snapshot,
            expected_account=account_display_name,
            observed_account=observed_account,
        )
        detail = {
            "url": _redact_url(url),
            "auth_state": auth_state,
            "auth_reason": identity_problem or auth_reason,
            "observed_account": normalize_text(observed_account or "") or None,
        }
        if auth_state == "authenticated":
            matches.append((context, page, detail))
        else:
            unknown_reasons.append(detail)
            inspected.append(detail)

    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        raise EdgeCDPAccountTabNotFound(
            f"Multiple authenticated WeChat tabs match account {account_key!r} "
            f"({account_display_name!r}). Close or leave open exactly one target tab, "
            f"then retry. Matches: {json.dumps([m[2] for m in matches], ensure_ascii=False)}"
        )

    if unknown_reasons:
        raise EdgeCDPAccountIdentityUnverified(
            f"Found WeChat tab(s) but could not positively verify account {account_key!r} "
            f"({account_display_name!r}). The automation stopped without opening login, "
            f"creating browsers, or guessing the account. Details: "
            f"{json.dumps(unknown_reasons[:6], ensure_ascii=False)}"
        )

    hint = "Open the correct logged-in WeChat Official Account page in the already-running Edge session"
    if required_appmsgid:
        hint += f" and navigate it to the saved draft appmsgid={required_appmsgid}"
    elif required_url_contains:
        hint += f" containing {required_url_contains!r}"
    hint += ", then retry."
    raise EdgeCDPAccountTabNotFound(
        f"No suitable WeChat tab was found for account {account_key!r} "
        f"({account_display_name!r}) in the running Edge instance. {hint} "
        f"Inspected: {json.dumps(inspected[:8], ensure_ascii=False)}"
    )


def open_account_session(
    account_key: str,
    *,
    accounts_config: Path | None = None,
    browser_config_path: str | Path | None = None,
    endpoint: str | None = None,
    require_unique_lock: bool = True,
    required_url_contains: str | None = None,
    required_appmsgid: str | None = None,
) -> EdgeCDPSession:
    """Connect to running Edge and bind the unique verified page for one account."""
    account = load_account(account_key, accounts_config)
    display_name = str(account.get("display_name") or "").strip()
    if not display_name:
        raise EdgeCDPAccountIdentityUnverified(
            f"Account {account_key!r} has no display_name; cannot verify identity."
        )
    browser_cfg = load_browser_config(browser_config_path)
    selectors = browser_cfg.get("selectors", {}) if isinstance(browser_cfg, dict) else {}
    selector = selectors.get("account_name", "") if isinstance(selectors, dict) else ""
    resolved_endpoint = endpoint or resolve_cdp_endpoint(browser_cfg)
    lock_fd = None
    lock_path = None
    session: EdgeCDPSession | None = None
    try:
        if require_unique_lock:
            lock_fd, lock_path = _acquire_account_lock(account_key)
        session = connect_existing_edge(resolved_endpoint, browser_config=browser_cfg)
        context, page, identity = find_authenticated_account_page(
            session.browser,
            account_key=account_key,
            account_display_name=display_name,
            account_selector=selector,
            required_url_contains=required_url_contains,
            required_appmsgid=required_appmsgid,
        )
        session.account_key = account_key
        session.account_display_name = display_name
        session.context = context
        session.page = page
        session._lock_fd = lock_fd
        session._lock_path = lock_path
        return session
    except Exception:
        try:
            if session is not None:
                session.disconnect()
            elif lock_fd is not None:
                try:
                    _unlock_file(lock_fd)
                finally:
                    try:
                        os.close(lock_fd)
                    except OSError:
                        pass
        finally:
            lock_fd = None
            lock_path = None
        raise


@contextmanager
def account_session(*args, **kwargs):
    session = open_account_session(*args, **kwargs)
    try:
        yield session
    finally:
        session.disconnect()


def ensure_page_safe_for_navigation(page, selectors: dict, *, allow_dirty: bool = False) -> None:
    """Fail if navigating away would discard unsaved editor content."""
    if allow_dirty:
        return
    try:
        from .browser_control import _query_summary, editor_has_unsaved_content
    except ImportError:
        from browser_control import _query_summary, editor_has_unsaved_content
    state = _query_summary(page, selectors)
    if state.get("dirty_selector_error"):
        raise EdgeCDPError(
            f"Configured dirty_marker selector is invalid: {state['dirty_selector_error']}"
        )
    if editor_has_unsaved_content(state):
        raise EdgeCDPUnsavedContent(
            "The target WeChat tab contains unsaved content or a dirty marker. "
            "Navigation is blocked. Save or discard the content manually in that tab, "
            "then retry."
        )


def diagnose_identity_failure(
    account_key: str,
    expected_name: str,
    snapshot: dict,
    observed_name: str | None,
    identity_problem: str | None,
    reason: str,
) -> dict[str, Any]:
    return {
        "status": "session_state_unknown",
        "account": account_key,
        "expected_account": expected_name,
        "observed_account": normalize_text(observed_name or "") or None,
        "reason": identity_problem or reason,
        "page": safe_auth_snapshot(snapshot),
        "action": (
            "Do not use this session for draft work. Confirm the correct WeChat "
            "account is logged in on the running Edge instance and that "
            "config/browser.json selectors.account_name uniquely identifies it."
        ),
    }


def format_endpoint_user_message(endpoint: str) -> str:
    return (
        f"Edge remote debugging is not reachable at {endpoint}. "
        "Enable it in Edge via edge://inspect/#remote-debugging and confirm "
        f"the server is running at {endpoint}, then retry."
    )
