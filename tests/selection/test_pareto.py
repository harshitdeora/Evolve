import math
import unittest

from selection import Candidate, Objective, select


def candidate(name, latency=1, memory=1, correctness=None, quality=None):
    return Candidate(name, {'latency': latency, 'memory': memory},
                     {'tests': 'pass'} if correctness is None else correctness,
                     {'gate': 'pass'} if quality is None else quality)


def run(candidates, capacity=10, **overrides):
    options = dict(baseline='base', capacity=capacity,
                   objectives=[Objective('latency', 'min'), Objective('memory', 'min')],
                   correctness_required=['tests'], quality_required=['gate'])
    options.update(overrides)
    return select(candidates, **options)


class ParetoSelectionTests(unittest.TestCase):
    def test_fronts_and_dominated_baseline_retention(self):
        result = run([candidate('base', 9, 9), candidate('a', 1, 3),
                      candidate('b', 2, 2), candidate('c', 3, 3),
                      candidate('duplicate', 1, 3)], capacity=3)
        self.assertEqual(result.fronts, (('a', 'b', 'duplicate'), ('c',), ('base',)))
        self.assertEqual(result.selected, ('base', 'a', 'b'))
        self.assertTrue(result.baseline_eligible)

    def test_ineligible_fast_candidates_and_retained_invalid_baseline(self):
        candidates = [candidate('base', correctness={'tests': 'unknown'}),
                      candidate('fast', 0, 0, quality={'gate': 'fail'}),
                      candidate('ok', 10, 10)]
        result = run(candidates)
        self.assertEqual(result.selected, ('base', 'ok'))
        self.assertEqual(result.fronts, (('ok',),))
        self.assertFalse(result.baseline_eligible)
        self.assertEqual(result.rejected['base'], ('correctness:tests',))
        self.assertEqual(result.rejected['fast'], ('quality:gate',))

    def test_missing_unknown_inconclusive_and_invalid_measurements_fail_closed(self):
        bad = [candidate('missing', correctness={}),
               candidate('unknown', correctness={'tests': 'unknown'}),
               candidate('inconclusive', quality={'gate': 'inconclusive'}),
               candidate('nan', latency=math.nan), candidate('inf', latency=math.inf),
               candidate('bool', latency=True), candidate('text', latency='1'),
               Candidate('no_measurement', {}, {'tests': 'pass'}, {'gate': 'pass'})]
        result = run([candidate('base'), *bad])
        self.assertEqual(result.selected, ('base',))
        self.assertEqual(set(result.rejected), {c.identifier for c in bad})

    def test_diversity_and_determinism(self):
        candidates = [candidate('base', 20, 20), candidate('a', 0, 10),
                      candidate('b', 3, 7), candidate('c', 5, 5),
                      candidate('d', 10, 0)]
        result = run(candidates, capacity=3)
        self.assertEqual(result.selected, ('base', 'a', 'd'))
        self.assertEqual(result, run(list(reversed(candidates)), capacity=3))

    def test_maximize_and_multiple_requirements(self):
        result = run([candidate('base', 2, 1),
                      Candidate('a', {'latency': 1, 'memory': 2},
                                {'tests': 'pass', 'differential': 'pass'},
                                {'gate': 'pass'}),
                      candidate('b', 0, 3)],
                     objectives=[Objective('latency', 'min'), Objective('memory', 'max')],
                     correctness_required=['tests', 'differential'])
        self.assertEqual(result.selected, ('base', 'a'))
        self.assertEqual(result.fronts, (('a',),))
        self.assertEqual(result.rejected['b'], ('correctness:differential',))
        self.assertFalse(result.baseline_eligible)

    def test_configuration_validation(self):
        cases = [dict(capacity=0), dict(capacity=True), dict(correctness_required=[]),
                 dict(quality_required=[]), dict(correctness_required=['tests', 'tests']),
                 dict(objectives=[]), dict(objectives=[Objective('x', 'other')]),
                 dict(objectives=[Objective('x', 'min'), Objective('x', 'max')]),
                 dict(baseline='missing')]
        for options in cases:
            with self.subTest(options=options), self.assertRaises(ValueError):
                run([candidate('base')], **options)
        with self.assertRaises(ValueError):
            run([candidate('base'), candidate('base')])

    def test_capacity_one_and_extreme_finite_values(self):
        candidates = [candidate('base', 0, 0), candidate('a', -1e308, 1e308),
                      candidate('b', 1e308, -1e308), candidate('c', 1, -1)]
        self.assertEqual(run(candidates, capacity=1).selected, ('base',))
        self.assertEqual(run(candidates, capacity=3).selected, ('base', 'a', 'b'))


if __name__ == '__main__':
    unittest.main()
