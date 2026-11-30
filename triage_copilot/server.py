"""Local GET-only API and dashboard."""

import json
import logging
import mimetypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

WEB_DIR = Path(__file__).with_name("web").resolve()
CSP = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; frame-ancestors 'none'"


def make_server(host, port, store, config):
    class Handler(BaseHTTPRequestHandler):
        def end_headers(self):
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", CSP)
            super().end_headers()

        def _send(self, status, content_type, body):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            if status == 405:
                self.send_header("Allow", "GET")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, status, payload):
            self._send(status, "application/json; charset=utf-8", json.dumps(payload).encode())

        def do_GET(self):
            try:
                path = unquote(urlsplit(self.path).path)
                if path == "/api/issues":
                    self._json(200, {"issues": store.issues()})
                elif path == "/api/telemetry":
                    self._json(200, store.telemetry())
                elif path == "/api/config":
                    self._json(200, {"version": config.version, "labels": [
                        {"name": label.name, "kind": label.kind, "values": [
                            card.value for card in label.cards]} for label in config.labels
                    ]})
                else:
                    target = (WEB_DIR / (path.lstrip("/") or "index.html")).resolve()
                    if (".." in path.split("/") or not target.is_relative_to(WEB_DIR)
                            or not target.is_file()):
                        self._json(404, {"error": "Not found"})
                        return
                    self._send(200, mimetypes.guess_type(target)[0] or "application/octet-stream",
                               target.read_bytes())
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception:
                logging.exception("Dashboard request failed")
                self._json(500, {"error": "Internal error"})

        def do_POST(self):
            self._json(405, {"error": "Method not allowed"})

        do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = do_POST

    return ThreadingHTTPServer((host, port), Handler)
