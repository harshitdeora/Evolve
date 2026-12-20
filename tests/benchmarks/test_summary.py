import unittest

from benchmarks.summary import Measurements, compare, summarize


# Synthetic values are test fixtures only, not experimental results.
def record(samples, *, warmups=(), workload="work-v1", environment="env-v1",
           unit="ms", provenance="fixture"):
    return Measurements(workload, environment, unit, provenance, warmups, samples)


class SummaryTests(unittest.TestCase):
    def test_median_mad_and_warmup_exclusion(self):
        summary = summarize(record([9, 10, 10, 11, 20], warmups=[1000, 2000]))
        self.assertEqual((summary.count, summary.warmup_count), (5, 2))
        self.assertEqual((summary.median, summary.mad), (10, 1))
        self.assertAlmostEqual(summary.relative_mad, .1)
        self.assertAlmostEqual(summary.relative_range, 1.1)
        self.assertEqual((summary.minimum, summary.maximum), (9, 20))

    def test_invalid_samples_and_identity(self):
        for samples in ([], [1] * 4, [1, 1, 1, 1, 0], [1, 1, 1, 1, -1],
                        [1, 1, 1, 1, True], [1, 1, 1, 1, float('nan')],
                        [1, 1, 1, 1, float('inf')], [1, 1, 1, 1, '1'],
                        [1, 1, 1, 1, 10**1000]):
            with self.subTest(samples=str(samples)[:50]), self.assertRaises(ValueError):
                summarize(record(samples))
        for kwargs in ({"warmups": [0]}, {"warmups": None}, {"workload": " "},
                       {"environment": ""}, {"unit": ""}, {"provenance": ""}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                summarize(record([1] * 5, **kwargs))

    def test_decisions_and_noise(self):
        baseline = record([100] * 5)
        self.assertEqual(compare(baseline, record([90] * 5)).status, "improvement")
        self.assertAlmostEqual(compare(baseline, record([90] * 5)).median_change_fraction, -.1)
        self.assertEqual(compare(baseline, record([110] * 5)).status, "regression")
        self.assertEqual(compare(baseline, record([100] * 5)).status, "inconclusive")
        self.assertEqual(compare(baseline, record([90, 90, 90, 90, 100])).status, "inconclusive")
        self.assertEqual(compare(baseline, record([90, 90, 90, 90, 120])).status, "noisy")
        self.assertEqual(compare(baseline, record([80, 80, 90, 100, 100])).status, "noisy")
        self.assertEqual(compare(baseline, record([90, 90, 90, 90, 120]),
                                 max_relative_range=1).status, "inconclusive")

    def test_identity_and_threshold_validation(self):
        baseline = record([100] * 5)
        for field in ("workload", "environment", "unit"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                compare(baseline, record([90] * 5, **{field: "different"}))
        self.assertEqual(compare(baseline, record([90] * 5, provenance="other")).status,
                         "improvement")
        for value in (-1, True, float('nan'), float('inf'), '1', 10**1000):
            with self.subTest(value=value), self.assertRaises(ValueError):
                compare(baseline, baseline, max_relative_mad=value)
            with self.subTest(value=value), self.assertRaises(ValueError):
                compare(baseline, baseline, max_relative_range=value)


if __name__ == "__main__":
    unittest.main()
