import difflib
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from database.store import Store
from engine import Observation
from mutations.strategies import Candidate
import pipeline
from sandbox import DockerRunner
from validation import ReferenceCase


SOURCE = 'def f(x):\n    return x + (10 + 20)\n'


def proposals(source, **kwargs):
    texts = [source.replace('10', '11'), source.replace('20', '21')]
    return [Candidate(text, 'fixture', ''.join(difflib.unified_diff(
        source.splitlines(keepends=True), text.splitlines(keepends=True),
        fromfile='original', tofile='candidate')),
        hashlib.sha256(text.encode()).hexdigest())
        for text in texts[:kwargs['max_candidates']]]


class BatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / 'store.db'
        self.store = Store(self.db)
        self.runner = DockerRunner('python@sha256:' + 'a' * 64, 'f')
        self.cases = [ReferenceCase('one', 2, 32, 'independent')]
        self.generator = patch('pipeline.experiment.generate_candidates', side_effect=proposals)
        self.generator.start()

    def tearDown(self):
        self.generator.stop()
        self.store.close()
        self.tmp.cleanup()

    def batch(self, sources=None, cases=None, runner=None, **kwargs):
        return pipeline.run_batch(self.store, 'run', 'repo', 'commit',
                                  {'a.py': SOURCE} if sources is None else sources,
                                  self.cases if cases is None else cases,
                                  self.runner if runner is None else runner, **kwargs)

    def restart(self):
        self.store.close()
        self.store = Store(self.db)

    def test_bounded_order_and_completed_retry(self):
        with patch.object(self.runner, 'run', return_value=[Observation(32, 0)]) as run:
            result = self.batch(max_candidates=1)
        self.assertEqual(run.call_count, 2)
        self.assertEqual(len(result['prepared']['candidates']), 1)
        self.assertEqual(len(result['results']), 1)
        self.assertEqual(result['results'][0]['candidate_id'], result['prepared']['candidates'][0]['id'])
        self.assertEqual(result['results'][0]['status'], 'sampled_match')
        self.assertTrue(result['sampled'])
        self.assertFalse(result['trusted'] or result['verified'] or result['eligible'])
        self.restart()
        with patch.object(self.runner, 'run', side_effect=AssertionError('unexpected execution')):
            self.assertEqual(self.batch(max_candidates=1), result)

    def test_mismatches_are_reported_without_stopping_later_candidates(self):
        observations = [[Observation(32, 0)], [Observation(33, 0)],
                        [Observation(31, 0)], [Observation(32, 0)]]
        with patch.object(self.runner, 'run', side_effect=observations) as run:
            result = self.batch()
        self.assertEqual(run.call_count, 4)
        self.assertEqual([r['status'] for r in result['results']],
                         ['candidate_mismatch', 'baseline_mismatch'])
        for item in result['results']:
            self.assertFalse(item['trusted'] or item['verified'] or item['eligible'])

    def test_interruption_reuses_completed_candidate_and_pins_inputs(self):
        with patch.object(self.runner, 'run', side_effect=[
                [Observation(32, 0)], [Observation(32, 0)], RuntimeError('secret')]) as run:
            with self.assertRaisesRegex(RuntimeError, '^sample execution failed; reconcile before retry$'):
                self.batch()
        self.assertEqual(run.call_count, 3)
        self.restart()
        with patch.object(self.runner, 'run') as run:
            with self.assertRaises(ValueError):
                self.batch(cases=[ReferenceCase('one', 2, 33, 'independent')])
            run.assert_not_called()
        with patch.object(self.runner, 'run', return_value=[Observation(32, 0)]) as run:
            result = self.batch()
        self.assertEqual(run.call_count, 2)
        self.assertEqual([r['candidate_id'] for r in result['results']],
                         [c['id'] for c in result['prepared']['candidates']])
        self.restart()
        with patch.object(self.runner, 'run', side_effect=AssertionError('unexpected execution')):
            self.assertEqual(self.batch(), result)

    def test_conflicting_inputs_fail_before_sampling(self):
        with patch.object(self.runner, 'run', return_value=[Observation(32, 0)]):
            self.batch()
        with patch.object(self.runner, 'run') as run:
            for kwargs in ({'sources': {'a.py': SOURCE + '\n'}},
                           {'max_candidates': 1},
                           {'cases': [ReferenceCase('one', 2, 33, 'independent')]},
                           {'runner': DockerRunner('python@sha256:' + 'b' * 64, 'f')}):
                with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                    self.batch(**kwargs)
            run.assert_not_called()

    def test_executable_is_pinned_even_with_no_candidates(self):
        executable = str(Path(self.tmp.name) / 'docker')
        Path(executable).touch()
        self.runner.docker_executable = executable
        with patch('pipeline.experiment.generate_candidates', return_value=[]):
            result = self.batch()
            config = self.store.stage_result('run', 'pipeline.batch.input')
            self.assertEqual(config['runner']['docker_executable'], executable)
            self.assertEqual(self.batch(), result)
            self.runner.docker_executable = None
            with self.assertRaises(ValueError):
                self.batch()

    def test_source_and_candidate_limits(self):
        for sources in ({}, {'a.py': SOURCE, 'b.py': SOURCE}):
            with self.subTest(sources=sources), self.assertRaises(ValueError):
                self.batch(sources=sources)
        for limit in (0, -1, 21, True, 1.5, '1', None):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                self.batch(max_candidates=limit)

    def test_no_candidates_is_valid(self):
        with patch('pipeline.experiment.generate_candidates', return_value=[]), \
                patch.object(self.runner, 'run') as run:
            result = self.batch()
        self.assertEqual(result['prepared']['candidates'], [])
        self.assertEqual(result['results'], [])
        self.assertFalse(result['sampled'])
        run.assert_not_called()


if __name__ == '__main__':
    unittest.main()
