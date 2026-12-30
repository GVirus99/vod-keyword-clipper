"""Single-user web app served on this computer's loopback interface."""

from __future__ import annotations

import json
import mimetypes
import os
import re
import subprocess
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .project import Project, export, scan, settings_from

WEB = Path(__file__).parent / "web"


class Session:
    def __init__(self, settings):
        self.lock = threading.Lock()
        self.settings = settings_from(settings)
        self.project: Project | None = None
        self.result = None
        self.phase = "idle"
        self.error = ""
        self.log = []

    def status(self):
        with self.lock:
            return dict(defaults=self.settings, phase=self.phase, log=self.log[-100:],
                        error=self.error, project=self.project.view() if self.project else None,
                        result=self.result)

    def report(self, message):
        with self.lock:
            self.log.append(str(message))
        print(message, flush=True)

    def start(self, action, data):
        with self.lock:
            if self.phase in ("scanning", "rendering"):
                raise ValueError("A job is already running. Wait for it to finish.")
            if action == "scan":
                settings = settings_from({**self.settings, **data})
                self.project = None
                self.phase = "scanning"
                clips = None
            else:
                if not self.project:
                    raise ValueError("Scan a video before exporting.")
                clips = data["clips"]
                settings = settings_from({**self.settings, **{
                    k: data[k] for k in ("height", "fps", "counter", "font") if k in data
                }})
                self.phase = "rendering"
            self.settings = settings
            self.log = []
            self.error = ""
            self.result = None
        threading.Thread(target=self._work, args=(action, clips), daemon=True).start()

    def _work(self, action, clips):
        try:
            if action == "scan":
                project = scan(self.settings, self.report)
                with self.lock:
                    self.project = project
                    self.phase = "review"
            else:
                result = export(self.project, clips, self.settings, self.report)
                with self.lock:
                    self.result = result
                    self.phase = "done"
        except Exception as exc:
            with self.lock:
                self.error = str(exc) or type(exc).__name__
                self.phase = "error"

    def open_folder(self):
        with self.lock:
            if not self.project:
                raise ValueError("No project is open.")
            path = Path(self.result["video"]).parent if self.result else self.project.folder
        if sys.platform == "win32":
            os.startfile(str(path))
        else:
            subprocess.run(["open" if sys.platform == "darwin" else "xdg-open", str(path)],
                           check=True, timeout=15)


def pick(kind):
    if kind not in ("file", "folder"):
        raise ValueError("Choose a file or a folder.")
    # Run the native picker on the main thread of a separate process.
    if sys.platform == "darwin":
        script = "POSIX path of (choose file)" if kind == "file" else "POSIX path of (choose folder)"
        command = ["osascript", "-e", script]
    else:
        script = """
import tkinter as tk
from tkinter import filedialog
import sys
tk.Tk().withdraw()
path = filedialog.askopenfilename() if sys.argv[1] == 'file' else filedialog.askdirectory()
sys.stdout.buffer.write(path.encode('utf-8'))
"""
        command = [sys.executable, "-c", script, kind]
    result = subprocess.run(command, capture_output=True)
    if result.returncode:
        if sys.platform == "darwin" and b"(-128)" in result.stderr:
            return ""
        raise ValueError("The system file picker is unavailable.")
    return result.stdout.decode("utf-8").rstrip("\r\n")


def byte_range(header, size):
    """Return inclusive offsets for a single browser media request."""
    if not header:
        return 0, size - 1
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", header)
    if not match or not any(match.groups()):
        raise ValueError
    left, right = match.groups()
    start = int(left) if left else max(0, size - int(right))
    end = min(size - 1, int(right)) if left and right else size - 1
    if start > end:
        raise ValueError
    return start, end


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _headers(self, status, content_type, size, extra=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; "
                         "object-src 'none'; base-uri 'none'; form-action 'self'")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()

    def _send(self, data, status=200, content_type="application/json; charset=utf-8"):
        if not isinstance(data, bytes):
            data = json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self._headers(status, content_type, len(data))
        if self.command != "HEAD":
            self.wfile.write(data)

    def _allowed(self):
        host = f"127.0.0.1:{self.server.server_port}"
        origin = self.headers.get("Origin")
        if (self.headers.get("Host") != host or
                origin not in (None, "http://" + host) or
                self.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site")):
            self._send({"error": "Open the local address printed by the app."}, 403)
            return False
        return True

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        if not self._allowed():
            return
        if self.path == "/api/state":
            self._send(self.server.session.status())
        elif self.path == "/api/video":
            self._video()
        elif self.path in ("/", "/app.js", "/style.css"):
            path = WEB / (self.path[1:] or "index.html")
            mime = {".html": "text/html", ".js": "text/javascript", ".css": "text/css"}
            self._send(path.read_bytes(), content_type=mime[path.suffix] + "; charset=utf-8")
        else:
            self._send({"error": "Not found"}, 404)

    def _video(self):
        project = self.server.session.project
        if not project or not project.source.is_file():
            return self._send({"error": "No video available."}, 404)
        path = project.source
        size = path.stat().st_size
        header = self.headers.get("Range")
        try:
            start, end = byte_range(header, size)
        except ValueError:
            self._headers(416, "text/plain", 0, {"Content-Range": f"bytes */{size}"})
            return
        mime = mimetypes.guess_type(path.name)[0] or ""
        if not mime.startswith("video/"):
            mime = "application/octet-stream"
        extra = {"Accept-Ranges": "bytes"}
        if header:
            extra["Content-Range"] = f"bytes {start}-{end}/{size}"
        remaining = end - start + 1
        self._headers(206 if header else 200, mime, remaining, extra)
        if self.command == "HEAD":
            return
        try:
            with path.open("rb") as f:
                f.seek(start)
                while remaining:
                    block = f.read(min(256 * 1024, remaining))
                    if not block:
                        break
                    self.wfile.write(block)
                    remaining -= len(block)
        except (BrokenPipeError, ConnectionResetError):
            pass  # Browser seeks commonly close a previous range request.

    def do_POST(self):
        if not self._allowed():
            return
        if (self.headers.get("X-Vodclip") != "1" or
                self.headers.get_content_type() != "application/json"):
            return self._send({"error": "Use the local app to start a job."}, 403)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 32 * 1024 * 1024:
                raise ValueError("Missing or oversized request.")
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise ValueError("Expected a JSON object.")
            if self.path in ("/api/scan", "/api/render"):
                self.server.session.start(self.path.split("/")[-1], data)
            elif self.path == "/api/open":
                self.server.session.open_folder()
            elif self.path == "/api/pick":
                return self._send({"path": pick(data["kind"])})
            else:
                return self._send({"error": "Not found"}, 404)
            self._send({"ok": True})
        except (ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
            self._send({"error": str(exc)}, 400)


def serve(settings, port=0, browser=True):
    with ThreadingHTTPServer(("127.0.0.1", port), Handler) as server:
        server.session = Session(settings)
        url = f"http://127.0.0.1:{server.server_port}/"
        print(f"Open {url}\nKeep this window open. Press Ctrl+C here to quit.", flush=True)
        if browser:
            webbrowser.open(url)
        server.serve_forever()
