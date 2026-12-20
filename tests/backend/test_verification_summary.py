from contextlib import closing
import difflib
import hashlib
import http.client
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

from backend.server import LocalServer
from database.store import Store
from mutations.strategies import Candidate
import pipeline
from verification import equivalence


class VerificationSummaryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / 'state.db'
        self.store = Store(self.path)
        self.server = LocalServer(self.path, 'http://localhost:3000', 0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.store.close()
        self.temp.cleanup()

    def request(self, path='/runs/run/verification-summary', method='GET', headers=None):
        connection = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=3)
        try:
            connection.request(method, path, headers=headers or {})
            response = connection.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            connection.close()

    def test_real_pipeline_checkpoint_is_projected_without_evidence_text(self):
        baseline, mutated = 'def f(x):\n    return x + 0\n', 'def f(x):\n    return x\n'
        diff = ''.join(difflib.unified_diff(baseline.splitlines(keepends=True),
                                            mutated.splitlines(keepends=True)))
        candidate = Candidate(mutated, 'secret-strategy', diff, hashlib.sha256(mutated.encode()).hexdigest())
        with patch('pipeline.experiment.generate_candidates', return_value=[candidate]):
            prepared = pipeline.prepare(self.store, 'run', 'secret-repository', 'secret-commit',
                                        {'secret-path.py': baseline})
        with patch.object(equivalence, 'z3', None):
            pipeline.verify_expression(self.store, 'run', prepared['candidates'][0]['id'], 'f', {'x': (-3, 3)})
        status, headers, raw = self.request()
        self.assertEqual(status, 200)
        self.assertEqual(headers['Cache-Control'], 'no-store')
        summary = json.loads(raw)
        self.assertEqual(summary['recorded'], 1)
        self.assertEqual(summary['outcomes']['unavailable'], 1)
        self.assertEqual(sum(summary['outcomes'].values()), 1)
        self.assertEqual(summary['unrecognized'], 0)
        self.assertFalse(summary['truncated'])
        for secret in (b'secret', b'def f', b'reason', b'candidate_id'):
            self.assertNotIn(secret, raw)

    def test_all_allowlisted_statuses_and_empty_run(self):
        self.store.create_run('run', 'secret', 'secret')
        self.assertEqual(json.loads(self.request()[2])['recorded'], 0)
        statuses = ('equivalent', 'counterexample', 'unsupported', 'timeout', 'unknown', 'unavailable')
        for i, name in enumerate(statuses):
            self.store.complete_stage('run', 'pipeline.verification.' + f'{i:064x}' + '.complete', {
                'status': name, 'verified': False, 'eligible': False, 'assumptions': {},
                'reason': 'secret-reason', 'counterexample': {'secret': 'witness'} if name == 'counterexample' else None,
            })
        status, _, raw = self.request()
        self.assertEqual(status, 200)
        data = json.loads(raw)
        self.assertEqual(data['outcomes'], dict.fromkeys(statuses, 1))
        self.assertEqual(data['recorded'], 6)
        self.assertEqual(data['unrecognized'], 0)
        self.assertNotIn(b'secret', raw)

    def test_allowlist_invalid_payloads_run_isolation_and_bounds(self):
        self.store.create_run('run', 'secret', 'secret')
        self.store.create_run('other', 'secret', 'secret')
        valid = {'status': 'equivalent', 'verified': False, 'eligible': False,
                 'assumptions': {'source': 'secret-source'}, 'reason': 'secret-reason', 'counterexample': None}
        def add(run, key, value):
            self.store.complete_stage(run, key, value)
        prefix = 'pipeline.verification.'
        for i in range(102):
            add('run', prefix + f'{i:064x}' + '.complete', valid)
        add('other', prefix + 'f' * 64 + '.complete', valid)
        add('run', prefix + 'g' * 64 + '.complete', valid)
        add('run', prefix + 'a' * 64 + '.input', valid)
        with self.store.connection:
            self.store.connection.execute('UPDATE stages SET result_json=? WHERE run_id=? AND stage_key=?',
                                          ('not json secret', 'run', prefix + f'{0:064x}' + '.complete'))
            self.store.connection.execute('UPDATE stages SET result_json=? WHERE run_id=? AND stage_key=?',
                                          ('x' * 65537, 'run', prefix + f'{1:064x}' + '.complete'))
            self.store.connection.execute('UPDATE stages SET result_json=? WHERE run_id=? AND stage_key=?',
                                          (json.dumps({**valid, 'status': 'secret-status'}), 'run', prefix + f'{2:064x}' + '.complete'))
            self.store.connection.execute('UPDATE stages SET result_json=? WHERE run_id=? AND stage_key=?',
                                          (json.dumps({**valid, 'verified': True}), 'run', prefix + f'{3:064x}' + '.complete'))
        status, _, raw = self.request()
        self.assertEqual(status, 200)
        data = json.loads(raw)
        self.assertEqual(data['recorded'], 100)
        self.assertEqual(data['outcomes']['equivalent'], 96)
        self.assertEqual(data['unrecognized'], 4)
        self.assertTrue(data['truncated'])
        self.assertNotIn(b'secret', raw)
        self.assertEqual(json.loads(self.request('/runs/other/verification-summary')[2])['recorded'], 1)
        self.assertEqual(self.request('/runs/missing/verification-summary')[0], 404)
        for headers, expected in (({'Origin': 'http://evil.test'}, 403), ({'Host': 'evil.test'}, 400)):
            self.assertEqual(self.request(headers=headers)[0], expected)
        self.assertEqual(self.request(method='POST')[0], 405)
        with closing(sqlite3.connect(self.path)) as connection:
            connection.execute('DROP TABLE stages')
        self.assertEqual(self.request()[0], 503)


if __name__ == '__main__':
    unittest.main()
