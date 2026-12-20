"""Explicitly enabled tests against a trusted local Docker daemon; never start containers."""
import json
import os
import shutil
import sys
import tempfile
import unittest

from sandbox.docker_runner import DockerRunner
from sandbox.recovery import DockerRecovery


@unittest.skipUnless(os.environ.get('EVOLVE_RECOVERY_DOCKER_TEST') == '1',
                     'set EVOLVE_RECOVERY_DOCKER_TEST=1 to use a real Docker daemon')
class DockerRecoveryIntegrationTests(unittest.TestCase):
    def test_owned_container_removed_without_touching_other_container(self):
        image = os.environ.get('EVOLVE_RECOVERY_DOCKER_IMAGE', '')
        executable = os.environ.get('EVOLVE_RECOVERY_DOCKER_CLI', '')
        host = os.environ.get('EVOLVE_RECOVERY_DOCKER_HOST', '')
        self.assertTrue(image and executable and host, 'explicit image, CLI and host are required')
        DockerRunner(image, 'f', docker_executable=executable, docker_host=host)

        # Keep the database if cleanup is uncertain, for operator-assisted recovery.
        directory = tempfile.mkdtemp(prefix='evolve-recovery-integration-')
        database = os.path.join(directory, 'recovery.db')
        recovery = None
        attempted = []
        uncertain = set()
        cleanup_errors = []
        try:
            recovery = DockerRecovery(database, docker_executable=executable, docker_host=host)
            names = {key: recovery.reserve(key) for key in ('target', 'sentinel')}
            for key in ('target', 'sentinel'):
                attempted.append(key)
                # An error can leave a daemon-side create in flight. Do not reconcile
                # that key until an operator has independently established quiescence.
                uncertain.add(key)
                recovery.create(key, image, 'f')
                uncertain.remove(key)

            def inspect(name):
                ids = recovery._docker(['ps', '-a', '--no-trunc', '--filter',
                                        f'name=^/{name}$', '--format', '{{.ID}}']).decode('ascii').splitlines()
                self.assertEqual(len(ids), 1)
                self.assertRegex(ids[0], r'^[0-9a-f]{64}$')
                details = json.loads(recovery._docker(['inspect', ids[0]]))
                self.assertEqual(len(details), 1)
                self.assertEqual(details[0]['Id'], ids[0])
                self.assertEqual(details[0]['Name'], '/' + name)
                self.assertEqual(details[0]['State']['Status'], 'created')
                return ids[0]

            target_id = inspect(names['target'])
            sentinel_id = inspect(names['sentinel'])
            self.assertNotEqual(target_id, sentinel_id)
            # Reopen the DB to exercise persisted identity, rather than instance state.
            recovery = DockerRecovery(database, docker_executable=executable, docker_host=host)
            self.assertEqual(recovery.reserve('target'), names['target'])
            self.assertTrue(recovery.reconcile('target'))
            self.assertEqual(recovery._docker(['ps', '-a', '--no-trunc', '--filter',
                                              f'name=^/{names["target"]}$', '--format', '{{.ID}}']), b'')
            self.assertEqual(inspect(names['sentinel']), sentinel_id)
            self.assertFalse(recovery.reconcile('target'))
        finally:
            if recovery is not None:
                for key in reversed(attempted):
                    if key in uncertain:
                        continue
                    try:
                        recovery.reconcile(key)
                    except Exception as exc:
                        cleanup_errors.append(f'{key}: {type(exc).__name__}: {exc}')
            if uncertain or cleanup_errors:
                # Never remove by a guessed name or ID, and never lose the owner DB.
                print(f'Recovery integration cleanup incomplete; retained database: {database}; '
                      f'uncertain creates: {sorted(uncertain)}; cleanup errors: {cleanup_errors}', file=sys.stderr)
                if cleanup_errors:
                    raise AssertionError('integration container cleanup failed; see retained database')
            else:
                shutil.rmtree(directory)


if __name__ == '__main__':
    unittest.main()
