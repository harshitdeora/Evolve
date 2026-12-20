import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from engine import Observation
from sandbox import DockerRunner
from scripts import catalog_sample_evidence as command


IMAGE = 'python@sha256:' + 'a' * 64


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.args = ['--database', str(Path(self.tmp.name) / 'evidence.db'), '--run-id', 'test-run']

    def invoke(self, args=None):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = command.main(self.args if args is None else args)
        events = [json.loads(line) for line in output.getvalue().splitlines()]
        for event in events:
            self.assertTrue(event['timestamp_utc'].endswith('+00:00'))
        return code, events, output.getvalue()

    @staticmethod
    def observations(source, inputs):
        # Predetermined independent expected values, not candidate execution on host.
        return [Observation([5, 2, 1], 0), Observation([[1], {'x': 1}], 0),
                Observation([True, 0], 0)]

    def test_real_pipeline_with_mock_runner_and_checkpoint_replay(self):
        with patch.dict(os.environ, {'EVOLVE_DOCKER_IMAGE': IMAGE}, clear=True), \
             patch.object(DockerRunner, 'run', side_effect=self.observations) as run:
            code, events, output = self.invoke()
            self.assertEqual(code, 0)
            self.assertEqual(run.call_count, 2)
            self.assertEqual(events[-1]['disposition'], 'executed')
            self.assertEqual(events[-1]['status'], 'sampled_match')
            self.assertFalse(events[-1]['verified'])
            self.assertNotIn('ordered_unique', output)
            self.assertNotIn(IMAGE, output)
            self.assertNotIn('test-run', output)
            self.assertNotIn('unhashable', output)
            code, events, _ = self.invoke()
            self.assertEqual(code, 0)
            self.assertEqual(run.call_count, 2)
            self.assertEqual(events[-1]['disposition'], 'checkpoint_replay')

    def test_mismatch_is_failure_and_does_not_emit_observations(self):
        with patch.dict(os.environ, {'EVOLVE_DOCKER_IMAGE': IMAGE}, clear=True), \
             patch.object(DockerRunner, 'run', side_effect=[self.observations('', []),
                         [Observation('secret-output', 0)] * 3]):
            code, events, output = self.invoke()
        self.assertEqual(code, 1)
        self.assertEqual(events[-1]['status'], 'candidate_mismatch')
        self.assertNotIn('secret-output', output)

    def test_failure_is_sanitized_and_invalid_config_never_runs(self):
        with patch.dict(os.environ, {'EVOLVE_DOCKER_IMAGE': IMAGE}, clear=True), \
             patch.object(DockerRunner, 'run', side_effect=RuntimeError('secret-error')):
            code, events, output = self.invoke()
            self.assertEqual(code, 1)
            self.assertEqual(events[-1]['stage'], 'sample')
            self.assertNotIn('secret-error', output)
        with patch.dict(os.environ, {}, clear=True), patch.object(DockerRunner, 'run') as run:
            code, events, _ = self.invoke()
            self.assertEqual(code, 1)
            self.assertEqual(events[-1]['stage'], 'configuration')
            run.assert_not_called()
        with patch.dict(os.environ, {'EVOLVE_DOCKER_IMAGE': IMAGE}, clear=True):
            code, _, output = self.invoke(['--database', ':memory:', '--run-id', 'secret'])
            self.assertEqual(code, 1)
            self.assertNotIn('secret', output)


@unittest.skipUnless(os.environ.get('EVOLVE_RUN_REAL_CATALOG_SAMPLE') == '1',
                     'requires explicit opt-in and provisioned Docker image')
class DockerCommandTests(unittest.TestCase):
    def test_real_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = command.main(['--database', str(Path(tmp) / 'evidence.db'), '--run-id', 'docker-test'])
            events = [json.loads(line) for line in output.getvalue().splitlines()]
            self.assertEqual(code, 0, events)
            self.assertEqual(events[-1]['disposition'], 'executed')
            self.assertEqual(events[-1]['status'], 'sampled_match')
            self.assertFalse(events[-1]['eligible'])


if __name__ == '__main__':
    unittest.main()
