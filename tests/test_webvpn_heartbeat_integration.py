import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

import requests

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import literature_harvester as lh


def _make_cookie_file(directory: Path, name: str = "cookies.json") -> Path:
    p = directory / name
    p.write_text(
        json.dumps([{"domain": "libywn.ucas.ac.cn", "name": "CASTGC", "value": "dummy-secret"}]),
        encoding="utf-8",
    )
    return p


def _make_status_file(
    directory: Path,
    *,
    state: str = "HEALTHY",
    checked_at: str | None = None,
    cookie_file: Path | None = None,
    raw_text: str | None = None,
) -> Path:
    p = directory / "status.json"
    if raw_text is not None:
        p.write_text(raw_text, encoding="utf-8")
        return p
    if checked_at is None:
        checked_at = datetime.now(timezone.utc).isoformat()
    payload = {
        "state": state,
        "checked_at": checked_at,
        "cookie_file": str(cookie_file) if cookie_file else "",
    }
    p.write_text(json.dumps(payload), encoding="utf-8")
    return p


class TestWebVpnHeartbeatIntegration(unittest.TestCase):
    def _build_downloader(self, tmpdir: Path, cookie_path: Path, status_path: Path) -> lh.WebVpnDownloader:
        dl = lh.WebVpnDownloader()
        dl.heartbeat_status_path = status_path
        return dl

    def test_1_fresh_healthy_heartbeat_reused_without_getCurrentUser(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cookie_path = _make_cookie_file(root)
            status_path = _make_status_file(root, state="HEALTHY", cookie_file=cookie_path)
            dl = self._build_downloader(root, cookie_path, status_path)
            mock_sess = MagicMock()
            with patch.object(lh, "WEBVPN_COOKIE_PATHS", [cookie_path]), patch.object(
                lh.requests, "Session", return_value=mock_sess
            ):
                ok = dl.ensure_session()
            self.assertTrue(ok)
            self.assertTrue(dl.vpn_healthy)
            mock_sess.get.assert_not_called()

    def test_2_expired_healthy_heartbeat_falls_back_to_realtime_auth(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cookie_path = _make_cookie_file(root)
            old_ts = (datetime.now(timezone.utc) - timedelta(seconds=400)).isoformat()
            status_path = _make_status_file(root, state="HEALTHY", checked_at=old_ts, cookie_file=cookie_path)
            dl = self._build_downloader(root, cookie_path, status_path)
            mock_sess = MagicMock()
            mock_resp = MagicMock(status_code=200)
            mock_resp.json.return_value = {"success": True}
            mock_sess.get.return_value = mock_resp
            with patch.object(lh, "WEBVPN_COOKIE_PATHS", [cookie_path]), patch.object(
                lh.requests, "Session", return_value=mock_sess
            ):
                ok = dl.ensure_session()
            self.assertTrue(ok)
            mock_sess.get.assert_called_once()

    def test_3_non_healthy_missing_or_corrupt_falls_back_to_realtime_auth(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cookie_path = _make_cookie_file(root)
            for case in ("non_healthy", "missing", "corrupt"):
                if case == "non_healthy":
                    status_path = _make_status_file(root, state="AUTH_EXPIRED", cookie_file=cookie_path)
                elif case == "missing":
                    status_path = root / "does_not_exist.json"
                else:
                    status_path = _make_status_file(root, raw_text="{not-json")
                dl = self._build_downloader(root, cookie_path, status_path)
                mock_sess = MagicMock()
                mock_resp = MagicMock(status_code=200)
                mock_resp.json.return_value = {"success": True}
                mock_sess.get.return_value = mock_resp
                with patch.object(lh, "WEBVPN_COOKIE_PATHS", [cookie_path]), patch.object(
                    lh.requests, "Session", return_value=mock_sess
                ):
                    ok = dl.ensure_session()
                self.assertTrue(ok, msg=f"Failed case: {case}")
                mock_sess.get.assert_called_once()

    def test_4_cookie_file_mismatch_does_not_reuse_heartbeat(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cookie_path = _make_cookie_file(root, "active.json")
            other_cookie = _make_cookie_file(root, "other.json")
            status_path = _make_status_file(root, state="HEALTHY", cookie_file=other_cookie)
            dl = self._build_downloader(root, cookie_path, status_path)
            mock_sess = MagicMock()
            mock_resp = MagicMock(status_code=200)
            mock_resp.json.return_value = {"success": True}
            mock_sess.get.return_value = mock_resp
            with patch.object(lh, "WEBVPN_COOKIE_PATHS", [cookie_path]), patch.object(
                lh.requests, "Session", return_value=mock_sess
            ):
                ok = dl.ensure_session()
            self.assertTrue(ok)
            mock_sess.get.assert_called_once()

    def test_5_http_401_trips_auth_expired(self):
        dl = lh.WebVpnDownloader()
        dl.vpn_healthy = True
        dl.session = MagicMock()
        dl.session.get.return_value = MagicMock(status_code=401, content=b"", headers={})
        res = dl.download_via_webvpn("10.1038/s41586-024-00001-1")
        self.assertIsNone(res)
        self.assertFalse(dl.vpn_healthy)

    def test_6_login_page_redirect_or_html_trips_auth_expired(self):
        dl = lh.WebVpnDownloader()
        dl.vpn_healthy = True
        dl.session = MagicMock()
        dl.session.get.return_value = MagicMock(
            status_code=200,
            url="https://libywn.ucas.ac.cn/login",
            headers={"Content-Type": "text/html"},
            content=b"<html><body>UCAS Login</body></html>",
            text="<html><body>UCAS Login</body></html>",
        )
        res = dl.download_via_webvpn("10.1038/s41586-024-00001-1")
        self.assertIsNone(res)
        self.assertFalse(dl.vpn_healthy)

    def test_7_http_403_with_valid_getCurrentUser_does_not_trip_vpn(self):
        dl = lh.WebVpnDownloader()
        dl.vpn_healthy = True
        dl.session = MagicMock()
        r_403 = MagicMock(status_code=403, content=b"Forbidden", headers={})
        r_auth = MagicMock(status_code=200)
        r_auth.json.return_value = {"success": True}
        dl.session.get.side_effect = [r_403, r_auth]
        res = dl.download_via_webvpn("10.1038/s41586-024-00001-1")
        self.assertIsNone(res)
        self.assertTrue(dl.vpn_healthy)

    def test_8_network_timeout_does_not_trip_auth_expired(self):
        dl = lh.WebVpnDownloader()
        dl.vpn_healthy = True
        dl.session = MagicMock()
        dl.session.get.side_effect = requests.Timeout("read timed out")
        res = dl.download_via_webvpn("10.1038/s41586-024-00001-1")
        self.assertIsNone(res)
        self.assertTrue(dl.vpn_healthy)

    def test_9_after_vpn_tripped_oa_only_discovery_still_runs(self):
        harvester = lh.LiteratureHarvester()
        harvester.vpn_downloader.vpn_healthy = False
        with patch.object(harvester, "get_excluded_dois", return_value=set()), patch.object(
            harvester, "select_rotated_queries", return_value=["hydrogen"]
        ), patch.object(lh.requests, "get") as mock_get:
            mock_resp = MagicMock(status_code=200)
            mock_resp.json.return_value = {"results": []}
            mock_get.return_value = mock_resp
            try:
                harvester.discover_and_download_fresh_paper("guoke_lowcarbon", min_figures=3)
            except RuntimeError:
                pass  # Expected when mocked OpenAlex returns 0 results
            self.assertGreater(mock_get.call_count, 0)
            called_params = mock_get.call_args_list[0].kwargs.get("params", {})
            self.assertIn("is_oa:true", called_params.get("filter", ""))

    def test_10_vpn_failure_does_not_abort_downstream_pipeline_chain(self):
        # Verify _download_pdf_3tier still returns Tier 1 Direct OA even when WebVPN is tripped
        harvester = lh.LiteratureHarvester()
        harvester.vpn_downloader.vpn_healthy = False
        fake_pdf = b"%PDF-1.7\n" + (b"0" * 230_000)
        with patch.object(
            harvester, "_resolve_direct_oa_urls", return_value=["https://example.org/open.pdf"]
        ), patch.object(lh.requests, "get", return_value=MagicMock(status_code=200, content=fake_pdf)):
            pdf_bytes, source = harvester._download_pdf_3tier("10.1038/s41586-024-00001-1")
        self.assertEqual(pdf_bytes, fake_pdf)
        self.assertTrue(source.startswith("Tier1_Direct_OA"))


if __name__ == "__main__":
    unittest.main()
