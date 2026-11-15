import json
import os
import multiprocessing
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from scripts import edge_cdp
from scripts.browser_control import normalize_text


def _mp_hold_lock(root, account_key, ready, stop, hold_seconds, path_queue=None):
    with patch("scripts.edge_cdp.ROOT", Path(root)):
        fd, path = edge_cdp._acquire_account_lock(account_key)
        if path_queue is not None:
            path_queue.put(str(path))
        ready.set()
        stop.wait(hold_seconds)
        edge_cdp._unlock_file(fd)
        try:
            os.close(fd)
        except OSError:
            pass


def _mp_hold_lock_then_sleep(root, account_key, ready, hold_seconds):
    with patch("scripts.edge_cdp.ROOT", Path(root)):
        fd, _path = edge_cdp._acquire_account_lock(account_key)
        ready.set()
        # Keep fd/lock held until process is terminated (simulated abnormal exit).
        time.sleep(hold_seconds)
        edge_cdp._unlock_file(fd)
        try:
            os.close(fd)
        except OSError:
            pass


def _spawn_lock_holder(root, account_key="guoke_lowcarbon", hold_seconds=10):
    ctx = multiprocessing.get_context("spawn")
    ready = ctx.Event()
    stop = ctx.Event()
    proc = ctx.Process(target=_mp_hold_lock, args=(root, account_key, ready, stop, hold_seconds, None))
    proc.start()
    return proc, ready, stop


def _spawn_lock_holder_with_path(root, account_key="guoke_lowcarbon", hold_seconds=10):
    ctx = multiprocessing.get_context("spawn")
    ready = ctx.Event()
    stop = ctx.Event()
    q = ctx.Queue()
    proc = ctx.Process(target=_mp_hold_lock, args=(root, account_key, ready, stop, hold_seconds, q))
    proc.start()
    return proc, ready, stop, q


def _spawn_crashing_lock_holder(root, account_key="guoke_lowcarbon", hold_seconds=30):
    ctx = multiprocessing.get_context("spawn")
    ready = ctx.Event()
    proc = ctx.Process(target=_mp_hold_lock_then_sleep, args=(root, account_key, ready, hold_seconds))
    proc.start()
    return proc, ready


class FakeLocator:
    def __init__(self, count=1, visible=True, value="国科低碳视界", enabled=True):
        self._count = count
        self._visible = visible
        self._value = value
        self._enabled = enabled

    def count(self):
        return self._count

    def is_visible(self):
        return self._visible

    def is_enabled(self):
        return self._enabled

    def evaluate(self, _script):
        return self._value


class FakePage:
    def __init__(self, url, body_text="公众号首页", account_name="国科低碳视界", closed=False):
        self.url = url
        self._body = body_text
        self._account_name = account_name
        self._closed = closed
        self.goto_calls = []
        self.closed_explicitly = False

    def is_closed(self):
        return self._closed

    def close(self):
        self.closed_explicitly = True

    def evaluate(self, script, arg=None):
        if "document.body?.innerText" in script or "bodyText" in script:
            return {
                "url": self.url,
                "title": "WeChat",
                "readyState": "complete",
                "bodyText": self._body,
                "activeTag": "BODY",
                "activeType": None,
                "visibleEditors": 0,
                "fileInputs": 0,
                "dialogs": [],
            }
        if "('value' in el" in script:
            return self._account_name
        if "form_title" in script or "account_name" in script:
            return {
                "url": self.url, "title": "WeChat",
                "form_title": {"count": 0, "visible": 0, "value": "", "text": ""},
                "form_author": {"count": 0, "visible": 0, "value": "", "text": ""},
                "form_digest": {"count": 0, "visible": 0, "value": "", "text": ""},
                "body": {"count": 0, "visible": 0, "value": "", "text": ""},
                "dirty_visible": False, "dirty_selector_error": None,
                "dialogs": [], "account_name": {"count": 1, "visible": 1, "value": self._account_name, "text": self._account_name},
                "body_image_urls": [],
            }
        if "token" in script:
            return "123456"
        return ""

    def locator(self, selector):
        if "account" in selector or selector:
            return FakeLocator(value=self._account_name)
        return FakeLocator()

    def goto(self, url, **kwargs):
        self.goto_calls.append((url, kwargs))
        self.url = url

    def wait_for_timeout(self, *_args, **_kwargs):
        return None


class FakeContext:
    def __init__(self, pages):
        self.pages = pages
        self.closed = False

    def close(self):
        self.closed = True

    def new_page(self):
        p = FakePage("https://mp.weixin.qq.com/")
        self.pages.append(p)
        return p


