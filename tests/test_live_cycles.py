import unittest

from scripts.live_cycles import MODEL, PacedBudget, markdown, run_live
from triage_copilot.providers import MockProvider
from triage_copilot.quota import RateBudget


class LiveCycleTests(unittest.TestCase):
    def test_paced_cycles_use_one_sliding_window_and_report_gold_scores(self):
        now = 0
        waits = []

        def wait(seconds):
            nonlocal now
            now += seconds
            waits.append(seconds)

        budget = PacedBudget(RateBudget(8, clock=lambda: now), wait=wait)
        result = run_live(MockProvider(), budget)
        self.assertTrue(result["complete"])
        self.assertEqual(result["requested_model"], MODEL)
        self.assertEqual([cycle["model_calls"] for cycle in result["cycles"]], [44, 0, 2])
        self.assertEqual([cycle["skipped"] for cycle in result["cycles"]], [0, 48, 46])
        self.assertEqual(len(waits), 5)
        self.assertTrue(all(seconds >= 60 for seconds in waits))
        self.assertEqual(sum(score["correct"] for score in result["scores"].values()), 71)
        self.assertIn("| affected_version | 24 | 24 | 0 |", markdown(result))

    def test_provider_quota_stops_experiment_with_partial_report(self):
        provider = MockProvider({3: "quota"})
        result = run_live(provider, RateBudget(100))
        self.assertFalse(result["complete"])
        self.assertEqual(len(result["cycles"]), 1)
        self.assertEqual(result["telemetry"]["by_status"]["quota"], 1)
        self.assertEqual(provider.calls, 3)
        self.assertIn("Run status: incomplete", markdown(result))
