import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from database.store import Store
from engine import Observation
from learning import ImmuneMemory
from sandbox import DockerRunner, SandboxError
from validation import ReferenceCase, execute
from validation.coordinator import MAX_SOURCE_BYTES


class CoordinatorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / 'memory.db')
        self.memory = ImmuneMemory(self.store, 'repo', 'fn', 'base')
        self.runner = DockerRunner('python@sha256:' + 'a' * 64, 'f')
        self.cases = [ReferenceCase('one', {'x': [1]}, 2, 'independent:1')]

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_both_runs_receive_only_inputs_and_record_candidate_mismatch(self):
        calls = []
        def run(source, inputs):
            calls.append((source, inputs.copy()))
            self.assertEqual(inputs, [{'x': [1]}])
            inputs[0]['x'].append(9)
            return [Observation(2 if source == 'baseline' else 3, 999)]
        with patch.object(self.runner, 'run', side_effect=run):
            result = execute(self.runner, 'baseline', 'candidate', self.cases, self.memory)
        self.assertEqual([c[0] for c in calls], ['baseline', 'candidate'])
        self.assertFalse(result.matches_reference)
        self.assertTrue(result.sampled)
        self.assertFalse(result.trusted)
        self.assertEqual(result.candidate.matched, 0)
        record = self.memory.recall()[0]
        self.assertEqual((record['input'], record['expected'], record['observed']), ({'x': [1]}, 2, 3))
        self.assertFalse(hasattr(result, 'fitness'))
        self.assertFalse(hasattr(result, 'verified'))

    def test_baseline_and_candidate_mismatch_and_retry(self):
        with patch.object(self.runner, 'run', side_effect=lambda s, i: [Observation(1, 0)]):
            first = execute(self.runner, 'baseline', 'candidate', self.cases, self.memory)
            second = execute(self.runner, 'baseline', 'candidate', self.cases, self.memory)
        self.assertFalse(first.matches_reference)
        self.assertEqual(len(self.memory.recall()), 2)
        self.assertEqual(second.baseline.newly_recorded + second.candidate.newly_recorded, 0)

    def test_matching_is_only_sampled(self):
        with patch.object(self.runner, 'run', return_value=[Observation(2, 0)]):
            result = execute(self.runner, 'baseline', 'candidate', self.cases, self.memory)
        self.assertTrue(result.matches_reference)
        self.assertFalse(result.trusted)
        self.assertEqual(self.memory.recall(), [])

    def test_failure_and_incomplete_outputs_never_record(self):
        for result in (SandboxError('failed'), [], [Observation(float('nan'), 0)], [object()]):
            with self.subTest(result=result):
                with patch.object(self.runner, 'run', side_effect=[[Observation(1, 0)], result]):
                    with self.assertRaises((SandboxError, ValueError)):
                        execute(self.runner, 'baseline', 'candidate', self.cases, self.memory)
                self.assertEqual(self.memory.recall(), [])

    def test_bad_inputs_fail_before_execution(self):
        bad = [[], self.cases * 101, self.cases * 2,
               [ReferenceCase('id', float('nan'), 1, 'ref')],
               [ReferenceCase('id', 1, 2, '')]]
        with patch.object(self.runner, 'run') as run:
            for cases in bad:
                with self.subTest(cases=cases), self.assertRaises(ValueError):
                    execute(self.runner, 'baseline', 'candidate', cases, self.memory)
            with self.assertRaises(ValueError):
                execute(self.runner, 'x' * (MAX_SOURCE_BYTES + 1), 'candidate', self.cases, self.memory)
            run.assert_not_called()


@unittest.skipUnless(os.environ.get('EVOLVE_DOCKER_IMAGE'), 'requires provisioned Docker image')
class DockerIntegrationTests(unittest.TestCase):
    def test_real_execution(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / 'memory.db')
            try:
                memory = ImmuneMemory(store, 'repo', 'f', 'baseline')
                runner = DockerRunner(os.environ['EVOLVE_DOCKER_IMAGE'], 'f', 30,
                                      docker_host=os.environ.get('EVOLVE_DOCKER_HOST'))
                result = execute(runner, 'def f(x): return x * 2', 'def f(x): return x * 3',
                                 [ReferenceCase('one', 2, 4, 'reference:4')], memory)
                self.assertEqual(result.baseline.matched, 1)
                self.assertEqual(result.candidate.matched, 0)
                self.assertEqual(memory.recall()[0]['observed'], 6)
                self.assertFalse(result.trusted)
            finally:
                store.close()


if __name__ == '__main__':
    unittest.main()
