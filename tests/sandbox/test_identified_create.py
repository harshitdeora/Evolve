import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from sandbox.recovery import DockerRecovery, RecoveryError

HOST = 'unix:///var/run/docker.sock'
IMAGE = 'python@sha256:' + 'a' * 64
ID = 'b' * 64


class IdentifiedCreateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = str(Path(self.temp.name) / 'recovery.db')
        self.exe = str(Path(self.temp.name) / 'docker')
        self.recovery = DockerRecovery(self.path, docker_executable=self.exe, docker_host=HOST)
        self.recovery.reserve('job')

    def test_create_is_fenced_before_cli_and_receipt_survives_reopen(self):
        def create(command):
            self.assertEqual(self.recovery.created_identity('job'),
                             {'state': 'started', 'image': IMAGE, 'function': 'f', 'container_id': None})
            self.assertEqual(command[0], 'create')
            for option in ('--pull=never', '--network=none', '--read-only', '--cap-drop=ALL',
                           '--security-opt=no-new-privileges', '--user=65534:65534', '--memory=256m',
                           '--pids-limit=64'):
                self.assertIn(option, command)
            self.assertTrue(any(s.startswith('org.evolve.recovery.owner=') for s in command))
            self.assertNotIn('--privileged', command)
            self.assertNotIn('--mount', command)
            return (ID + '\n').encode()
        with patch.object(self.recovery, '_docker', side_effect=create) as docker:
            self.assertEqual(self.recovery.create_identified('job', IMAGE, 'f'), ID)
            self.assertEqual(docker.call_count, 1)
        reopened = DockerRecovery(self.path, docker_executable=self.exe, docker_host=HOST)
        self.assertEqual(reopened.created_identity('job'),
                         {'state': 'created', 'image': IMAGE, 'function': 'f', 'container_id': ID})
        with patch.object(reopened, '_docker') as docker:
            with self.assertRaises(RecoveryError):
                reopened.create_identified('job', IMAGE, 'f')
            docker.assert_not_called()

    def test_interrupted_or_malformed_result_never_retries(self):
        for index, outcome in enumerate((KeyboardInterrupt(), TimeoutError(), b'', b'c' * 63,
                                         b'c' * 64 + b'\n\n', b'\xff')):
            key = 'job' if index == 0 else 'job' + str(index)
            if index:
                self.recovery.reserve(key)
            effect = outcome if isinstance(outcome, BaseException) else None
            with patch.object(self.recovery, '_docker', side_effect=effect, return_value=outcome):
                with self.assertRaises((KeyboardInterrupt, TimeoutError, RecoveryError)):
                    self.recovery.create_identified(key, IMAGE, 'f')
            self.assertEqual(self.recovery.created_identity(key)['state'], 'started')
            self.assertIsNone(self.recovery.created_identity(key)['container_id'])
            with patch.object(self.recovery, '_docker') as docker:
                with self.assertRaises(RecoveryError):
                    self.recovery.create_identified(key, IMAGE, 'f')
                docker.assert_not_called()

    def test_duplicate_receipt_commit_is_uncertain_and_not_reused(self):
        self.recovery.reserve('second')
        with patch.object(self.recovery, '_docker', return_value=ID.encode()):
            self.recovery.create_identified('job', IMAGE, 'f')
            with self.assertRaises(sqlite3.IntegrityError):
                self.recovery.create_identified('second', IMAGE, 'f')
        self.assertEqual(self.recovery.created_identity('second')['state'], 'started')
        self.assertIsNone(self.recovery.created_identity('second')['container_id'])
        with patch.object(self.recovery, '_docker') as docker:
            with self.assertRaises(RecoveryError):
                self.recovery.create_identified('second', IMAGE, 'f')
            docker.assert_not_called()

    def test_concurrent_attempts_issue_at_most_one_create(self):
        def attempt(_):
            try:
                return self.recovery.create_identified('job', IMAGE, 'f')
            except RecoveryError:
                return None
        with patch.object(self.recovery, '_docker', return_value=ID.encode()) as docker:
            with ThreadPoolExecutor(max_workers=6) as pool:
                results = list(pool.map(attempt, range(6)))
        self.assertEqual(results.count(ID), 1)
        self.assertEqual(docker.call_count, 1)

    def test_reconcile_never_removes_receipt_id_mismatch(self):
        with patch.object(self.recovery, '_docker', return_value=ID.encode()):
            self.recovery.create_identified('job', IMAGE, 'f')
        with patch.object(self.recovery, '_docker', return_value=('c' * 64).encode()) as docker:
            with self.assertRaises(RecoveryError):
                self.recovery.reconcile('job')
            self.assertEqual(docker.call_count, 1)
        self.assertEqual(self.recovery.created_identity('job')['state'], 'created')

    def test_plan_slots_use_identified_create_and_preserve_uncertainty(self):
        slots = self.recovery.plan_batch('batch', ['candidate'], 'd' * 64)
        key = slots[0]['invocation']
        with patch.object(self.recovery, '_docker', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.recovery.create_identified(key, IMAGE, 'f')
        reopened = DockerRecovery(self.path, docker_executable=self.exe, docker_host=HOST)
        again = reopened.plan_batch('batch', ['candidate'], 'd' * 64)
        self.assertEqual(again[0]['invocation'], key)
        self.assertEqual(again[0]['state'], 'started')
        self.assertIsNone(reopened.created_identity(key)['container_id'])
        with patch.object(reopened, '_docker') as docker:
            with self.assertRaises(RecoveryError):
                reopened.create_identified(key, IMAGE, 'f')
            docker.assert_not_called()


if __name__ == '__main__':
    unittest.main()
