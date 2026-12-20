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


SOURCE = 'def f(x):\n    return x + (0 + 2)\n'


class SampleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / 'store.db')
        self.prepared = prepare(self.store, 'run', 'repo', 'commit', {'a.py': SOURCE})
        self.candidate = self.prepared['candidates'][0]
        self.runner = DockerRunner('python@sha256:' + 'a' * 64, 'f')
        self.cases = [ReferenceCase('case', 2, 2, 'independent')]

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def sample(self, cases=None, baseline=SOURCE, candidate=None):
        return sample(self.store, 'run', self.candidate['id'], baseline,
                      self.candidate['source'] if candidate is None else candidate,
                      self.cases if cases is None else cases, self.runner)

    def test_mismatch_persisted_and_restart_replays_without_execution(self):
        with patch.object(self.runner, 'run', side_effect=[[Observation(2, 1)], [Observation(3, 1)]]) as run:
            result = self.sample()
        self.assertEqual(run.call_count, 2)
        self.assertEqual(result['status'], 'candidate_mismatch')
        self.assertEqual(result['counterexamples'][0]['observed'], 3)
        self.assertFalse(result['verified'] or result['eligible'] or result['trusted'])
        self.store.close()
        self.store = Store(Path(self.tmp.name) / 'store.db')
        with patch.object(self.runner, 'run', side_effect=AssertionError('executed')):
            self.assertEqual(self.sample(), result)
        with self.assertRaises(ValueError):
            self.sample([ReferenceCase('case', 2, 3, 'independent')])

    def test_baseline_mismatch_and_match_are_untrusted(self):
        with patch.object(self.runner, 'run', side_effect=[[Observation(0, 0)], [Observation(2, 0)]]):
            result = self.sample()
        self.assertEqual(result['status'], 'baseline_mismatch')
        self.assertEqual(result['counterexamples'][0]['observed'], 0)
        self.assertFalse(result['verified'])

    def test_bad_inputs_and_errors_fail_closed(self):
        with patch.object(self.runner, 'run') as run:
            for cases in ([], self.cases * 2, [ReferenceCase('x', float('nan'), 1, 'e')]):
                with self.assertRaises(ValueError):
                    self.sample(cases)
            with self.assertRaises(ValueError):
                self.sample(baseline='different')
            run.assert_not_called()
        with patch.object(self.runner, 'run', side_effect=RuntimeError('secret')):
            with self.assertRaisesRegex(RuntimeError, '^sample execution failed; reconcile before retry$'):
                self.sample()
        self.assertIsNone(self.store.stage_result('run', 'pipeline.sample.' + self.candidate['id'] + '.complete'))

    def test_partial_memory_conflict_cannot_become_match(self):
        from learning import ImmuneMemory
        from hashlib import sha256
        memory = ImmuneMemory(self.store, 'repo', self.candidate['id'], self.candidate['parents'][0])
        memory.remember('candidate:' + sha256(b'case').hexdigest(), 2, 2, 3, evidence='independent')
        with patch.object(self.runner, 'run', return_value=[Observation(2, 0)]):
            with self.assertRaisesRegex(ValueError, 'counterexample conflicts'):
                self.sample()

    def test_provenance_tampering_rejected(self):
        self.store.connection.execute('UPDATE variants SET patch=? WHERE id=?', ('tampered', self.candidate['id']))
        self.store.connection.commit()
        with patch.object(self.runner, 'run') as run, self.assertRaises(ValueError):
            self.sample()
        run.assert_not_called()


@unittest.skipUnless(os.environ.get('EVOLVE_DOCKER_IMAGE'), 'requires provisioned Docker image')
class DockerSampleTests(unittest.TestCase):
    def test_real_catalog_ordered_unique_candidate(self):
        source = (Path(__file__).resolve().parents[2] / 'demo-repositories/catalog/catalog.py').read_text(encoding='utf-8')
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / 'store.db')
            try:
                prepared = prepare(store, 'catalog-run', 'catalog', 'fixture', {'catalog.py': source}, input_domain='json')
                candidate = next(c for c in prepared['candidates'] if c['strategy'] == 'ordered_unique_json')
                runner = DockerRunner(os.environ['EVOLVE_DOCKER_IMAGE'], 'ordered_unique', 30,
                                      docker_host=os.environ.get('EVOLVE_DOCKER_HOST'))
                cases = [ReferenceCase('order', [5, 2, 5, 1], [5, 2, 1], 'fixture:order'),
                         ReferenceCase('unhashable', [[1], {'x': 1}, [1]], [[1], {'x': 1}], 'fixture:unhashable'),
                         ReferenceCase('numeric', [True, 1, 1.0, 0, False], [True, 0], 'fixture:numeric')]
                result = sample(store, 'catalog-run', candidate['id'], source, candidate['source'], cases, runner)
                self.assertEqual(result['status'], 'sampled_match')
                self.assertFalse(result['verified'] or result['eligible'] or result['trusted'])
            finally:
                store.close()

    def test_real_docker_sample(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / 'store.db')
            try:
                prepared = prepare(store, 'run', 'repo', 'commit', {'a.py': SOURCE})
                candidate = prepared['candidates'][0]
                runner = DockerRunner(os.environ['EVOLVE_DOCKER_IMAGE'], 'f', 30,
                                      docker_host=os.environ.get('EVOLVE_DOCKER_HOST'))
                result = sample(store, 'run', candidate['id'], SOURCE, candidate['source'],
                                [ReferenceCase('one', 2, 4, 'reference')], runner)
                self.assertEqual(result['status'], 'sampled_match')
                self.assertFalse(result['verified'] or result['trusted'])
            finally:
                store.close()
