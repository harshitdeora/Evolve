"""Opt-in live GitHub + Omega + Docker test using its own DB and process."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[2]


@unittest.skipUnless(os.getenv('EVOLVE_TEST_LAB') == '1', 'Requires Docker, Node and GitHub')
class WebsiteRecovery(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            self.port = sock.getsockname()[1]
        self.db = str(Path(directory.name) / 'lab.sqlite')
        self.launch()

    def launch(self):
        env = dict(os.environ, EVOLVE_PYTHON=sys.executable,
                   EVOLVE_LAB_DB=self.db, EVOLVE_LAB_PORT=str(self.port))
        env.pop('GITHUB_TOKEN', None)
        self.worker = subprocess.Popen(['node', 'apps/orchestrator/src/lab.js'], cwd=ROOT, env=env)
        self.addCleanup(self.worker.wait, timeout=10)
        self.addCleanup(self.worker.kill)
        for _ in range(150):
            self.assertIsNone(self.worker.poll())
            try:
                self.api('history')
                return
            except URLError:
                time.sleep(.1)
        self.fail('Worker unavailable')

    def api(self, action, origin='http://127.0.0.1:3000', **body):
        request = Request(f'http://127.0.0.1:{self.port}/{action}', json.dumps(body).encode(),
                          {'Content-Type': 'application/json', 'Origin': origin})
        with urlopen(request, timeout=40) as response:
            return json.load(response)

    def until(self, job, ready):
        for _ in range(900):
            result = self.api('read', **job)
            self.assertNotEqual(result['status'], 'failed', result['events'])
            if ready(result):
                return result
            time.sleep(.1)
        self.fail('Run timed out')

    def test_restart_during_second_stage(self):
        with self.assertRaises(HTTPError) as denied:
            self.api('history', origin='http://example.org')
        denied.exception.close()
        self.assertEqual(denied.exception.code, 403)
        snap = self.api('connect', url='https://github.com/harshitdeora/Evolve', branch='main')
        target = dict(key=snap['key'], path='demo-repositories/catalog/catalog.py')
        self.assertEqual(self.api('scan', **target)['name'], 'ordered_unique')
        opts = dict(**target, objective='speed', authorized=True, samples=5, generations=2)
        job = self.api('start', **opts)
        before = self.until(job, lambda r: r['done'] == 1 and r['pending'])
        self.worker.kill()
        self.worker.wait(timeout=10)
        self.launch()
        self.assertEqual(self.api('start', **opts), job)
        after = self.until(job, lambda r: r['status'] == 'finished')
        self.assertEqual(before['snapshotSha256'], after['snapshotSha256'])
        self.assertRegex(after['snapshotSha256'], r'^[a-f0-9]{64}$')
        self.assertEqual(before['rows'][0], after['rows'][0])
        self.assertEqual(len(after['rows']), 5)
        self.assertIn('failure', after['rows'][3])
        self.assertNotIn(3, after['front'])
        self.assertNotIn('source', after)
        self.assertEqual(len(self.api('history')), 1)
        self.assertTrue(any(e['message'].startswith('Recovered') for e in after['events']))
