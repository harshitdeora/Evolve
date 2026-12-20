import io
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from sandbox.docker_runner import _HARNESS, _MAX_OUTPUT
from sandbox.recovery import DockerRecovery, RecoveryError

HOST = 'unix:///var/run/docker.sock'
IMAGE = 'python@sha256:' + 'a' * 64
ID = 'b' * 64


class StartTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = str(Path(self.temp.name) / 'recovery.db')
        self.exe = str(Path(self.temp.name) / 'docker')
        self.recovery = DockerRecovery(self.path, docker_executable=self.exe, docker_host=HOST)
        name = self.recovery.reserve('job')
        with patch.object(self.recovery, '_docker', return_value=ID.encode()):
            self.recovery.create_identified('job', IMAGE, 'f')
        with closing(sqlite3.connect(self.path)) as db:
            owner = db.execute('SELECT owner FROM docker_recovery WHERE invocation=?', ('job',)).fetchone()[0]
        self.details = {'Id': ID, 'Name': '/' + name,
                        'Config': {'Labels': {'org.evolve.recovery.owner': owner}, 'Image': IMAGE,
                                   'Entrypoint': ['python3'], 'Cmd': ['-I', '-B', '-c', _HARNESS],
                                   'User': '65534:65534', 'WorkingDir': '/tmp'},
                        'HostConfig': {'NetworkMode': 'none', 'ReadonlyRootfs': True, 'Privileged': False,
                                       'CapDrop': ['ALL'], 'CapAdd': None, 'Binds': None,
                                       'Devices': None, 'DeviceRequests': None,
                                       'Tmpfs': {'/tmp': 'rw,noexec,nosuid,nodev,size=16m'},
                                       'PidMode': '', 'IpcMode': 'private', 'CgroupnsMode': 'private',
                                       'Ulimits': [{'Name': 'nofile', 'Soft': 64, 'Hard': 64},
                                                   {'Name': 'core', 'Soft': 0, 'Hard': 0}],
                                       'SecurityOpt': ['no-new-privileges'], 'Memory': 268435456,
                                       'MemorySwap': 268435456, 'NanoCpus': 1000000000, 'PidsLimit': 64,
                                       'LogConfig': {'Type': 'none'}, 'AutoRemove': True},
                        'Mounts': [], 'State': {'Status': 'created', 'Running': False}}

    def inspect(self):
        return json.dumps([self.details]).encode()

    def test_success_fences_before_inspection_and_never_restarts(self):
        def inspect(command):
            self.assertEqual(command, ['inspect', ID])
            receipt = self.recovery.created_identity('job')
            self.assertEqual(receipt['state'], 'execution_started')
            with closing(sqlite3.connect(self.path)) as db:
                self.assertEqual(db.execute('SELECT container_id, length(request_hash) FROM docker_recovery_start_attempts').fetchone(),
                                 (ID, 64))
            return self.inspect()
        with patch.object(self.recovery, '_docker', side_effect=inspect), \
                patch.object(self.recovery, '_start_attached', return_value=b'{"results":[]}') as start:
            result = self.recovery.start_identified('job', 'hostile source as inert data', [1])
            self.assertEqual(start.call_count, 1)
        self.assertEqual(result, {'output': b'{"results":[]}', 'sampled': False, 'trusted': False,
                                  'verified': False, 'eligible': False})
        reopened = DockerRecovery(self.path, docker_executable=self.exe, docker_host=HOST)
        self.assertEqual(reopened.created_identity('job')['state'], 'executed')
        with patch.object(reopened, '_docker') as inspect, patch.object(reopened, '_start_attached') as start:
            with self.assertRaises(RecoveryError):
                reopened.start_identified('job', 'changed', [2])
            inspect.assert_not_called()
            start.assert_not_called()

    def test_interrupted_inspect_and_start_refuse_reexecution(self):
        for phase in ('inspect', 'start'):
            if phase == 'start':
                self.setUp()
            with patch.object(self.recovery, '_docker', side_effect=KeyboardInterrupt if phase == 'inspect' else None,
                              return_value=self.inspect()), \
                    patch.object(self.recovery, '_start_attached', side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):
                    self.recovery.start_identified('job', 'source', [1])
            self.assertEqual(self.recovery.created_identity('job')['state'], 'execution_started')
            with patch.object(self.recovery, '_docker') as inspect, patch.object(self.recovery, '_start_attached') as start:
                with self.assertRaises(RecoveryError):
                    self.recovery.start_identified('job', 'source', [1])
                inspect.assert_not_called()
                start.assert_not_called()

    def test_process_exit_after_start_fence_blocks_fresh_process_retry(self):
        script = '''
import os
import sys
from sandbox.recovery import DockerRecovery

recovery = DockerRecovery(sys.argv[1], docker_executable=sys.argv[2], docker_host=sys.argv[3])
def interrupted(command):
    os._exit(37)
recovery._docker = interrupted
recovery.start_identified('job', 'def f(x): return x', [1])
'''
        result = subprocess.run([sys.executable, '-c', script, self.path, self.exe, HOST],
                                capture_output=True, timeout=20, check=False)
        self.assertEqual(result.returncode, 37, result.stderr)
        reopened = DockerRecovery(self.path, docker_executable=self.exe, docker_host=HOST)
        self.assertEqual(reopened.created_identity('job')['state'], 'execution_started')
        with patch.object(reopened, '_docker') as inspect, patch.object(reopened, '_start_attached') as start:
            with self.assertRaises(RecoveryError):
                reopened.start_identified('job', 'def f(x): return x', [1])
            inspect.assert_not_called()
            start.assert_not_called()

    def test_process_exit_after_external_start_boundary_does_not_repeat(self):
        marker = str(Path(self.temp.name) / 'start-effect')
        script = '''
import os
import sys
from pathlib import Path
from sandbox.recovery import DockerRecovery

recovery = DockerRecovery(sys.argv[1], docker_executable=sys.argv[2], docker_host=sys.argv[3])
recovery._docker = lambda command: sys.argv[4].encode()
def interrupted(container_id, payload, timeout):
    Path(sys.argv[5]).write_text('invoked', encoding='utf-8')
    os._exit(38)
recovery._start_attached = interrupted
recovery.start_identified('job', 'def f(x): return x', [1])
'''
        result = subprocess.run([sys.executable, '-c', script, self.path, self.exe, HOST,
                                 self.inspect().decode(), marker], capture_output=True, timeout=20, check=False)
        self.assertEqual(result.returncode, 38, result.stderr)
        self.assertEqual(Path(marker).read_text(encoding='utf-8'), 'invoked')
        reopened = DockerRecovery(self.path, docker_executable=self.exe, docker_host=HOST)
        self.assertEqual(reopened.created_identity('job')['state'], 'execution_started')
        with patch.object(reopened, '_docker') as inspect, patch.object(reopened, '_start_attached') as start:
            with self.assertRaises(RecoveryError):
                reopened.start_identified('job', 'def f(x): return x', [1])
            inspect.assert_not_called()
            start.assert_not_called()

    def test_identity_and_constraint_mismatch_fails_closed(self):
        for section, field, replacement in [('Config', 'Image', 'other'), ('Config', 'User', 'root'),
                                             ('HostConfig', 'NetworkMode', 'host'), ('HostConfig', 'Memory', 0),
                                             ('HostConfig', 'Privileged', True), ('State', 'Running', True)]:
            with self.subTest(section=section, field=field):
                self.setUp()
                self.details[section][field] = replacement
                with patch.object(self.recovery, '_docker', return_value=self.inspect()), \
                        patch.object(self.recovery, '_start_attached') as start:
                    with self.assertRaises(RecoveryError):
                        self.recovery.start_identified('job', 'source', [1])
                    start.assert_not_called()
                self.assertEqual(self.recovery.created_identity('job')['state'], 'execution_started')

    def test_invalid_inputs_do_not_consume_reservation(self):
        cycle = []
        cycle.append(cycle)
        with patch.object(self.recovery, '_docker', side_effect=AssertionError('unexpected Docker')) as docker, \
                patch.object(self.recovery, '_start_attached', side_effect=AssertionError('unexpected start')) as start:
            for source, inputs, timeout in [('', [], 10), ('x' * 1048577, [1], 10), ('x', [float('nan')], 10),
                                            ('x', [cycle], 10), ('x', [1], True), ('x', [1], 61)]:
                with self.subTest(timeout=timeout), self.assertRaises(ValueError):
                    self.recovery.start_identified('job', source, inputs, timeout=timeout)
            docker.assert_not_called()
            start.assert_not_called()
        self.assertEqual(self.recovery.created_identity('job')['state'], 'created')

    def test_concurrent_attempts_allow_only_one_start(self):
        def attempt(_):
            try:
                self.recovery.start_identified('job', 'source', [1])
                return True
            except RecoveryError:
                return False
        with patch.object(self.recovery, '_docker', return_value=self.inspect()) as inspect, \
                patch.object(self.recovery, '_start_attached', return_value=b'{}') as start:
            with ThreadPoolExecutor(max_workers=5) as pool:
                results = list(pool.map(attempt, range(5)))
        self.assertEqual(results.count(True), 1)
        self.assertEqual(inspect.call_count, 1)
        self.assertEqual(start.call_count, 1)

    def test_stream_limits_and_fixed_cli_are_enforced(self):
        class Process:
            def __init__(self, output):
                self.stdin, self.stdout, self.stderr = io.BytesIO(), io.BytesIO(output), io.BytesIO()
                self.returncode = 0
            def poll(self):
                return self.returncode
        proc = Process(b'ok')
        def popen(command, **kwargs):
            self.assertEqual(command, [self.exe, 'start', '--attach', '--interactive', ID])
            self.assertEqual(kwargs['env']['DOCKER_HOST'], HOST)
            self.assertNotIn('DOCKER_CONTEXT', kwargs['env'])
            return proc
        with patch('sandbox.recovery.subprocess.Popen', side_effect=popen):
            self.assertEqual(self.recovery._start_attached(ID, b'{}', 2), b'ok')
        with patch('sandbox.recovery.subprocess.Popen', return_value=Process(b'x' * (_MAX_OUTPUT + 1))):
            with self.assertRaises(RecoveryError):
                self.recovery._start_attached(ID, b'{}', 2)

    def test_timeout_kills_cli_without_claiming_container_cleanup(self):
        class Running:
            def __init__(self):
                self.stdin, self.stdout, self.stderr = io.BytesIO(), io.BytesIO(), io.BytesIO()
                self.returncode = None
                self.killed = False
            def poll(self):
                return self.returncode
            def kill(self):
                self.killed = True
                self.returncode = -9
            def wait(self, timeout):
                return self.returncode
        proc = Running()
        with patch('sandbox.recovery.subprocess.Popen', return_value=proc):
            with self.assertRaises(RecoveryError):
                self.recovery._start_attached(ID, b'{}', 0.02)
        self.assertTrue(proc.killed)


if __name__ == '__main__':
    unittest.main()
