import difflib
import hashlib
import math
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from database.store import Store
from engine import Observation
from mutations.strategies import Candidate
from pipeline.batch_benchmark import run_batch_benchmark
from sandbox import DockerRunner
from validation import ReferenceCase

SOURCE = 'def f(x):\n    return x + (10 + 20)\n'


def proposals(source, **kwargs):
    texts = [source.replace('10', '11'), source.replace('20', '21')]
    return [Candidate(text, 'fixture', ''.join(difflib.unified_diff(
        source.splitlines(keepends=True), text.splitlines(keepends=True),
        fromfile='original', tofile='candidate')),
        hashlib.sha256(text.encode()).hexdigest()) for text in texts[:kwargs['max_candidates']]]


class BatchBenchmarkTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / 'store.db'
        self.store = Store(self.path)
        self.runner = DockerRunner('python@sha256:' + 'a' * 64, 'f')
        self.generator = patch('pipeline.experiment.generate_candidates', side_effect=proposals)
        self.generator.start()

    def tearDown(self):
        self.generator.stop()
        self.store.close()
        self.tmp.cleanup()

    def invoke(self, **kwargs):
        return run_batch_benchmark(self.store, 'run', 'repo', 'commit', {'a.py': SOURCE},
                                   [ReferenceCase('one', 2, 32, 'independent')], self.runner,
                                   [2], warmups=0, samples=5, **kwargs)

    def test_skips_rejected_and_replays_matching_benchmark(self):
        observations = [[Observation(32, 0)], [Observation(33, 0)],
                        [Observation(32, 0)], [Observation(32, 0)]]
        with patch.object(self.runner, 'run', side_effect=observations):
            with patch.object(DockerRunner, 'run', return_value=[Observation(32, 0)]) as bench:
                result = self.invoke()
        self.assertEqual(bench.call_count, 10)
        self.assertEqual(len(result['measurements']), 1)
        self.assertEqual(result['skipped'][0]['status'], 'candidate_mismatch')
        self.assertFalse(result['trusted'] or result['verified'] or result['eligible'])
        self.store.close()
        self.store = Store(self.path)
        with patch.object(DockerRunner, 'run', side_effect=AssertionError('unexpected execution')):
            self.assertEqual(self.invoke(), result)
            with self.assertRaises(ValueError):
                self.invoke(max_relative_mad=0.2)

    def test_interruption_reuses_completed_measurement_and_checks_provenance(self):
        with patch.object(self.runner, 'run', return_value=[Observation(32, 0)]):
            with patch.object(DockerRunner, 'run', side_effect=(
                    [[Observation(32, 0)]] * 10 + [RuntimeError('interrupted')])) as run:
                with self.assertRaisesRegex(RuntimeError, 'reconcile before retry'):
                    self.invoke()
                self.assertEqual(run.call_count, 11)
        self.store.close()
        self.store = Store(self.path)
        with patch.object(DockerRunner, 'run', return_value=[Observation(32, 0)]) as run:
            result = self.invoke()
            self.assertEqual(run.call_count, 10)
            self.assertEqual(len(result['measurements']), 2)
            candidate = result['measurements'][0]['candidate_id']
            self.store.connection.execute('UPDATE variants SET patch=? WHERE id=?', ('changed', candidate))
            self.store.connection.commit()
            with self.assertRaises(ValueError):
                self.invoke()
            self.assertEqual(run.call_count, 10)

    def test_both_rejection_types_are_skipped(self):
        observations = [[Observation(32, 0)], [Observation(33, 0)],
                        [Observation(31, 0)], [Observation(32, 0)]]
        with patch.object(self.runner, 'run', side_effect=observations), \
                patch('pipeline.experiment.run_comparison') as compare:
            result = self.invoke()
        self.assertEqual([r['status'] for r in result['skipped']],
                         ['candidate_mismatch', 'baseline_mismatch'])
        self.assertEqual(result['measurements'], [])
        compare.assert_not_called()

    def test_inconsistent_batch_result_fails_closed(self):
        from pipeline.experiment import run_batch
        with patch.object(self.runner, 'run', return_value=[Observation(32, 0)]):
            batch = run_batch(self.store, 'run', 'repo', 'commit', {'a.py': SOURCE},
                              [ReferenceCase('one', 2, 32, 'independent')], self.runner)
        batch['results'][0]['status'] = 'candidate_mismatch'
        with patch('pipeline.batch_benchmark.run_batch', return_value=batch), \
                patch('pipeline.experiment.run_comparison') as compare:
            with self.assertRaisesRegex(ValueError, 'conflicts with sampled evidence'):
                self.invoke()
            compare.assert_not_called()

    def test_empty_batch_and_invalid_configuration(self):
        with patch('pipeline.experiment.generate_candidates', return_value=[]), \
                patch.object(DockerRunner, 'run') as run:
            result = self.invoke()
            self.assertEqual(result['measurements'], [])
            self.assertEqual(result['skipped'], [])
            self.assertFalse(result['sampled'])
            run.assert_not_called()
            with self.assertRaises(ValueError):
                self.invoke(max_relative_mad=float('nan'))


