import unittest

from triage_copilot.quota import RateBudget


class Clock:
    now = 0.0

    def __call__(self):
        return self.now


class QuotaTests(unittest.TestCase):
    def test_rpm_across_three_windows(self):
        clock = Clock()
        quota = RateBudget(2, clock=clock)
        for second in (0, 60, 120):
            clock.now = second
            self.assertTrue(quota.can_spend())
            quota.record(2)
            quota.record(3)
            self.assertFalse(quota.can_spend())
            self.assertEqual(quota.seconds_until_available(), 60)
            self.assertEqual(quota.requests_in_window, 2)

    def test_tpm_prunes(self):
        clock = Clock()
        quota = RateBudget(10, tpm=10, clock=clock)
        quota.record(9)
        self.assertFalse(quota.can_spend(2))
        self.assertEqual(quota.tokens_in_window, 9)
        clock.now = 61
        self.assertTrue(quota.can_spend(10))
        self.assertEqual(quota.tokens_in_window, 0)

    def test_zero_rpm(self):
        with self.assertRaises(ValueError):
            RateBudget(0)
