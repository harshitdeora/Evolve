import difflib
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from database.store import Store
from mutations.strategies import Candidate
import pipeline
from verification import equivalence


BASELINE = 'def f(x):\n    return x + 0\n'
CANDIDATE = 'def f(x):\n    return x\n'


class PipelineVerificationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / 'store.db'
        self.store = Store(self.db)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def prepare(self, baseline=BASELINE, candidate=CANDIDATE, run='run'):
        diff = ''.join(difflib.unified_diff(
            baseline.splitlines(keepends=True), candidate.splitlines(keepends=True),
            fromfile='original', tofile='candidate'))
        proposal = Candidate(candidate, 'fixture', diff,
                             hashlib.sha256(candidate.encode()).hexdigest())
        with patch('pipeline.experiment.generate_candidates', return_value=[proposal]):
            prepared = pipeline.prepare(self.store, run, 'repo', 'commit', {'a.py': baseline})
        return prepared['candidates'][0]['id']

    def verify(self, candidate, bounds=None, *, run='run', function='f', timeout=1000):
        return pipeline.verify_expression(self.store, run, candidate, function,
                                          {'x': (-3, 3)} if bounds is None else bounds,
                                          timeout_ms=timeout)

    def test_unavailable_is_checkpointed_and_replayed_after_restart(self):
        candidate = self.prepare()
        with patch.object(equivalence, 'z3', None):
            result = self.verify(candidate)
        self.assertEqual(result['status'], 'unavailable')
        self.assertFalse(result['verified'] or result['eligible'])
        self.assertIn('assumptions', result)
        self.store.close()
        self.store = Store(self.db)
        # A completed checkpoint must not turn a previously unavailable result into a proof.
        with patch('pipeline.experiment.check_equivalence', side_effect=AssertionError('recomputed')):
            self.assertEqual(self.verify(candidate), result)
        with self.assertRaises(ValueError):
            self.verify(candidate, {'x': (-4, 3)})
        with self.assertRaises(ValueError):
            self.verify(candidate, timeout=2000)

    def test_provenance_is_rechecked_even_after_completion(self):
        candidate = self.prepare()
        with patch.object(equivalence, 'z3', None):
            self.verify(candidate)
        self.store.connection.execute('UPDATE variants SET patch=? WHERE id=?', ('corrupt', candidate))
        self.store.connection.commit()
        with self.assertRaises(ValueError):
            self.verify(candidate)

    def test_baseline_provenance_and_unknown_candidate_fail_closed(self):
        candidate = self.prepare()
        baseline = self.store.stage_result('run', 'pipeline.prepare.complete')['baselines'][0]['id']
        with self.assertRaises(ValueError):
            self.verify('missing')
        with self.assertRaises(ValueError):
            self.verify(baseline)
        self.store.connection.execute('UPDATE variants SET source_hash=? WHERE id=?', ('bad', baseline))
        self.store.connection.commit()
        with self.assertRaises(ValueError):
            self.verify(candidate)

    def test_extraction_rejects_non_unique_or_non_simple_functions(self):
        sources = [
            'async def f(x):\n    return x\n',
            'def outer():\n    def f(x):\n        return x\n    return f\n',
            'def f(x):\n    return x\ndef f(x):\n    return x + 1\n',
            'def f(x):\n    """doc"""\n    return x\n',
            'def f(x):\n    x = x + 1\n    return x\n',
            'def f(x):\n    return\n',
        ]
        for i, source in enumerate(sources):
            with self.subTest(source=source):
                run = 'bad-' + str(i)
                candidate = self.prepare(BASELINE, source, run)
                result = self.verify(candidate, run=run)
                self.assertEqual(result['status'], 'unsupported')
                self.assertFalse(result['verified'] or result['eligible'])

    def test_extraction_rejects_non_simple_baseline(self):
        baseline = 'def f(x):\n    """doc"""\n    return x\n'
        candidate = self.prepare(baseline, CANDIDATE)
        with patch('pipeline.experiment.check_equivalence') as check:
            result = self.verify(candidate)
        check.assert_not_called()
        self.assertEqual(result['status'], 'unsupported')
        self.assertFalse(result['verified'] or result['eligible'])

    def test_mocked_solver_outcomes_and_expression_arguments(self):
        for status in ('equivalent', 'counterexample', 'unsupported', 'timeout', 'unknown', 'unavailable'):
            with self.subTest(status=status):
                run = 'status-' + status
                candidate = self.prepare(run=run)
                witness = {'x': 1} if status == 'counterexample' else None
                outcome = equivalence.EquivalenceResult(status, 'fixture', witness)
                with patch('pipeline.experiment.check_equivalence', return_value=outcome) as check:
                    result = self.verify(candidate, run=run)
                check.assert_called_once_with('x + 0', 'x', {'x': [-3, 3]}, timeout_ms=1000)
                self.assertEqual(result['status'], status)
                self.assertEqual(result['reason'], 'fixture')
                self.assertEqual(result['counterexample'], witness)
                self.assertFalse(result['verified'] or result['eligible'])

    def test_conflicting_completed_checkpoint_is_rejected(self):
        candidate = self.prepare()
        with patch.object(equivalence, 'z3', None):
            self.verify(candidate)
        key = 'pipeline.verification.' + pipeline.experiment._id(candidate, 'f') + '.complete'
        result = self.store.stage_result('run', key)
        result['eligible'] = True
        import json
        self.store.connection.execute('UPDATE stages SET result_json=? WHERE run_id=? AND stage_key=?',
                                      (json.dumps(result), 'run', key))
        self.store.connection.commit()
        with self.assertRaises(ValueError):
            self.verify(candidate)

    def test_interruption_retries_and_conflicting_assumptions_fail(self):
        candidate = self.prepare()
        with patch('pipeline.experiment.check_equivalence', side_effect=RuntimeError('interrupted')):
            with self.assertRaisesRegex(RuntimeError, 'interrupted'):
                self.verify(candidate)
        with self.assertRaises(ValueError):
            self.verify(candidate, {'x': (0, 1)})
        with patch.object(equivalence, 'z3', None):
            result = self.verify(candidate)
        self.assertEqual(result['status'], 'unavailable')

    def test_invalid_configuration_fails_closed(self):
        candidate = self.prepare()
        for bounds in ({'x': (2, 1)}, {'x': (True, 2)}, {'x': (0,)}, {1: (0, 1)}):
            with self.subTest(bounds=bounds), self.assertRaises(ValueError):
                self.verify(candidate, bounds)
        for timeout in (0, -1, True, 1.5):
            with self.subTest(timeout=timeout), self.assertRaises(ValueError):
                self.verify(candidate, timeout=timeout)

    def test_neither_source_is_executed(self):
        baseline = 'raise RuntimeError("executed")\n' + BASELINE
        candidate_source = 'raise RuntimeError("executed")\n' + CANDIDATE
        candidate = self.prepare(baseline, candidate_source)
        with patch.object(equivalence, 'z3', None):
            result = self.verify(candidate)
        self.assertEqual(result['status'], 'unavailable')
        self.assertFalse(result['verified'] or result['eligible'])

    @unittest.skipIf(equivalence.z3 is None, 'z3-solver not installed')
    def test_real_solver_equivalence_counterexample_and_unsupported(self):
        equivalent = self.prepare()
        result = self.verify(equivalent)
        self.assertEqual(result['status'], 'equivalent')
        self.assertFalse(result['verified'] or result['eligible'])
        other = self.prepare(BASELINE, 'def f(x):\n    return x + 1\n', 'other')
        result = self.verify(other, run='other')
        self.assertEqual(result['status'], 'counterexample')
        self.assertTrue(-3 <= result['counterexample']['x'] <= 3)
        self.assertFalse(result['verified'] or result['eligible'])
        unsupported = self.prepare(BASELINE, 'def f(x):\n    return abs(x)\n', 'unsupported')
        result = self.verify(unsupported, run='unsupported')
        self.assertEqual(result['status'], 'unsupported')
        self.assertFalse(result['verified'] or result['eligible'])


if __name__ == '__main__':
    unittest.main()
