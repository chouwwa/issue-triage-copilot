import hashlib
import json
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

from triage_copilot.evals import run_eval, to_markdown
from triage_copilot.ingest import load_fixture
from triage_copilot.labels import load_config
from triage_copilot.providers import MockProvider
from triage_copilot.server import make_server
from triage_copilot.store import Store
from tests.test_labels import CONFIG, FIXTURE, GOLDEN


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.path = Path(tmp.name) / "demo.db"
        store = Store(cls.path)
        store.initialize()
        store.upsert_issues(load_fixture(FIXTURE))
        cls.config = load_config(CONFIG)
        server = make_server("127.0.0.1", 0, store, cls.config)
        cls.addClassCleanup(server.server_close)
        cls.base = f"http://127.0.0.1:{server.server_port}"
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        cls.addClassCleanup(thread.join)
        cls.addClassCleanup(server.shutdown)
        cls.http = build_opener(ProxyHandler({}))

    def test_issues_and_security_headers(self):
        with self.http.open(self.base + "/api/issues") as response:
            self.assertEqual(len(json.load(response)["issues"]), 24)
            self.assertIn("frame-ancestors 'none'", response.headers["Content-Security-Policy"])
            self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
            self.assertEqual(response.headers["Cache-Control"], "no-store")

    def test_read_paths_leave_database_unchanged(self):
        digest = lambda: hashlib.sha256(self.path.read_bytes()).hexdigest()
        before = digest()
        for path in ("/api/issues", "/api/config", "/api/telemetry", "/", "/app.js"):
            with self.http.open(self.base + path) as response:
                self.assertEqual(response.status, 200)
                response.read()
        self.assertEqual(digest(), before)

    def test_traversal_returns_404(self):
        for path in ("/../server.py", "/%2e%2e/server.py"):
            with self.assertRaises(HTTPError) as failure:
                self.http.open(self.base + path)
            with failure.exception as response:
                self.assertEqual(response.code, 404)

    def test_mutation_returns_405(self):
        with self.assertRaises(HTTPError) as failure:
            self.http.open(Request(self.base + "/api/issues", data=b"{}"))
        with failure.exception as response:
            self.assertEqual(response.code, 405)
            self.assertEqual(response.headers["Allow"], "GET")

    def test_eval_and_markdown(self):
        result = run_eval(self.config, MockProvider(), FIXTURE, GOLDEN)
        self.assertEqual(sum(score["total"] for score in result["scores"].values()), 72)
        self.assertEqual(result["telemetry"]["model_calls"], 44)
        self.assertEqual(result["mistakes"][0]["issue"], "acme/widgets#124")
        self.assertIn("| type | 23 | 24 | 0 | 95.8% |", to_markdown(result))
