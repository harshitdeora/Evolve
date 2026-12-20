import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from database.store import Store
from pipeline.recovery_plan import prepare_recovery_plan
from sandbox import DockerRunner
from sandbox.recovery import DockerRecovery, RecoveryError
from tests.pipeline.test_batch import SOURCE, proposals
from validation import ReferenceCase

HOST = 'unix:///var/run/docker.sock'
IMAGE = 'python@sha256:' + 'a' * 64


class PipelineRecoveryPlanTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.store = Store(root / 'pipeline.db')
        self.addCleanup(self.store.close)
        self.executable = str(root / 'docker')
        self.recovery = DockerRecovery(str(root / 'recovery.db'), docker_executable=self.executable, docker_host=HOST)
        self.runner = DockerRunner(IMAGE, 'f', docker_executable=self.executable, docker_host=HOST)
        self.cases = [ReferenceCase('one', 2, 32, 'independent fixture')]
        self.generator = patch('pipeline.experiment.generate_candidates', side_effect=proposals)
        self.generator.start()
        self.addCleanup(self.generator.stop)

    def plan(self, **changes):
        values = {'store': self.store, 'recovery': self.recovery, 'run_id': 'run',
                  'repository': 'repo', 'baseline_commit': 'commit', 'sources': {'a.py': SOURCE},
                  'cases': self.cases, 'runner': self.runner, 'max_candidates': 2}
        values.update(changes)
        return prepare_recovery_plan(**values)

    def test_pipeline_candidates_have_stable_phase_identities_without_execution(self):
        with patch.object(self.runner, 'run', side_effect=AssertionError('host execution forbidden')) as run, \
                patch.object(self.recovery, '_docker', side_effect=AssertionError('Docker forbidden')) as docker:
            result = self.plan()
            replay = self.plan()
        run.assert_not_called()
        docker.assert_not_called()
        candidates = result['prepared']['candidates']
        self.assertEqual(len(candidates), 2)
        self.assertEqual(result, replay)
        self.assertEqual([(s['candidate'], s['phase']) for s in result['reservations']],
                         [(c['id'], phase) for c in candidates for phase in ('baseline', 'candidate')])
        self.assertEqual([s['state'] for s in result['reservations']], ['reserved'] * 4)
        self.assertFalse(result['sampled'] or result['trusted'] or result['verified'] or result['eligible'])

    def test_real_generator_prepares_persisted_candidates_without_execution(self):
        from mutations.strategies import generate_candidates
        source = 'def f(x):\n    return x + (0 + 2)\n'
        with patch('pipeline.experiment.generate_candidates', new=generate_candidates), \
                patch.object(self.runner, 'run') as run, patch.object(self.recovery, '_docker') as docker:
            result = self.plan(sources={'a.py': source}, max_candidates=1)
            self.assertEqual(len(result['prepared']['candidates']), 1)
            candidate = result['prepared']['candidates'][0]
            self.assertNotEqual(candidate['source'], source)
            self.assertEqual(len(result['reservations']), 2)
            row = self.store.connection.execute('SELECT run_id FROM variants WHERE id=?',
                                                (candidate['id'],)).fetchone()
            self.assertEqual(row, ('run',))
            self.assertEqual(self.plan(sources={'a.py': source}, max_candidates=1), result)
            run.assert_not_called()
            docker.assert_not_called()

    def test_uncertain_attempt_stays_blocked_and_no_execution_on_replanning(self):
        result = self.plan()
        key = result['reservations'][0]['invocation']
        with patch.object(self.recovery, '_docker', side_effect=TimeoutError):
            with self.assertRaises(TimeoutError):
                self.recovery.create(key, IMAGE, 'f')
        with patch.object(self.runner, 'run') as run, patch.object(self.recovery, '_docker') as docker:
            replay = self.plan()
            self.assertEqual(replay['reservations'][0]['state'], 'started')
            self.assertEqual(replay['reservations'][0]['invocation'], key)
            with self.assertRaises(RecoveryError):
                self.recovery.create(key, IMAGE, 'f')
            run.assert_not_called()
            docker.assert_not_called()

    def test_crash_between_reservation_and_pipeline_checkpoint_reuses_mapping(self):
        from pipeline import recovery_plan as module
        checkpoint = module._checkpoint
        def interrupted(store, run_id, key, value):
            if key == 'pipeline.recovery_plan.identities':
                raise KeyboardInterrupt()
            return checkpoint(store, run_id, key, value)
        with patch.object(module, '_checkpoint', side_effect=interrupted):
            with self.assertRaises(KeyboardInterrupt):
                self.plan()
        before = self.recovery.pending()['reservations']
        self.assertEqual(len(before), 4)
        with patch.object(self.runner, 'run') as run, patch.object(self.recovery, '_docker') as docker:
            recovered = self.plan()
            run.assert_not_called()
            docker.assert_not_called()
        self.assertEqual({s['invocation'] for s in before},
                         {s['invocation'] for s in recovered['reservations']})

    def test_changed_reference_and_runner_configuration_fail_closed(self):
        self.plan()
        changed_cases = [ReferenceCase('one', 2, 33, 'independent fixture')]
        other = DockerRunner(IMAGE, 'f', docker_executable=self.executable, docker_host=HOST, timeout=12)
        mismatch = DockerRunner(IMAGE, 'f', docker_executable=str(Path(self.temp.name) / 'other'), docker_host=HOST)
        with patch.object(self.runner, 'run') as run, patch.object(self.recovery, '_docker') as docker:
            for kwargs in ({'cases': changed_cases}, {'runner': other}, {'runner': mismatch},
                           {'sources': {'a.py': SOURCE + '\n'}}):
                with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                    self.plan(**kwargs)
            run.assert_not_called()
            docker.assert_not_called()

    def test_empty_proposals_return_no_reservations(self):
        with patch('pipeline.experiment.generate_candidates', return_value=[]), \
                patch.object(self.runner, 'run') as run, patch.object(self.recovery, '_docker') as docker:
            result = self.plan()
            self.assertEqual(result['reservations'], [])
            self.assertEqual(self.plan(), result)
            run.assert_not_called()
            docker.assert_not_called()


if __name__ == '__main__':
    unittest.main()
