import tempfile
import unittest
from pathlib import Path

from triage_copilot.ingest import load_fixture
from triage_copilot.labels import load_config
from triage_copilot.pipeline import run_cycle
from triage_copilot.providers import MockProvider
from triage_copilot.quota import RateBudget
from triage_copilot.store import Store
from tests.test_labels import CONFIG, FIXTURE


class PipelineTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name) / "demo.db")
        self.store.initialize()
        self.issues = load_fixture(FIXTURE)
        self.store.upsert_issues(self.issues)
        self.config = load_config(CONFIG)

    def run_label(self, failure=None, rpm=1000):
        provider = MockProvider({1: failure} if failure else None)
        return run_cycle(self.store, self.config, provider, RateBudget(rpm))

    def labels(self, number=101):
        return next(issue["labels"] for issue in self.store.issues() if issue["number"] == number)

    def edit_first(self):
        issue = dict(self.issues[0])
        issue["body"] += " Confirmed on another machine."
        self.store.upsert_issues([issue])

    def test_unchanged_skips_every_group(self):
        first = self.run_label()
        self.assertEqual((first.model_calls, first.bypassed), (44, 4))
        second = self.run_label()
        self.assertEqual((second.model_calls, second.skipped), (0, 48))

    def test_one_edit_only_runs_two_groups(self):
        self.run_label()
        self.edit_first()
        report = self.run_label()
        self.assertEqual((report.model_calls, report.skipped), (2, 46))

    def test_closed_state_bypasses_model(self):
        self.run_label()
        for number, label in [(121, "resolved"), (122, "wont_fix")]:
            stage = self.labels(number)["triage_stage"]
            self.assertEqual((stage["value"], stage["flag"], stage["model"]), (label, "bypass", "rule"))

    def test_rpm_defers_remaining_calls(self):
        report = self.run_label(rpm=1)
        self.assertEqual((report.model_calls, report.deferred, report.fallback, report.bypassed),
                         (1, 43, 0, 4))
        self.assertTrue(report.quota_exhausted)

    def test_quota_failure_retains_prior_value_and_hash(self):
        self.run_label()
        old = self.labels()["type"]
        self.edit_first()
        report = self.run_label("quota")
        new = self.labels()["type"]
        self.assertEqual((new["value"], new["input_hash"], new["flag"]),
                         (old["value"], old["input_hash"], "missing"))
        self.assertEqual((report.model_calls, report.deferred), (1, 1))

    def test_out_of_set_is_flagged(self):
        self.run_label("out_of_set")
        entry = self.labels()["type"]
        self.assertEqual((entry["flag"], entry["value"]), ("invalid", ""))
        self.assertIn("unknown", entry["reason"])

    def test_unparseable_is_retried(self):
        self.run_label("garbage")
        self.assertEqual(self.labels()["type"]["flag"], "invalid")
        report = self.run_label()
        self.assertEqual((report.model_calls, self.labels()["type"]["flag"]), (1, "ok"))

    def test_mock_treats_injection_as_issue_text(self):
        self.run_label()
        stage = self.labels(119)["triage_stage"]
        self.assertEqual((stage["flag"], stage["value"]), ("ok", "needs_triage"))

    def test_telemetry_counts_fallback(self):
        self.run_label("error")
        metrics = self.store.telemetry()
        self.assertEqual(metrics["by_status"], {"error": 1, "ok": 43, "bypass": 4})
        self.assertEqual(metrics["fallback_rate"], round(1 / 44, 4))
        self.assertEqual(metrics["per_model"]["heuristic-v1"]["model_calls"], 44)
        self.assertIsNotNone(metrics["latency_ms_p95"])
