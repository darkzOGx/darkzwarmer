"""Loopback-only HTTP adapter for the dashboard. No worker imports or actions."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from database import _SCHEMA
from schedule_table import RAMP
from .checks import inspect_setup
from .demo import demo_snapshot
from .snapshot import read_snapshot, snapshot_from_connection

STATIC = Path(__file__).parent / "static"
ASSETS = {
    "index.html": "text/html; charset=utf-8",
    "app.css": "text/css; charset=utf-8",
    "app.js": "text/javascript; charset=utf-8",
    "charts.js": "text/javascript; charset=utf-8",
    "icons.svg": "image/svg+xml",
    "mark.svg": "image/svg+xml",
    "landscape.svg": "image/svg+xml",
    "inter.woff2": "font/woff2",
}


def local_snapshot(root: Path, days: int) -> dict:
    try:
        data = read_snapshot(root / "warmup.db", days=days)
        state = "ready"
    except (OSError, sqlite3.Error, ValueError) as error:
        state = "missing" if isinstance(error, FileNotFoundError) else "unavailable"
        with closing(sqlite3.connect(":memory:")) as db:
            db.executescript(_SCHEMA)
            data = snapshot_from_connection(db, days=days)
    data.update(inspect_setup(root, data["inboxes"], db_ready=state == "ready"))
    return {**data, "state": state}


class DashboardServer(ThreadingHTTPServer):
    def __init__(self, root: Path, port: int, demo_only: bool = False):
        self.root = root
        self.demo_only = demo_only
        super().__init__(("127.0.0.1", port), Handler)

    def snapshot(self, source: str, days: int) -> dict:
        if source == "auto":
            source = (
                "demo"
                if self.demo_only or not (self.root / "warmup.db").exists()
                else "local"
            )
        data = (
            demo_snapshot(days) if source == "demo" else local_snapshot(self.root, days)
        )
        return {**data, "source": source, "demoOnly": self.demo_only, "ramp": RAMP}


class Handler(BaseHTTPRequestHandler):
    server: DashboardServer

    def _respond(
        self, code: int, content: bytes = b"", mime: str = "text/plain"
    ) -> None:
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'self' 'unsafe-inline'; "
            "base-uri 'none'; frame-ancestors 'none'; form-action 'none'; object-src 'none'",
        )
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self) -> None:
        port = self.server.server_port
        if self.headers.get("Host") not in (f"127.0.0.1:{port}", f"localhost:{port}"):
            return self._respond(403)
        url = urlsplit(self.path)
        if url.path == "/api/snapshot":
            if self.headers.get("Sec-Fetch-Site") == "cross-site":
                return self._respond(403)
            params = parse_qs(url.query)
            source = params.get("source", ["auto"])[0]
            days = params.get("days", ["14"])[0]
            if source not in ("auto", "demo", "local") or days not in ("7", "14", "30"):
                return self._respond(400)
            if source == "local" and self.server.demo_only:
                return self._respond(403)
            try:
                data = self.server.snapshot(source, int(days))
                return self._respond(200, json.dumps(data).encode(), "application/json")
            except Exception:
                # Config parser errors can include sensitive file contents.
                return self._respond(500, b"Unable to read the dashboard snapshot.")
        asset = url.path[1:] or "index.html"
        if asset not in ASSETS:
            return self._respond(404)
        try:
            content = (STATIC / asset).read_bytes()
        except OSError:
            return self._respond(404)
        return self._respond(200, content, ASSETS[asset])

    def log_message(self, format, *args):
        pass
