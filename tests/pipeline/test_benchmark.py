import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from database.store import Store
from engine import Observation
from pipeline import benchmark, prepare, sample
from sandbox import DockerRunner
from validation import ReferenceCase

SOURCE = 'def f(x):\n    return x + (0 + 2)\n'
IMAGE = 'python@sha256:' + 'a' * 64


class BenchmarkTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / 'store.db'
        self.store = Store(self.path)
        self.candidate = prepare(self.store, 'run', 'repo', 'commit', {'a.py': SOURCE})['candidates'][0]
        self.runner = DockerRunner(IMAGE, 'f')

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def measure(self, **kwargs):
        return benchmark(self.store, 'run', self.candidate['id'], SOURCE,
                         self.candidate['source'], [2], self.runner, warmups=0, samples=5, **kwargs)

    def sampled(self, value=4):
        with patch.object(self.runner, 'run', return_value=[Observation(value, 0)]):
            return sample(self.store, 'run', self.candidate['id'], SOURCE, self.candidate['source'],
                          [ReferenceCase('case', 2, 4, 'reference')], self.runner)

    def test_executable_provenance_and_conflicts(self):
        # Simulate a configured runner while leaving validation to DockerRunner.
        executable = str(Path(self.tmp.name) / 'docker')
        Path(executable).touch()
        self.runner.docker_executable = executable
        self.sampled()
        sample_input = self.store.stage_result('run', 'pipeline.sample.' + self.candidate['id'] + '.input')
        self.assertEqual(sample_input['runner']['docker_executable'], executable)
        with patch.object(DockerRunner, 'run', return_value=[Observation(4, 0)]) as run:
            result = self.measure()
            self.assertEqual(result['config']['runner']['docker_executable'], executable)
            self.assertEqual(result['measurement']['docker_executable'], executable)
            self.assertEqual(self.measure(), result)
            self.assertEqual(run.call_count, 10)
            for changed in (None, str(Path(self.tmp.name) / 'other-docker')):
                self.runner.docker_executable = changed
                with self.assertRaises(ValueError):
                    self.measure()
                with self.assertRaises(ValueError):
                    self.sampled()
            self.assertEqual(run.call_count, 10)

    def test_gate_and_baseline_mismatch(self):
        with patch('pipeline.experiment.run_comparison') as run:
            with self.assertRaises(ValueError):
                self.measure()
            self.assertEqual(self.sampled(0)['status'], 'baseline_mismatch')
            with self.assertRaises(ValueError):
                self.measure()
            run.assert_not_called()

    def test_actual_parent_clock_samples_replay_and_conflicts(self):
        self.assertEqual(self.sampled()['status'], 'sampled_match')
        with patch.object(DockerRunner, 'run', return_value=[Observation(4, 0)]) as run:
            result = self.measure()
            self.assertEqual(run.call_count, 10)
        self.assertNotIn('docker_executable', result['config']['runner'])
        self.assertNotIn('docker_executable', result['measurement'])
        sample_input = self.store.stage_result('run', 'pipeline.sample.' + self.candidate['id'] + '.input')
        self.assertNotIn('docker_executable', sample_input['runner'])
        self.assertEqual(len(result['measurement']['baseline']['samples']), 5)
        self.assertEqual(len(result['measurement']['candidate']['samples']), 5)
        baseline = self.store.stage_result('run', 'pipeline.prepare.complete')['baselines'][0]
        self.assertEqual(result['measurement']['baseline_source_sha256'], baseline['source_hash'])
        self.assertFalse(result['trusted'] or result['verified'] or result['eligible'])
        self.store.close()
        self.store = Store(self.path)
        with patch('pipeline.experiment.run_comparison', side_effect=AssertionError('rerun')):
            self.assertEqual(self.measure(), result)
            with self.assertRaises(ValueError):
                self.measure(max_relative_mad=0.2)
            with self.assertRaises(ValueError):
                benchmark(self.store, 'run', self.candidate['id'], 'wrong', self.candidate['source'], [2], self.runner)

    def test_scenarios_have_separate_checkpoints_and_conflicts(self):
        self.sampled()
        with patch.object(DockerRunner, 'run', return_value=[Observation(4, 0)]) as run:
            first = self.measure(scenario_id='small')
            second = self.measure(scenario_id='large')
            self.assertEqual(run.call_count, 20)
            self.assertEqual(first['config']['scenario_id'], 'small')
            self.assertEqual(second['config']['scenario_id'], 'large')
            self.assertEqual(self.measure(scenario_id='small'), first)
            self.assertEqual(run.call_count, 20)
            with self.assertRaises(ValueError):
                self.measure(scenario_id='small', max_relative_mad=0.3)

    def test_error_sanitized_and_partial_retry(self):
        self.sampled()
        with patch('pipeline.experiment.run_comparison', side_effect=RuntimeError('secret')):
            with self.assertRaisesRegex(RuntimeError, '^benchmark execution failed; reconcile before retry$'):
                self.measure()
        self.assertIsNone(self.store.stage_result('run', 'pipeline.benchmark.' + self.candidate['id'] + '.complete'))
        with patch.object(DockerRunner, 'run', return_value=[Observation(4, 0)]):
            self.assertEqual(len(self.measure()['measurement']['baseline']['samples']), 5)

    def test_invalid_configuration_and_provenance(self):
        self.sampled()
        with patch('pipeline.experiment.run_comparison') as run:
            with self.assertRaises(ValueError):
                self.measure(max_relative_mad=float('nan'))
            self.store.connection.execute('UPDATE variants SET patch=? WHERE id=?', ('changed', self.candidate['id']))
            self.store.connection.commit()
            with self.assertRaises(ValueError):
                self.measure()
            run.assert_not_called()


@unittest.skipUnless(os.environ.get('EVOLVE_DOCKER_IMAGE'), 'requires provisioned Docker image')
class DockerBenchmarkTests(unittest.TestCase):
    def test_real_docker(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / 'store.db')
            try:
                candidate = prepare(store, 'run', 'repo', 'commit', {'a.py': SOURCE})['candidates'][0]
                runner = DockerRunner(os.environ['EVOLVE_DOCKER_IMAGE'], 'f', 30,
                                      docker_host=os.environ.get('EVOLVE_DOCKER_HOST'))
                outcome = sample(store, 'run', candidate['id'], SOURCE, candidate['source'],
                                 [ReferenceCase('one', 2, 4, 'fixture')], runner)
                self.assertEqual(outcome['status'], 'sampled_match')
                result = benchmark(store, 'run', candidate['id'], SOURCE, candidate['source'],
                                   [2], runner, warmups=0, samples=5)
                self.assertEqual(len(result['measurement']['baseline']['samples']), 5)
                self.assertFalse(result['verified'] or result['eligible'])
            finally:
                store.close()
