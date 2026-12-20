import json
import unittest

from benchmarks.summary import Measurements
from workloads import Workload, compare_observations, generate
from workloads.definitions import DISTRIBUTIONS, MAX_SEED, MAX_SIZE, SIZES


def observations(definition, samples, **kwargs):
    return Measurements(kwargs.get("workload", definition.fingerprint),
                        kwargs.get("environment", "fixture-env"),
                        kwargs.get("unit", "ms"), kwargs.get("provenance", "synthetic fixture"),
                        kwargs.get("warmups", []), samples)


class WorkloadTests(unittest.TestCase):
    def test_fixed_vector_and_canonical_json(self):
        workload = generate(5, "uniform", 42)
        self.assertEqual(workload.values, (285, 723, 445, 227, 716))
        self.assertEqual(workload.fingerprint,
                         "sha256:f2280cbcba981a556629e48503557b473747628485730b02875198fc5a5b75a1")
        parsed = json.loads(workload.to_json())
        self.assertEqual(parsed["fingerprint"], workload.fingerprint)
        self.assertEqual(parsed["size"], 5)
        self.assertEqual(workload.to_json(), generate(5, "uniform", 42).to_json())

    def test_sizes_distributions_and_seeds(self):
        for label, size in SIZES.items():
            for distribution in DISTRIBUTIONS:
                with self.subTest(label=label, distribution=distribution):
                    workload = generate(label, distribution, MAX_SEED)
                    self.assertEqual(len(workload.values), size)
                    self.assertEqual(workload, generate(size, distribution, MAX_SEED))
                    self.assertTrue(all(0 <= v <= 999 for v in workload.values))
                    if distribution == "few_unique":
                        self.assertTrue(set(workload.values) <= {0, 1, 2, 3})
                    if distribution in ("sorted", "reverse"):
                        self.assertEqual(list(workload.values), sorted(workload.values,
                                         reverse=distribution == "reverse"))
        self.assertGreater(generate(512, "skewed", 1).values.count(0), 400)
        self.assertEqual(len(generate(MAX_SIZE, "uniform", 0).values), MAX_SIZE)
        self.assertNotEqual(generate(32, "uniform", 0).fingerprint,
                            generate(32, "uniform", 1).fingerprint)
        self.assertNotEqual(generate(32, "uniform", 0).fingerprint,
                            generate(32, "sorted", 0).fingerprint)

    def test_invalid_definitions(self):
        for size in (0, MAX_SIZE + 1, True, -1, 1.5, "huge", None):
            with self.subTest(size=size), self.assertRaises(ValueError):
                generate(size, "uniform", 0)
        for seed in (-1, MAX_SEED + 1, True, 1.0, None):
            with self.subTest(seed=seed), self.assertRaises(ValueError):
                generate(1, "uniform", seed)
        for distribution in (None, [], "other"):
            with self.subTest(distribution=distribution), self.assertRaises(ValueError):
                generate(1, distribution, 0)
        with self.assertRaises(ValueError):
            Workload(0, "uniform", (True,))

    def test_comparison_uses_supplied_observations(self):
        workload = generate("small", "uniform", 7)
        baseline = observations(workload, [100] * 5, warmups=[999])
        candidate = observations(workload, [90] * 5, provenance="other fixture")
        result = compare_observations(workload, baseline, candidate)
        self.assertEqual(result.status, "improvement")
        self.assertEqual(result.baseline.warmup_count, 1)
        self.assertEqual(compare_observations(workload, baseline,
                         observations(workload, [90, 90, 90, 90, 120])).status, "noisy")
        self.assertEqual(compare_observations(workload, baseline,
                         observations(workload, [100] * 5)).status, "inconclusive")
        with self.assertRaises(ValueError):
            compare_observations(workload, baseline, observations(workload, [90] * 5,
                                 workload=generate("small", "uniform", 8).fingerprint))
        with self.assertRaises(ValueError):
            compare_observations(workload, baseline, observations(workload, [90] * 5,
                                 environment="another environment"))
        with self.assertRaises(ValueError):
            compare_observations(workload, baseline, observations(workload, [90] * 4))
        with self.assertRaises(ValueError):
            compare_observations(workload, baseline, candidate, max_relative_mad=-1)


if __name__ == "__main__":
    unittest.main()
