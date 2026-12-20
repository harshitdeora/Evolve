"""Opt-in process interruption test; creates stopped containers only."""
import json
from contextlib import closing
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest

from sandbox.docker_runner import DockerRunner
from sandbox.recovery import DockerRecovery


# Trusted test helper, not candidate code. The marker is published only after
# create has returned, including its SQLite commit and Docker CLI completion.
_HELPER = r'''
import os
import sys
import time
from sandbox.recovery import DockerRecovery

database, executable, host, image, marker = sys.argv[1:]
recovery = DockerRecovery(database, docker_executable=executable, docker_host=host)
recovery.reserve('target')
recovery.create('target', image, 'f')
with open(marker + '.tmp', 'x', encoding='ascii') as output:
    output.write('create returned\n')
    output.flush()
    os.fsync(output.fileno())
os.replace(marker + '.tmp', marker)
while True:
    time.sleep(1)
'''

_RECONCILE_HELPER = r'''
import json
import sys
from sandbox.recovery import DockerRecovery

database, executable, host = sys.argv[1:]
recovery = DockerRecovery(database, docker_executable=executable, docker_host=host)
name = recovery.reserve('target')
removed = recovery.reconcile('target')
again = recovery.reconcile('target')
print(json.dumps([name, removed, again]))
'''


@unittest.skipUnless(os.environ.get('EVOLVE_RECOVERY_DOCKER_TEST') == '1',
                     'set EVOLVE_RECOVERY_DOCKER_TEST=1 to use a real Docker daemon')
class DockerRecoveryProcessIntegrationTests(unittest.TestCase):
    def test_reconcile_after_helper_killed_post_create(self):
        image = os.environ.get('EVOLVE_RECOVERY_DOCKER_IMAGE', '')
        executable = os.environ.get('EVOLVE_RECOVERY_DOCKER_CLI', '')
        host = os.environ.get('EVOLVE_RECOVERY_DOCKER_HOST', '')
        self.assertTrue(image and executable and host, 'explicit image, CLI and host are required')
        DockerRunner(image, 'f', docker_executable=executable, docker_host=host)

        directory = tempfile.mkdtemp(prefix='evolve-recovery-process-')
        database = os.path.join(directory, 'recovery.db')
        marker = os.path.join(directory, 'created')
        recovery = None
        helper = None
        attempted = []
        uncertain = set()
        cleanup_errors = []
        try:
            recovery = DockerRecovery(database, docker_executable=executable, docker_host=host)
            sentinel_name = recovery.reserve('sentinel')
            attempted.append('sentinel')
            uncertain.add('sentinel')
            recovery.create('sentinel', image, 'f')
            uncertain.remove('sentinel')

            attempted.append('target')
            uncertain.add('target')
            helper = subprocess.Popen([sys.executable, '-c', _HELPER, database, executable,
                                       host, image, marker], stdin=subprocess.DEVNULL,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            deadline = time.monotonic() + 45
            while not os.path.isfile(marker):
                if helper.poll() is not None:
                    self.fail('helper exited before confirming create; outcome uncertain')
                if time.monotonic() >= deadline:
                    self.fail('helper create confirmation timed out; outcome uncertain')
                time.sleep(0.05)
            with open(marker, encoding='ascii') as confirmation:
                self.assertEqual(confirmation.read(), 'create returned\n')
            self.assertIsNone(helper.poll(), 'helper exited before forced termination')
            helper.kill()
            helper.wait(timeout=5)
            uncertain.remove('target')

            # Inspect persisted state after the helper dies; a second fresh process
            # below performs reconciliation, independently of the creator.
            recovery = DockerRecovery(database, docker_executable=executable, docker_host=host)
            with closing(sqlite3.connect(database)) as db:
                rows = dict((key, (name, owner, state)) for key, name, owner, state in
                            db.execute('SELECT invocation, name, owner, state FROM docker_recovery'))
            self.assertEqual(set(rows), {'target', 'sentinel'})
            self.assertEqual(rows['target'][2], 'created')
            self.assertEqual(rows['sentinel'][0], sentinel_name)
            self.assertEqual(recovery.reserve('target'), rows['target'][0])

            def inspect(key):
                name, owner, _ = rows[key]
                ids = recovery._docker(['ps', '-a', '--no-trunc', '--filter',
                                        f'name=^/{name}$', '--format', '{{.ID}}']).decode('ascii').splitlines()
                self.assertEqual(len(ids), 1)
                self.assertRegex(ids[0], r'^[0-9a-f]{64}$')
                details = json.loads(recovery._docker(['inspect', ids[0]]))
                self.assertEqual(len(details), 1)
                self.assertEqual(details[0]['Id'], ids[0])
                self.assertEqual(details[0]['Name'], '/' + name)
                self.assertEqual(details[0]['Config']['Labels']['org.evolve.recovery.owner'], owner)
                self.assertEqual(details[0]['State']['Status'], 'created')
                return ids[0]

            target_id = inspect('target')
            sentinel_id = inspect('sentinel')
            self.assertNotEqual(target_id, sentinel_id)
            # A failed or timed-out reconciliation may leave a CLI/daemon operation
            # in flight. Retain the DB rather than racing it during cleanup.
            uncertain.add('target')
            result = subprocess.run([sys.executable, '-c', _RECONCILE_HELPER, database,
                                     executable, host], stdin=subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                    timeout=45, check=True)
            self.assertEqual(json.loads(result.stdout), [rows['target'][0], True, False])
            uncertain.remove('target')
            self.assertEqual(recovery._docker(['ps', '-a', '--no-trunc', '--filter',
                                              f'name=^/{rows["target"][0]}$',
                                              '--format', '{{.ID}}']), b'')
            self.assertEqual(inspect('sentinel'), sentinel_id)
            self.assertFalse(recovery.reconcile('target'))
        finally:
            if helper is not None and helper.poll() is None:
                try:
                    helper.kill()
                    helper.wait(timeout=5)
                except (OSError, subprocess.TimeoutExpired) as exc:
                    cleanup_errors.append(f'helper termination: {type(exc).__name__}: {exc}')
            if recovery is not None:
                for key in reversed(attempted):
                    if key in uncertain:
                        continue
                    try:
                        recovery.reconcile(key)
                    except Exception as exc:
                        cleanup_errors.append(f'{key}: {type(exc).__name__}: {exc}')
            if uncertain or cleanup_errors:
                print(f'Recovery process test cleanup incomplete; retained database: {database}; '
                      f'uncertain creates: {sorted(uncertain)}; cleanup errors: {cleanup_errors}',
                      file=sys.stderr)
                if cleanup_errors:
                    raise AssertionError('integration cleanup failed; see retained database')
            else:
                shutil.rmtree(directory)


if __name__ == '__main__':
    unittest.main()