@unittest.skipUnless(os.environ.get('EVOLVE_RUN_BATCH_BENCHMARK_DOCKER') == '1'
                     and os.environ.get('EVOLVE_DOCKER_IMAGE'),
                     'requires explicit batch benchmark Docker opt-in and provisioned image')
class RealDockerBatchBenchmarkTests(unittest.TestCase):
    def test_generated_candidate_sampled_measured_and_replayed(self):
        # Fixed, trusted fixture: the generator can simplify 0 + 2. Expected
        # values are calculated independently, not from either executed variant.
        source = 'def f(x):\n    return x + (0 + 2)\n'
        cases = [ReferenceCase('zero', 0, 2, 'hand-calculated'),
                 ReferenceCase('positive', 3, 5, 'hand-calculated')]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'store.db'
            runner = DockerRunner(os.environ['EVOLVE_DOCKER_IMAGE'], 'f', 30,
                                  docker_host=os.environ.get('EVOLVE_DOCKER_HOST'))
            store = Store(path)
            try:
                def invoke():
                    return run_batch_benchmark(
                        store, 'docker-batch', 'fixture', 'fixed', {'example.py': source},
                        cases, runner, [0, 3], max_candidates=1, warmups=0, samples=5)

                result = invoke()  # Real Docker executions; no generator or runner mocks.
                batch = store.stage_result('docker-batch', 'pipeline.batch.complete')
                self.assertEqual(len(batch['prepared']['candidates']), 1)
                candidate = batch['prepared']['candidates'][0]
                self.assertNotEqual(candidate['source'], source)
                self.assertEqual(len(batch['results']), 1)
                sampled = batch['results'][0]
                self.assertEqual(sampled['candidate_id'], candidate['id'])
                self.assertEqual(sampled['status'], 'sampled_match')
                for side in ('baseline', 'candidate'):
                    self.assertEqual(sampled[side], {'total': 2, 'matched': 2, 'mismatched_ids': []})
                self.assertTrue(result['sampled'])
                self.assertEqual(result['skipped'], [])
                self.assertEqual(len(result['measurements']), 1)
                measured = result['measurements'][0]
                self.assertEqual(measured['candidate_id'], candidate['id'])
                for outcome in (result, batch, sampled, measured):
                    for label in ('trusted', 'verified', 'eligible'):
                        self.assertIs(outcome[label], False)
                for side in ('baseline', 'candidate'):
                    record = measured['measurement'][side]
                    self.assertEqual(record['unit'], 'seconds')
                    self.assertIn('parent monotonic clock', record['provenance'])
                    self.assertEqual(len(record['warmups']), 0)
                    self.assertEqual(len(record['samples']), 5)
                    self.assertTrue(all(math.isfinite(value) and value > 0
                                        for value in record['samples']))
                self.assertIn('comparison', measured['measurement'])

                store.close()
                store = Store(path)
                # A completed retry must use durable checkpoints, not Docker.
                with patch.object(DockerRunner, 'run', side_effect=AssertionError('unexpected execution')):
                    self.assertEqual(invoke(), result)
            finally:
                store.close()


if __name__ == '__main__':
    unittest.main()