class FakeBrowser:
    def __init__(self, contexts):
        self.contexts = contexts
        self.closed = False

    def close(self):
        self.closed = True


class EdgeCDPTests(unittest.TestCase):
    def test_endpoint_check_available(self):
        payload = json.dumps({"Browser": "Edg/1.0", "Protocol-Version": "1.3", "webSocketDebuggerUrl": "ws://x"}).encode()
        class Resp:
            def read(self, *_a): return payload
            def __enter__(self): return self
            def __exit__(self, *a): return False
        with patch("urllib.request.urlopen", return_value=Resp()):
            result = edge_cdp.check_cdp_endpoint("http://127.0.0.1:9222")
        self.assertTrue(result["available"])
        self.assertIn("127.0.0.1:9222", result["endpoint"])

    def test_endpoint_check_unavailable_returns_action(self):
        with patch("urllib.request.urlopen", side_effect=OSError("refused")), \
             patch("scripts.edge_cdp.read_devtools_active_port", return_value=None):
            result = edge_cdp.check_cdp_endpoint("http://127.0.0.1:9222")
        self.assertFalse(result["available"])
        self.assertEqual(result.get("status"), edge_cdp.CDP_STATUS_UNAVAILABLE)

    def test_connect_existing_edge_uses_connect_over_cdp_not_launch(self):
        fake_browser = FakeBrowser([])
        fake_pw = MagicMock()
        fake_pw.chromium.connect_over_cdp.return_value = fake_browser
        fake_sync = MagicMock()
        fake_sync.start.return_value = fake_pw
        probe = {
            "status": edge_cdp.CDP_STATUS_AVAILABLE,
            "available": True,
            "mode": "classic_cdp",
            "endpoint": "http://127.0.0.1:9222",
            "connect_target": "http://127.0.0.1:9222",
        }
        with patch("scripts.edge_cdp.probe_cdp_status", return_value=probe), \
             patch("playwright.sync_api.sync_playwright", return_value=fake_sync):
            session = edge_cdp.connect_existing_edge("http://127.0.0.1:9222")
        fake_pw.chromium.connect_over_cdp.assert_called_once_with("http://127.0.0.1:9222", timeout=10000)
        self.assertFalse(hasattr(fake_pw.chromium, "launch_persistent_context") and fake_pw.chromium.launch_persistent_context.called)
        self.assertIs(session.browser, fake_browser)
        session.disconnect()

    def test_disconnect_does_not_close_user_contexts_or_pages(self):
        page = FakePage("https://mp.weixin.qq.com/")
        ctx = FakeContext([page])
        browser = FakeBrowser([ctx])
        pw = MagicMock()
        session = edge_cdp.EdgeCDPSession(playwright=pw, browser=browser, endpoint="http://127.0.0.1:9222", page=page, context=ctx)
        session.disconnect()
        self.assertFalse(ctx.closed, "user context must not be closed")
        self.assertFalse(page.closed_explicitly, "user page/tab must not be closed")
        self.assertTrue(browser.closed, "CDP browser handle should be disconnected")

    def test_find_authenticated_account_page_reuses_existing_tab(self):
        page = FakePage("https://mp.weixin.qq.com/cgi-bin/home?token=1", account_name="国科低碳视界")
        ctx = FakeContext([page])
        browser = FakeBrowser([ctx])
        found_ctx, found_page, identity = edge_cdp.find_authenticated_account_page(
            browser,
            account_key="guoke_lowcarbon",
            account_display_name="国科低碳视界",
            account_selector=".account",
        )
        self.assertIs(found_page, page)
        self.assertEqual(identity["auth_state"], "authenticated")

    def test_find_account_page_fails_closed_on_identity_mismatch(self):
        page = FakePage("https://mp.weixin.qq.com/cgi-bin/home?token=1", account_name="成核生长")
        ctx = FakeContext([page])
        browser = FakeBrowser([ctx])
        with self.assertRaises(edge_cdp.EdgeCDPAccountIdentityUnverified):
            edge_cdp.find_authenticated_account_page(
                browser,
                account_key="guoke_lowcarbon",
                account_display_name="国科低碳视界",
                account_selector=".account",
            )

    def test_find_account_page_fails_when_no_matching_tab(self):
        page = FakePage("https://example.com/", account_name="国科低碳视界")
        ctx = FakeContext([page])
        browser = FakeBrowser([ctx])
        with self.assertRaises(edge_cdp.EdgeCDPAccountTabNotFound):
            edge_cdp.find_authenticated_account_page(
                browser,
                account_key="guoke_lowcarbon",
                account_display_name="国科低碳视界",
                account_selector=".account",
            )

    def test_two_accounts_can_be_identified_on_distinct_tabs(self):
        p1 = FakePage("https://mp.weixin.qq.com/cgi-bin/home?token=1", account_name="国科低碳视界")
        p2 = FakePage("https://mp.weixin.qq.com/cgi-bin/home?token=2", account_name="成核生长")
        browser = FakeBrowser([FakeContext([p1, p2])])
        _, found1, _ = edge_cdp.find_authenticated_account_page(browser, account_key="guoke_lowcarbon", account_display_name="国科低碳视界", account_selector=".a")
        _, found2, _ = edge_cdp.find_authenticated_account_page(browser, account_key="research_subscription", account_display_name="成核生长", account_selector=".a")
        self.assertIs(found1, p1)
        self.assertIs(found2, p2)

    def test_unsaved_content_blocks_navigation(self):
        class DirtyPage(FakePage):
            def evaluate(self, script, arg=None):
                if "form_title" in script or "dirty_visible" in script:
                    return {
                        "url": self.url, "title": "WeChat",
                        "form_title": {"count": 1, "visible": 1, "value": "unsaved title", "text": "unsaved title"},
                        "form_author": {"count": 0, "visible": 0, "value": "", "text": ""},
                        "form_digest": {"count": 0, "visible": 0, "value": "", "text": ""},
                        "body": {"count": 1, "visible": 1, "value": "", "text": "draft"},
                        "dirty_visible": True, "dirty_selector_error": None,
                        "dialogs": [], "account_name": {"count": 1, "visible": 1, "value": "国科低碳视界", "text": "国科低碳视界"},
                        "body_image_urls": [],
                    }
                return super().evaluate(script, arg)
        page = DirtyPage("https://mp.weixin.qq.com/cgi-bin/home")
        with self.assertRaises(edge_cdp.EdgeCDPUnsavedContent):
            edge_cdp.ensure_page_safe_for_navigation(page, {"title": "#title", "body": "#body", "dirty_marker": ".dirty"})

    def test_endpoint_resolution_default(self):
        self.assertEqual(edge_cdp.resolve_cdp_endpoint({}), edge_cdp.DEFAULT_CDP_ENDPOINT)

    def test_open_account_session_acquires_and_releases_lock(self):
        page = FakePage("https://mp.weixin.qq.com/cgi-bin/home?token=1", account_name="国科低碳视界")
        ctx = FakeContext([page])
        browser = FakeBrowser([ctx])
        fake_session = edge_cdp.EdgeCDPSession(playwright=MagicMock(), browser=browser, endpoint="http://127.0.0.1:9222")
        account = {"display_name": "国科低碳视界", "key": "guoke_lowcarbon"}
        with tempfile.TemporaryDirectory() as temp:
            with patch("scripts.edge_cdp.ROOT", Path(temp)), \
                 patch("scripts.edge_cdp.load_account", return_value=account), \
                 patch("scripts.edge_cdp.load_browser_config", return_value={"selectors": {"account_name": ".a"}}), \
                 patch("scripts.edge_cdp.connect_existing_edge", return_value=fake_session), \
                 patch("scripts.edge_cdp.find_authenticated_account_page", return_value=(ctx, page, {"auth_state": "authenticated"})):
                session = edge_cdp.open_account_session("guoke_lowcarbon", require_unique_lock=True)
                lock = session._lock_path
                self.assertTrue(lock and lock.exists())
                session.disconnect()
                # Lock file may remain as a diagnostic lease, but the OS lock must be released.
                fd, _reacquired = edge_cdp._acquire_account_lock("guoke_lowcarbon")
                edge_cdp._unlock_file(fd)
                os.close(fd)

    def test_same_account_second_process_cannot_acquire_lock(self):
        with tempfile.TemporaryDirectory() as temp:
            proc, ready, stop = _spawn_lock_holder(temp, hold_seconds=10)
            try:
                self.assertTrue(ready.wait(5))
                with patch("scripts.edge_cdp.ROOT", Path(temp)):
                    with self.assertRaises(edge_cdp.EdgeCDPConcurrentOperation):
                        edge_cdp._acquire_account_lock("guoke_lowcarbon")
            finally:
                stop.set()
                proc.join(5)
                if proc.is_alive():
                    proc.terminate()
                    proc.join(2)

    def test_lock_remains_valid_while_holder_alive_beyond_300_seconds(self):
        with tempfile.TemporaryDirectory() as temp:
            proc, ready, stop = _spawn_lock_holder(temp, hold_seconds=10)
            try:
                self.assertTrue(ready.wait(5))
                # Age alone must never invalidate a lock held by a live process.
                with patch("scripts.edge_cdp.ROOT", Path(temp)), \
                     patch("scripts.edge_cdp.time.time", return_value=10**10):
                    with self.assertRaises(edge_cdp.EdgeCDPConcurrentOperation):
                        edge_cdp._acquire_account_lock("guoke_lowcarbon")
            finally:
                stop.set()
                proc.join(5)
                if proc.is_alive():
                    proc.terminate()
                    proc.join(2)

    def test_non_owner_cannot_release_lock(self):
        with tempfile.TemporaryDirectory() as temp:
            proc, ready, stop, q = _spawn_lock_holder_with_path(temp, hold_seconds=10)
            try:
                self.assertTrue(ready.wait(5))
                lock_path = Path(q.get(timeout=5))
                # A different session/process must not be able to release another holder's lock.
                foreign = edge_cdp.EdgeCDPSession(
                    playwright=MagicMock(), browser=MagicMock(), endpoint="http://127.0.0.1:9222",
                    account_key="guoke_lowcarbon", _lock_fd=None, _lock_path=lock_path,
                )
                foreign.disconnect()  # must not steal
                with patch("scripts.edge_cdp.ROOT", Path(temp)):
                    with self.assertRaises(edge_cdp.EdgeCDPConcurrentOperation):
                        edge_cdp._acquire_account_lock("guoke_lowcarbon")
            finally:
                stop.set()
                proc.join(5)
                if proc.is_alive():
                    proc.terminate()
                    proc.join(2)

    def test_lock_reacquired_after_holder_releases(self):
        with tempfile.TemporaryDirectory() as temp:
            with patch("scripts.edge_cdp.ROOT", Path(temp)):
                fd, _path = edge_cdp._acquire_account_lock("guoke_lowcarbon")
                edge_cdp._unlock_file(fd)
                os.close(fd)
                fd2, _path2 = edge_cdp._acquire_account_lock("guoke_lowcarbon")
                edge_cdp._unlock_file(fd2)
                os.close(fd2)

    def test_lock_reacquired_after_abnormal_exit(self):
        with tempfile.TemporaryDirectory() as temp:
            proc, ready = _spawn_crashing_lock_holder(temp)
            self.assertTrue(ready.wait(5))
            proc.terminate()
            proc.join(5)
            # OS should release the lock when the holder process exits abnormally.
            with patch("scripts.edge_cdp.ROOT", Path(temp)):
                fd, _ = edge_cdp._acquire_account_lock("guoke_lowcarbon")
                edge_cdp._unlock_file(fd)
                os.close(fd)

    def test_different_accounts_can_hold_locks_simultaneously(self):
        with tempfile.TemporaryDirectory() as temp:
            with patch("scripts.edge_cdp.ROOT", Path(temp)):
                fd1, _ = edge_cdp._acquire_account_lock("guoke_lowcarbon")
                fd2, _ = edge_cdp._acquire_account_lock("research_subscription")
                self.assertNotEqual(fd1, fd2)
                edge_cdp._unlock_file(fd1); import os as _os; _os.close(fd1)
                edge_cdp._unlock_file(fd2); _os.close(fd2)

    def test_probe_cdp_status_classic_available(self):
        payload = json.dumps({"Browser": "Edg/1.0", "Protocol-Version": "1.3", "webSocketDebuggerUrl": "ws://127.0.0.1:9222/devtools/browser/x"}).encode()
        class Resp:
            def read(self, *_a): return payload
            def __enter__(self): return self
            def __exit__(self, *a): return False
        with patch("urllib.request.urlopen", return_value=Resp()), \
             patch("scripts.edge_cdp.read_devtools_active_port", return_value=None):
            result = edge_cdp.probe_cdp_status("http://127.0.0.1:9222")
        self.assertEqual(result.get("status"), edge_cdp.CDP_STATUS_AVAILABLE)
        self.assertEqual(result.get("mode"), "classic_cdp")
        self.assertFalse(result.get("approval_may_be_required"))

    def test_probe_cdp_status_uses_devtools_active_port_when_json_version_unavailable(self):
        active = {
            "path": "C:/x/DevToolsActivePort", "port": 9222,
            "ws_path": "/devtools/browser/abc", "ws_url": "ws://127.0.0.1:9222/devtools/browser/abc",
            "http_base": "http://127.0.0.1:9222", "mtime": 1.0,
        }
        with patch("urllib.request.urlopen", side_effect=OSError("refused")), \
             patch("scripts.edge_cdp.read_devtools_active_port", return_value=active), \
             patch("scripts.edge_cdp._port_owned_by_edge", return_value=(True, {"verified": True, "listeners": [{"pid": 1, "is_edge": True}]})):
            result = edge_cdp.probe_cdp_status("http://127.0.0.1:9222")
        self.assertEqual(result.get("status"), edge_cdp.CDP_STATUS_AVAILABLE)
        self.assertEqual(result.get("mode"), "edge_user_approval")
        self.assertTrue(result.get("approval_may_be_required"))
        self.assertEqual(result.get("connect_target"), active["ws_url"])

    def test_probe_cdp_status_devtools_active_port_requires_edge_owned_port(self):
        active = {
            "path": "C:/x/DevToolsActivePort", "port": 9222,
            "ws_path": "/devtools/browser/abc", "ws_url": "ws://127.0.0.1:9222/devtools/browser/abc",
            "http_base": "http://127.0.0.1:9222", "mtime": 1.0,
        }
        with patch("urllib.request.urlopen", side_effect=OSError("refused")), \
             patch("scripts.edge_cdp.read_devtools_active_port", return_value=active), \
             patch("scripts.edge_cdp._port_owned_by_edge", return_value=(False, {"verified": False, "reason": "no_listener_pid_found"})):
            result = edge_cdp.probe_cdp_status("http://127.0.0.1:9222")
        self.assertEqual(result.get("status"), edge_cdp.CDP_STATUS_UNAVAILABLE)
        self.assertFalse(result.get("available"))

    def test_connect_edge_user_approval_mode_uses_ws_target(self):
        fake_browser = FakeBrowser([])
        fake_pw = MagicMock()
        fake_pw.chromium.connect_over_cdp.return_value = fake_browser
        fake_sync = MagicMock()
        fake_sync.start.return_value = fake_pw
        probe = {
            "status": edge_cdp.CDP_STATUS_AVAILABLE,
            "available": True,
            "mode": "edge_user_approval",
            "approval_may_be_required": True,
            "endpoint": "http://127.0.0.1:9222",
            "connect_target": "ws://127.0.0.1:9222/devtools/browser/abc",
        }
        with patch("scripts.edge_cdp.probe_cdp_status", return_value=probe), \
             patch("playwright.sync_api.sync_playwright", return_value=fake_sync):
            session = edge_cdp.connect_existing_edge(timeout_seconds=20)
        fake_pw.chromium.connect_over_cdp.assert_called_once_with("ws://127.0.0.1:9222/devtools/browser/abc", timeout=20000)
        session.disconnect()

    def test_connect_edge_user_approval_timeout_reports_not_unsupported(self):
        class TimeoutLike(Exception):
            pass
        TimeoutLike.__name__ = "TimeoutError"
        fake_pw = MagicMock()
        fake_pw.chromium.connect_over_cdp.side_effect = TimeoutLike("waiting")
        fake_sync = MagicMock()
        fake_sync.start.return_value = fake_pw
        probe = {
            "status": edge_cdp.CDP_STATUS_AVAILABLE,
            "available": True,
            "mode": "edge_user_approval",
            "approval_may_be_required": True,
            "endpoint": "http://127.0.0.1:9222",
            "connect_target": "ws://127.0.0.1:9222/devtools/browser/abc",
        }
        with patch("scripts.edge_cdp.probe_cdp_status", return_value=probe), \
             patch("playwright.sync_api.sync_playwright", return_value=fake_sync):
            with self.assertRaises(edge_cdp.EdgeCDPEndpointUnavailable) as ctx:
                edge_cdp.connect_existing_edge(timeout_seconds=5)
        self.assertIn("approval", str(ctx.exception).lower())
        self.assertNotIn("completely not supported", str(ctx.exception).lower())

    def test_connect_edge_user_approval_rejected_is_fail_closed(self):
        fake_pw = MagicMock()
        fake_pw.chromium.connect_over_cdp.side_effect = Exception("User rejected connection")
        fake_sync = MagicMock()
        fake_sync.start.return_value = fake_pw
        probe = {
            "status": edge_cdp.CDP_STATUS_AVAILABLE,
            "available": True,
            "mode": "edge_user_approval",
            "approval_may_be_required": True,
            "endpoint": "http://127.0.0.1:9222",
            "connect_target": "ws://127.0.0.1:9222/devtools/browser/abc",
        }
        with patch("scripts.edge_cdp.probe_cdp_status", return_value=probe), \
             patch("playwright.sync_api.sync_playwright", return_value=fake_sync):
            with self.assertRaises(edge_cdp.EdgeCDPConnectionRejected):
                edge_cdp.connect_existing_edge(timeout_seconds=5)


if __name__ == "__main__":
    unittest.main()
