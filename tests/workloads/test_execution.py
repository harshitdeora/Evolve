import contextlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from database.store import Store
from engine import Observation
from pipeline import prepare, sample
from sandbox import DockerRunner
from validation import ReferenceCase
from workloads import generate, measure_workload


SOURCE = 'def f(x):\n    return x + [0 + 2]\n'
IMAGE = 'python@sha256:' + 'a' * 64


class WorkloadExecutionTests(unittest.TestCase):
    def test_scenarios_use_real_pipeline_checkpoints(self):
        with tempfile.TemporaryDirectory() as directory, contextlib.ExitStack() as cleanup:
            store = Store(Path(directory) / 'state.db')
            cleanup.callback(store.close)
            candidate = prepare(store, 'run', 'repo', 'commit', {'a.py': SOURCE})['candidates'][0]
            runner = DockerRunner(IMAGE, 'f')
            with patch.object(DockerRunner, 'run', return_value=[Observation([2], 0)]) as run:
                sample(store, 'run', candidate['id'], SOURCE, candidate['source'],
                       [ReferenceCase('empty', [], [2], 'fixture')], runner)
                first = generate(5, 'uniform', 42)
                second = generate(5, 'few_unique', 42)
                def measure(work):
                    return measure_workload(store, 'run', candidate['id'], SOURCE,
                                            candidate['source'], work, runner, warmups=0, samples=5)
                outcome = measure(first)
                self.assertEqual(outcome['config']['inputs'], [list(first.values)])
                self.assertEqual(outcome['config']['scenario_id'], first.fingerprint)
                self.assertFalse(outcome['trusted'] or outcome['verified'] or outcome['eligible'])
                self.assertEqual(measure(first), outcome)
                measure(second)
                self.assertEqual(run.call_count, 22)
                with self.assertRaises(ValueError):
                    measure_workload(store, 'run', candidate['id'], SOURCE, candidate['source'],
                                     first, runner, scenario_id='forged')
                with self.assertRaises(ValueError):
                    measure('not a workload')


@unittest.skipUnless(os.environ.get('EVOLVE_DOCKER_IMAGE'), 'requires provisioned Docker image')
class DockerWorkloadExecutionTests(unittest.TestCase):
    def test_measures_real_container_scenario(self):
        with tempfile.TemporaryDirectory() as directory, contextlib.ExitStack() as cleanup:
            store = Store(Path(directory) / 'state.db')
            cleanup.callback(store.close)
            candidate = prepare(store, 'run', 'repo', 'commit', {'a.py': SOURCE})['candidates'][0]
            runner = DockerRunner(os.environ['EVOLVE_DOCKER_IMAGE'], 'f', 30,
                                  docker_host=os.environ.get('EVOLVE_DOCKER_HOST'))
            result = sample(store, 'run', candidate['id'], SOURCE, candidate['source'],
                            [ReferenceCase('empty', [], [2], 'fixture')], runner)
            self.assertEqual(result['status'], 'sampled_match')
            work = generate(5, 'uniform', 42)
            outcome = measure_workload(store, 'run', candidate['id'], SOURCE,
                                       candidate['source'], work, runner, warmups=0, samples=5)
            self.assertEqual(outcome['config']['scenario_id'], work.fingerprint)
            self.assertEqual(len(outcome['measurement']['baseline']['samples']), 5)
            self.assertFalse(outcome['trusted'] or outcome['verified'] or outcome['eligible'])
