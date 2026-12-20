"""Exercise the proposed journal with a mocked runner; the real bridge stays disabled."""
import contextlib
import importlib.util
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


BRIDGE = Path(__file__).resolve().parents[2] / 'apps/orchestrator/src/sample_batch_bridge.py'


class SampleBridgeFenceTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        database = str(Path(self.directory.name) / 'pipeline.sqlite')
        self.request = {
            'runId': 'run', 'database': database, 'journal': database,
            'python': sys.executable, 'dockerExecutable': sys.executable,
            'dockerHost': 'npipe:////./pipe/dockerDesktopLinuxEngine',
            'image': 'python@sha256:' + 'a' * 64,
            'input': {'repository': 'repo', 'baselineCommit': 'commit',
                      'sources': {'a.py': 'def f(x):\n    return x + (0 + 2)\n'},
                      'function': 'f', 'maxCandidates': 1,
                      'cases': [{'id': 'one', 'input': 1, 'expected': 3,
                                 'evidence': 'independent fixture'}]},
        }
        spec = importlib.util.spec_from_file_location('sample_bridge_under_test', BRIDGE)
        self.bridge = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.bridge)
        # Override only inside tests; run_batch and DockerRunner are always mocked.
        self.bridge._RECOVERY_BOUNDARY_READY = True

    def invoke(self, request):
        body = json.dumps(request).encode('utf-8')
        stdin = io.TextIOWrapper(io.BytesIO(body), encoding='utf-8')
        output = io.StringIO()
        with stdin, patch('sys.stdin', stdin), contextlib.redirect_stdout(output):
            self.bridge.main()
        return json.loads(output.getvalue())

    def test_completed_batch_replays_and_rejects_changed_input(self):
        result = {'results': [{'status': 'sampled_match'}], 'sampled': True}
        with patch('pipeline.run_batch', return_value=result) as batch, patch('sandbox.DockerRunner'):
            first = self.invoke(self.request)
            self.assertEqual(self.invoke(self.request), first)
            self.assertEqual(batch.call_count, 1)
            self.assertEqual(first['statuses'], ['sampled_match'])
            self.assertFalse(first['trusted'] or first['verified'] or first['eligible'])
            changed = dict(self.request, image='python@sha256:' + 'b' * 64)
            with self.assertRaises(RuntimeError):
                self.invoke(changed)
            self.assertEqual(batch.call_count, 1)

    def test_concurrent_processes_cannot_execute_same_batch_twice(self):
        marker = str(Path(self.directory.name) / 'calls')
        script = '''
import importlib.util
import sys
import time
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('bridge_under_test', sys.argv[1])
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)
bridge._RECOVERY_BOUNDARY_READY = True

def batch(*args, **kwargs):
    with open(sys.argv[2], 'a', encoding='utf-8') as output:
        output.write('called\\n')
    time.sleep(1)
    return {'results': [], 'sampled': False}

with patch('pipeline.run_batch', side_effect=batch), patch('sandbox.DockerRunner'):
    bridge.main()
'''
        processes = []
        try:
            for _ in range(2):
                process = subprocess.Popen([sys.executable, '-I', '-c', script, str(BRIDGE), marker],
                                           stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                           stderr=subprocess.PIPE, text=True)
                processes.append(process)
            for process in processes:
                process.stdin.write(json.dumps(self.request))
                process.stdin.close()
                process.stdin = None
            results = [process.communicate(timeout=15) for process in processes]
            self.assertIn(0, [process.returncode for process in processes], results)
            self.assertEqual(Path(marker).read_text(encoding='utf-8').splitlines(), ['called'])
        finally:
            for process in processes:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=5)

    def test_process_exit_after_fence_blocks_fresh_process_retry(self):
        script = '''
import importlib.util
import os
import sys
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('bridge_under_test', sys.argv[1])
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)
bridge._RECOVERY_BOUNDARY_READY = True

def stop(*args, **kwargs):
    os._exit(73 if sys.argv[2] == 'crash' else 74)

with patch('pipeline.run_batch', side_effect=stop), patch('sandbox.DockerRunner'):
    bridge.main()
'''
        def run(mode):
            return subprocess.run([sys.executable, '-I', '-c', script, str(BRIDGE), mode],
                                  input=json.dumps(self.request), text=True,
                                  capture_output=True, timeout=15)
        self.assertEqual(run('crash').returncode, 73)
        retry = run('retry')
        self.assertNotEqual(retry.returncode, 0)
        self.assertNotEqual(retry.returncode, 74, 'uncertain execution must not run again')
        self.assertIn('conflicting or uncertain batch', retry.stderr)

    def test_interrupted_batch_is_not_automatically_reexecuted(self):
        with patch('pipeline.run_batch', side_effect=RuntimeError('uncertain')) as batch, patch('sandbox.DockerRunner'):
            with self.assertRaises(RuntimeError):
                self.invoke(self.request)
            with self.assertRaises(RuntimeError):
                self.invoke(self.request)
            self.assertEqual(batch.call_count, 1)
