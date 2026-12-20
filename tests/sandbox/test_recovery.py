import io
import json
import os
import sqlite3
import subprocess
import tempfile
import threading
import sys
import time
import unittest
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock, patch

from sandbox.recovery import DockerRecovery, RecoveryError

IMAGE = 'python@sha256:' + 'a' * 64
HOST = 'unix:///var/run/docker.sock'
ID = 'b' * 64


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = os.path.join(self.temp.name, 'recovery.db')
        self.exe = os.path.abspath(os.path.join(self.temp.name, 'docker'))
        self.recovery = DockerRecovery(self.path, docker_executable=self.exe, docker_host=HOST)

    def row(self):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute('SELECT name, owner, state FROM docker_recovery WHERE invocation=?', ('job',)).fetchone()

    def completed(self, stdout=b'', code=0):
        return Mock(stdout=io.BytesIO(stdout), stderr=io.BytesIO(),
                    wait=Mock(return_value=code))

    def test_validation(self):
        for executable in ('docker', '', None, os.path.abspath('docker') + '\0'):
            with self.subTest(executable=executable), self.assertRaises(ValueError):
                DockerRecovery(self.path, docker_executable=executable, docker_host=HOST)
        for host in (None, '', 'tcp://localhost:2375', 'unix:///tmp/docker.sock'):
            with self.subTest(host=host), self.assertRaises(ValueError):
                DockerRecovery(self.path, docker_executable=self.exe, docker_host=host)
        with self.assertRaises(ValueError):
            DockerRecovery(':memory:', docker_executable=self.exe, docker_host=HOST)

    def test_database_is_bound_to_endpoint(self):
        with self.assertRaises(RecoveryError):
            DockerRecovery(self.path, docker_executable=self.exe,
                           docker_host='npipe:////./pipe/docker_engine')

    def test_reservation_is_durable_and_concurrent(self):
        def reserve(_):
            instance = DockerRecovery(self.path, docker_executable=self.exe, docker_host=HOST)
            return instance.reserve('job')
        with ThreadPoolExecutor(max_workers=8) as executor:
            names = list(executor.map(reserve, range(16)))
        self.assertEqual(len(set(names)), 1)
        self.assertEqual(self.row()[2], 'reserved')

    def test_pending_lists_open_reservations_bounded_across_restart(self):
        self.assertEqual(self.recovery.pending(), {'reservations': [], 'truncated': False})
        first = self.recovery.reserve('a')
        second = self.recovery.reserve('b')
        self.recovery.reserve('closed')
        self.recovery.reconcile('closed')
        with patch('sandbox.recovery.subprocess.Popen', return_value=self.completed()):
            self.recovery.create('b', IMAGE, 'f')
        reopened = DockerRecovery(self.path, docker_executable=self.exe, docker_host=HOST)
        with patch('sandbox.recovery.subprocess.Popen') as run:
            self.assertEqual(reopened.pending(limit=1), {
                'reservations': [{'invocation': 'a', 'name': first, 'state': 'reserved'}],
                'truncated': True,
            })
            self.assertEqual(reopened.pending(limit=2), {
                'reservations': [{'invocation': 'a', 'name': first, 'state': 'reserved'},
                                 {'invocation': 'b', 'name': second, 'state': 'created'}],
                'truncated': False,
            })
            run.assert_not_called()
        for limit in (0, 1001, True, 1.5, '1', None):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                reopened.pending(limit=limit)

    def test_create_persists_before_call_and_restricts_container(self):
        name = self.recovery.reserve('job')
        def run(command, **kwargs):
            self.assertEqual(self.row()[2], 'started')
            self.assertEqual(command[0:2], [self.exe, 'create'])
            for flag in ('--network=none', '--read-only', '--cap-drop=ALL', '--security-opt=no-new-privileges',
                         '--pull=never', '--user=65534:65534', '--memory=256m', '--pids-limit=64'):
                self.assertIn(flag, command)
            self.assertIn(name, command)
            self.assertIn('org.evolve.recovery.owner=' + self.row()[1], command)
            self.assertNotIn('--privileged', command)
            self.assertNotIn('--mount', command)
            self.assertEqual(kwargs['env']['DOCKER_HOST'], HOST)
            self.assertNotIn('HOME', kwargs['env'])
            return self.completed(ID.encode())
        with patch('sandbox.recovery.subprocess.Popen', side_effect=run) as mock:
            self.recovery.create('job', IMAGE, 'f')
            with self.assertRaises(RecoveryError):
                self.recovery.create('job', IMAGE, 'f')
            self.assertEqual(mock.call_count, 1)

    def test_reconcile_inspects_and_removes_only_full_owned_id(self):
        name = self.recovery.reserve('job')
        with patch('sandbox.recovery.subprocess.Popen', return_value=self.completed()):
            self.recovery.create('job', IMAGE, 'f')
        owner = self.row()[1]
        details = json.dumps([{'Id': ID, 'Name': '/' + name, 'Config': {'Labels': {'org.evolve.recovery.owner': owner}}}]).encode()
        with patch('sandbox.recovery.subprocess.Popen', side_effect=[self.completed((ID + '\n').encode()),
                                                                    self.completed(details), self.completed()]) as run:
            self.assertTrue(self.recovery.reconcile('job'))
            self.assertEqual(run.call_args_list[1].args[0], [self.exe, 'inspect', ID])
            self.assertEqual(run.call_args_list[2].args[0], [self.exe, 'rm', '-f', ID])
        self.assertEqual(self.row()[2], 'closed')
        with patch('sandbox.recovery.subprocess.Popen') as run:
            self.assertFalse(self.recovery.reconcile('job'))
            run.assert_not_called()

    def test_ambiguity_and_ownership_mismatch_fail_closed(self):
        self.recovery.reserve('job')
        with patch('sandbox.recovery.subprocess.Popen', return_value=self.completed()):
            self.recovery.create('job', IMAGE, 'f')
        for listing in (b'abc\n', (ID + '\n' + ID + '\n').encode()):
            with patch('sandbox.recovery.subprocess.Popen', return_value=self.completed(listing)) as run:
                with self.assertRaises(RecoveryError):
                    self.recovery.reconcile('job')
                self.assertEqual(run.call_count, 1)
        details = json.dumps([{'Id': ID, 'Name': '/unrelated', 'Config': {'Labels': {}}}]).encode()
        with patch('sandbox.recovery.subprocess.Popen', side_effect=[self.completed(ID.encode()), self.completed(details)]) as run:
            with self.assertRaises(RecoveryError):
                self.recovery.reconcile('job')
            self.assertEqual(run.call_count, 2)
        self.assertEqual(self.row()[2], 'created')

    def test_failure_is_uncertain_and_empty_listing_closes(self):
        self.recovery.reserve('job')
        with patch('sandbox.recovery.subprocess.Popen', side_effect=subprocess.TimeoutExpired('docker', 10)):
            with self.assertRaises(RecoveryError):
                self.recovery.create('job', IMAGE, 'f')
        with self.assertRaises(RecoveryError):
            self.recovery.create('job', IMAGE, 'f')
        with patch('sandbox.recovery.subprocess.Popen', return_value=self.completed(b'', 1)):
            with self.assertRaises(RecoveryError):
                self.recovery.reconcile('job')
        with patch('sandbox.recovery.subprocess.Popen', return_value=self.completed()):
            self.assertFalse(self.recovery.reconcile('job'))
        self.assertEqual(self.row()[2], 'closed')

    def test_acknowledged_and_interrupted_create_states_survive_reopen(self):
        self.recovery.reserve('acknowledged')
        self.recovery.reserve('interrupted')
        with patch.object(self.recovery, '_docker', return_value=b'') as docker:
            self.recovery.create('acknowledged', IMAGE, 'f')
            self.assertEqual(docker.call_count, 1)
        # Simulate process loss after the daemon may have acted but before the
        # caller observes the acknowledgement. No candidate is executed here.
        with patch.object(self.recovery, '_docker', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.recovery.create('interrupted', IMAGE, 'f')
        reopened = DockerRecovery(self.path, docker_executable=self.exe, docker_host=HOST)
        states = {row['invocation']: row['state'] for row in reopened.pending()['reservations']}
        self.assertEqual(states, {'acknowledged': 'created', 'interrupted': 'started'})
        with patch.object(reopened, '_docker') as docker:
            for key in states:
                with self.assertRaises(RecoveryError):
                    reopened.create(key, IMAGE, 'f')
            docker.assert_not_called()

    def test_control_process_timeout_and_output_limits_cleanup(self):
        # Launch Python instead of Docker at the process boundary to exercise real pipes.
        popen = subprocess.Popen
        scripts = {
            'timeout': 'import time; time.sleep(30)',
            'stdout': 'import os; os.write(1, b"x" * 200000)',
            'stderr': 'import os; os.write(2, b"secret" * 40000)',
            'both': 'import os; os.write(1, b"x" * 200000); os.write(2, b"y" * 200000)',
        }
        for name, script in scripts.items():
            with self.subTest(name=name):
                processes = []
                def start(_command, **kwargs):
                    process = popen([sys.executable, '-c', script], **kwargs)
                    processes.append(process)
                    return process
                started = time.monotonic()
                with patch('sandbox.recovery._TIMEOUT', 0.5), \
                     patch('sandbox.recovery._OUTPUT_LIMIT', 4096), \
                     patch('sandbox.recovery.subprocess.Popen', side_effect=start):
                    with self.assertRaises(RecoveryError) as error:
                        self.recovery._docker(['inspect', 'secret'])
                self.assertNotIn('secret', str(error.exception))
                self.assertIsNone(error.exception.__cause__)
                self.assertLess(time.monotonic() - started, 5)
                self.assertIsNotNone(processes[0].poll())
                self.assertTrue(processes[0].stdout.closed)
                self.assertTrue(processes[0].stderr.closed)

    def test_control_process_read_error_and_wait_timeout_close_streams(self):
        for failure in ('read', 'wait'):
            with self.subTest(failure=failure):
                process = self.completed()
                if failure == 'read':
                    process.stdout = Mock()
                    process.stdout.read.side_effect = OSError('private output')
                else:
                    process.wait.side_effect = subprocess.TimeoutExpired('private command', 1)
                with patch('sandbox.recovery.subprocess.Popen', return_value=process):
                    with self.assertRaises(RecoveryError) as error:
                        self.recovery._docker(['ps'])
                self.assertNotIn('private', str(error.exception))
                process.kill.assert_called_once()
                if failure == 'read':
                    process.stdout.close.assert_called_once()
                else:
                    self.assertTrue(process.stdout.closed)
                self.assertTrue(process.stderr.closed)

    def test_control_process_output_boundaries_and_failure_are_sanitized(self):
        popen = subprocess.Popen
        for script, expected in (
                ('import os; os.write(1, b"x" * 4096); os.write(2, b"y" * 4096)', b'x' * 4096),
                ('import os; os.write(2, b"private"); raise SystemExit(1)', None)):
            processes = []
            def start(_command, **kwargs):
                process = popen([sys.executable, '-c', script], **kwargs)
                processes.append(process)
                return process
            with patch('sandbox.recovery._OUTPUT_LIMIT', 4096), \
                 patch('sandbox.recovery.subprocess.Popen', side_effect=start):
                if expected is None:
                    with self.assertRaises(RecoveryError) as error:
                        self.recovery._docker(['ps'])
                    self.assertNotIn('private', str(error.exception))
                else:
                    self.assertEqual(self.recovery._docker(['ps']), expected)
            self.assertTrue(processes[0].stdout.closed)
            self.assertTrue(processes[0].stderr.closed)

    def test_reserved_can_be_closed_without_docker_and_never_recreated(self):
        self.recovery.reserve('job')
        with patch('sandbox.recovery.subprocess.Popen') as run:
            self.assertFalse(self.recovery.reconcile('job'))
            with self.assertRaises(RecoveryError):
                self.recovery.create('job', IMAGE, 'f')
            run.assert_not_called()

    def test_reconcile_serializes_against_create(self):
        self.recovery.reserve('job')
        entered, release = threading.Event(), threading.Event()
        def run(command, **kwargs):
            if command[1] == 'create':
                entered.set()
                self.assertTrue(release.wait(5))
            return self.completed()
        with patch('sandbox.recovery.subprocess.Popen', side_effect=run):
            with ThreadPoolExecutor(max_workers=2) as pool:
                creating = pool.submit(self.recovery.create, 'job', IMAGE, 'f')
                self.assertTrue(entered.wait(5))
                recovering = pool.submit(self.recovery.reconcile, 'job')
                self.assertFalse(recovering.done())
                release.set()
                creating.result(timeout=5)
                self.assertFalse(recovering.result(timeout=5))


if __name__ == '__main__':
    unittest.main()
