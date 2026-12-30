"""Check local-only routing, seeking, and background job state."""

from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch

from vodclip.project import Project
from vodclip.server import Handler, Session


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        thread.start()
        cls.addClassCleanup(cls.server.server_close)
        cls.addClassCleanup(cls.server.shutdown)

    def setUp(self):
        self.server.session = Session({})
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        folder = Path(temp.name)
        source = folder / "sample.mp4"
        source.write_bytes(b"0123456789")
        self.server.session.project = Project(source, folder, 60, ["word"], [])

    def request(self, path, method="GET", data=None, **headers):
        client = HTTPConnection(*self.server.server_address, timeout=3)
        self.addCleanup(client.close)
        client.request(method, path, body=json.dumps(data) if data else None, headers=headers)
        response = client.getresponse()
        return response.status, response.headers, response.read()

    def test_page_and_api(self):
        for path in ("/", "/style.css", "/app.js", "/api/state"):
            status, headers, body = self.request(path)
            self.assertEqual(status, 200)
            self.assertTrue(body)
            self.assertEqual(headers.get("Cross-Origin-Resource-Policy"), "same-origin")
        self.assertEqual(self.request("/../settings.json")[0], 404)
        self.assertEqual(self.request("/api/state", Host="other.invalid")[0], 403)
        self.assertEqual(self.request("/api/video", Origin="https://other.invalid")[0], 403)
        self.assertEqual(self.request("/api/scan", "POST", {"source": "x"})[0], 403)
        post = {"X-Vodclip": "1", "Content-Type": "application/json"}
        self.assertEqual(self.request("/api/scan", "POST", {"model": "unknown"}, **post)[0], 400)

    def test_seek_and_head(self):
        for spec, expected in (("bytes=0-1", b"01"), ("bytes=8-", b"89"),
                               ("bytes=-3", b"789"), ("bytes=9-99", b"9")):
            status, headers, body = self.request("/api/video", Range=spec)
            self.assertEqual((status, body), (206, expected))
            self.assertTrue(headers["Content-Range"].endswith("/10"))
        status, headers, body = self.request("/api/video", "HEAD")
        self.assertEqual((status, headers["Content-Length"], body), (200, "10", b""))
        for spec in ("bytes=20-", "bytes=5-3", "bytes=-", "bytes=2-3,5-6"):
            self.assertEqual(self.request("/api/video", Range=spec)[0], 416)

    def test_job_failure_leaves_review_available(self):
        session = self.server.session
        session.phase = "scanning"
        with self.assertRaises(ValueError):
            session.start("scan", {})
        session.phase = "rendering"
        with patch("vodclip.server.export", side_effect=ValueError("Bad edit")):
            session._work("render", [])
        self.assertEqual(session.status()["error"], "Bad edit")
        self.assertEqual(session.status()["project"]["keywords"], ["word"])


if __name__ == "__main__":
    unittest.main()
