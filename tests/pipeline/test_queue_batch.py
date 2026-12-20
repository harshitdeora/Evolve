import difflib
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from database.store import Store
from database.worker import QueueWorker
from engine import Observation
from mutations.strategies import Candidate
from pipeline.queue_batch import BATCH_HANDLER, make_batch_handler
from sandbox import DockerRunner
from validation import ReferenceCase


SOURCE = 'def f(x):\n    return x + (10 + 20)\n'


def proposal(source, **kwargs):
    text = source.replace('10', '11')
    return [Candidate(text, 'fixture', ''.join(difflib.unified_diff(
        source.splitlines(keepends=True), text.splitlines(keepends=True),
        fromfile='original', tofile='candidate')), hashlib.sha256(text.encode()).hexdigest())]


class QueuedBatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / 'store.db')
        self.store.create_run('run', 'repo', 'commit')
        self.runner = DockerRunner('python@sha256:' + 'a' * 64, 'f')
        self.cases = [ReferenceCase('one', {'x': 2}, 32, 'independent')]
        self.now = 100.0

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def handler(self, **kwargs):
        return make_batch_handler(self.store, 'run', 'batch', 'repo', 'commit',
                                  {'a.py': SOURCE}, self.cases, self.runner, **kwargs)

    def worker(self, handler):
        return QueueWorker(self.store, 'worker', {BATCH_HANDLER: handler}, 10, 3,
                           clock=lambda: self.now)

    def test_end_to_end_and_expired_completion_replays_checkpoint(self):
        handler = self.handler(max_candidates=1)
        self.store.enqueue('run', 'batch', {'handler': BATCH_HANDLER})
        def run_and_expire(*args):
            self.now = 111.0
            return [Observation(32, 0)]
        with patch('pipeline.experiment.generate_candidates', side_effect=proposal), \
                patch.object(self.runner, 'run', side_effect=run_and_expire) as run:
            self.assertEqual(self.worker(handler).run(1)[0].status, 'lease_lost')
            self.assertEqual(run.call_count, 2)
            self.assertIsNotNone(self.store.stage_result('run', 'pipeline.batch.complete'))
            with patch.object(self.runner, 'run', side_effect=AssertionError('reexecuted')):
                self.assertEqual(self.worker(handler).run(1)[0].status, 'finished')
        result = self.store.connection.execute(
            "SELECT result_json FROM jobs WHERE run_id='run' AND job_key='batch'").fetchone()[0]
        self.assertIn('pipeline.batch.complete', result)
        self.assertNotIn(SOURCE, result)

    def test_executable_is_validated_and_pinned_through_queue(self):
        executable = str(Path(self.tmp.name) / 'docker')
        Path(executable).touch()
        self.runner.docker_executable = executable
        handler = self.handler(max_candidates=1)
        self.store.enqueue('run', 'batch', {'handler': BATCH_HANDLER})
        with patch('pipeline.experiment.generate_candidates', side_effect=proposal), \
                patch.object(self.runner, 'run', return_value=[Observation(32, 0)]):
            self.assertEqual(self.worker(handler).run(1)[0].status, 'finished')
        batch = self.store.stage_result('run', 'pipeline.batch.input')
        self.assertEqual(batch['runner']['docker_executable'], executable)
        candidate = batch['candidate_ids'][0]
        sampled = self.store.stage_result('run', 'pipeline.sample.' + candidate + '.input')
        self.assertEqual(sampled['runner']['docker_executable'], executable)

    def test_payload_and_identity_are_not_configuration(self):
        handler = self.handler()
        self.store.enqueue('run', 'batch', {'handler': BATCH_HANDLER, 'source': 'untrusted'})
        with patch.object(self.runner, 'run') as run:
            self.assertEqual(self.worker(handler).run(1)[0].status, 'handler_error')
            run.assert_not_called()
        self.assertIsNone(self.store.stage_result('run', 'pipeline.prepare.complete'))

    def test_detached_references(self):
        handler = self.handler(max_candidates=1)
        self.cases[0].input['x'] = 999
        self.store.enqueue('run', 'batch', {'handler': BATCH_HANDLER})
        with patch('pipeline.experiment.generate_candidates', side_effect=proposal), \
                patch.object(self.runner, 'run', return_value=[Observation(32, 0)]) as run:
            self.assertEqual(self.worker(handler).run(1)[0].status, 'finished')
            self.assertEqual(run.call_args_list[0].args[1], [{'x': 2}])
        self.assertFalse(self.store.stage_result('run', 'pipeline.batch.complete')['verified'])

    def test_retry_rejects_changed_references(self):
        handler = self.handler(max_candidates=1)
        self.store.enqueue('run', 'batch', {'handler': BATCH_HANDLER})
        with patch('pipeline.experiment.generate_candidates', side_effect=proposal), \
                patch.object(self.runner, 'run', side_effect=RuntimeError('interrupted')):
            self.assertEqual(self.worker(handler).run(1)[0].status, 'handler_error')
        self.now = 111.0
        self.cases = [ReferenceCase('one', {'x': 2}, 33, 'independent')]
        with patch('pipeline.experiment.generate_candidates', side_effect=proposal), \
                patch.object(self.runner, 'run') as run:
            self.assertEqual(self.worker(self.handler(max_candidates=1)).run(1)[0].status,
                             'handler_error')
            run.assert_not_called()

    def test_wrong_job_identity_is_rejected(self):
        self.store.enqueue('run', 'other', {'handler': BATCH_HANDLER})
        with patch.object(self.runner, 'run') as run:
            self.assertEqual(self.worker(self.handler()).run(1)[0].status, 'handler_error')
            run.assert_not_called()

    def test_invalid_executable_is_rejected_when_binding(self):
        self.runner.docker_executable = 'relative-docker'
        with self.assertRaises(ValueError):
            self.handler()

    def test_bounds_and_reference_validation(self):
        for limit in (0, 21, True):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                self.handler(max_candidates=limit)
        self.cases = []
        with self.assertRaises(ValueError):
            self.handler()


if __name__ == '__main__':
    unittest.main()
