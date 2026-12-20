"""Explicitly opted-in real Docker test of the identified start/attach path.

This test intentionally retains its recovery database after any attempted start:
CLI completion alone does not establish that daemon-side effects are quiescent.
"""
import json
import os
import shutil
import sys
import tempfile
import unittest

from sandbox.docker_runner import DockerRunner
from sandbox.recovery import DockerRecovery

# Fixed, trusted test fixture. It is sent as data to DockerRecovery and is never
# imported, compiled or executed by this test process.
_FIXTURE_SOURCE = 'def f(value):\n    return value + 7\n'
_FIXTURE_INPUTS = [3, -2]
_KEY = 'identified-start-fixture'


@unittest.skipUnless(os.environ.get('EVOLVE_IDENTIFIED_START_DOCKER_TEST') == '1',
                     'set EVOLVE_IDENTIFIED_START_DOCKER_TEST=1 to execute the fixed Docker fixture')
class IdentifiedStartDockerIntegrationTests(unittest.TestCase):
    def test_identified_create_start_attach_and_persisted_state(self):
        image = os.environ.get('EVOLVE_RECOVERY_DOCKER_IMAGE', '')
        executable = os.environ.get('EVOLVE_RECOVERY_DOCKER_CLI', '')
        host = os.environ.get('EVOLVE_RECOVERY_DOCKER_HOST', '')
        self.assertTrue(image and executable and host, 'explicit trusted image, CLI and local host required')
        DockerRunner(image, 'f', docker_executable=executable, docker_host=host)

        directory = tempfile.mkdtemp(prefix='evolve-identified-start-')
        database = os.path.join(directory, 'recovery.db')
        recovery = None
        phase = 'no_create'
        cleanup_error = None
        try:
            recovery = DockerRecovery(database, docker_executable=executable, docker_host=host)
            name = recovery.reserve(_KEY)
            phase = 'create_uncertain'
            container_id = recovery.create_identified(_KEY, image, 'f')
            phase = 'created'
            self.assertRegex(container_id, r'^[0-9a-f]{64}$')

            # A fresh instance must recover the exact identity before start.
            recovery = DockerRecovery(database, docker_executable=executable, docker_host=host)
            self.assertEqual(recovery.reserve(_KEY), name)
            self.assertEqual(recovery.created_identity(_KEY),
                             {'state': 'created', 'image': image, 'function': 'f',
                              'container_id': container_id})
            # Even an exception before observing completion can leave daemon-side
            # operations in flight. Never auto-reconcile after this point.
            phase = 'start_attempted'
            observation = recovery.start_identified(_KEY, _FIXTURE_SOURCE, _FIXTURE_INPUTS, timeout=30)
            phase = 'start_returned'
            self.assertEqual({key: observation[key] for key in ('sampled', 'trusted', 'verified', 'eligible')},
                             {'sampled': False, 'trusted': False, 'verified': False, 'eligible': False})
            values = json.loads(observation['output'])
            self.assertEqual([value['output'] for value in values], [10, 5])
            self.assertEqual(len(values), 2)
            reopened = DockerRecovery(database, docker_executable=executable, docker_host=host)
            self.assertEqual(reopened.created_identity(_KEY),
                             {'state': 'executed', 'image': image, 'function': 'f',
                              'container_id': container_id})
            matching = [item for item in reopened.pending()['reservations'] if item['invocation'] == _KEY]
            self.assertEqual(matching, [{'invocation': _KEY, 'name': name, 'state': 'executed'}])
        finally:
            if phase == 'created' and recovery is not None:
                # The create returned successfully, and no start was attempted.
                # Reconciliation is scoped to the persisted identity and owner.
                phase = 'cleanup_uncertain'
                try:
                    recovery.reconcile(_KEY)
                    phase = 'cleaned'
                except Exception as exc:
                    cleanup_error = f'{type(exc).__name__}: {exc}'
            if phase in ('no_create', 'cleaned'):
                shutil.rmtree(directory)
            else:
                # Includes successful start: neither CLI return nor a listing is
                # independent proof that all daemon-side effects have quiesced.
                print(f'Identified start integration retained recovery database: {database}; '
                      f'key: {_KEY}; phase: {phase}; cleanup error: {cleanup_error}. '
                      'Operator must independently establish CLI and daemon quiescence '
                      'before scoped reconciliation; never repeat the start.', file=sys.stderr)
                if cleanup_error:
                    raise AssertionError('integration cleanup failed; retained recovery database')


if __name__ == '__main__':
    unittest.main()
