import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from sandbox.recovery import DockerRecovery, RecoveryError

HOST = 'unix:///var/run/docker.sock'
BINDING = 'a' * 64
IMAGE = 'python@sha256:' + 'b' * 64


class BatchPlanTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.database = str(Path(self.temp.name) / 'recovery.db')
        self.executable = str(Path(self.temp.name) / 'docker')
        self.recovery = DockerRecovery(self.database, docker_executable=self.executable, docker_host=HOST)

    def plan(self, batch='run', candidates=None, binding=BINDING):
        return self.recovery.plan_batch(batch, ['one', 'two'] if candidates is None else candidates, binding)

    def test_atomic_mapping_replays_states_and_refuses_uncertain_retry(self):
        with patch.object(self.recovery, '_docker', side_effect=TimeoutError):
            slots = self.plan()
            self.assertEqual([(s['candidate'], s['phase']) for s in slots],
                             [('one', 'baseline'), ('one', 'candidate'),
                              ('two', 'baseline'), ('two', 'candidate')])
            with self.assertRaises(TimeoutError):
                self.recovery.create(slots[0]['invocation'], IMAGE, 'f')
        reopened = DockerRecovery(self.database, docker_executable=self.executable, docker_host=HOST)
        again = reopened.plan_batch('run', ['one', 'two'], BINDING)
        self.assertEqual([s['invocation'] for s in again], [s['invocation'] for s in slots])
        self.assertEqual([s['name'] for s in again], [s['name'] for s in slots])
        self.assertEqual([s['state'] for s in again], ['started', 'reserved', 'reserved', 'reserved'])
        with patch.object(reopened, '_docker') as docker:
            with self.assertRaises(RecoveryError):
                reopened.create(again[0]['invocation'], IMAGE, 'f')
            docker.assert_not_called()
        reopened.reconcile(again[1]['invocation'])  # reserved: no Docker was launched
        self.assertEqual(reopened.plan_batch('run', ['one', 'two'], BINDING)[1]['state'], 'closed')

    def test_conflicts_and_bounds_do_not_change_existing_plan(self):
        slots = self.plan()
        for candidates, binding in [(['two', 'one'], BINDING), (['one'], BINDING), (['one', 'two'], 'c' * 64)]:
            with self.subTest(candidates=candidates, binding=binding), self.assertRaises(RecoveryError):
                self.plan(candidates=candidates, binding=binding)
        for batch, candidates, binding in [('', ['a'], BINDING), ('x', [], BINDING), ('x', ['a'] * 2, BINDING),
                                           ('x', ['a'] * 5, BINDING), ('x', ['a/b'], BINDING),
                                           ('x', ['a'], 'not-a-digest')]:
            with self.subTest(batch=batch, candidates=candidates), self.assertRaises(ValueError):
                self.recovery.plan_batch(batch, candidates, binding)
        self.assertEqual(self.plan(), slots)

    def test_interruption_mid_transaction_rolls_back_all_slots(self):
        import sandbox.recovery as module
        original = module.uuid.uuid4
        count = 0
        def interrupted():
            nonlocal count
            count += 1
            if count == 5:
                raise KeyboardInterrupt()
            return original()
        with patch.object(module.uuid, 'uuid4', side_effect=interrupted):
            with self.assertRaises(KeyboardInterrupt):
                self.plan()
        with closing(sqlite3.connect(self.database)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM docker_recovery').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT count(*) FROM docker_recovery_batch_plans').fetchone()[0], 0)
        self.assertEqual(len(self.plan()), 4)

    def test_concurrent_identical_plans_share_one_mapping(self):
        def reserve(_):
            instance = DockerRecovery(self.database, docker_executable=self.executable, docker_host=HOST)
            return instance.plan_batch('run', ['one', 'two'], BINDING)
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(reserve, range(12)))
        self.assertTrue(all(result == results[0] for result in results))
        with closing(sqlite3.connect(self.database)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM docker_recovery').fetchone()[0], 4)

    def test_fresh_process_recovers_committed_plan_after_forced_exit(self):
        script = ('import json,os,sys; from sandbox.recovery import DockerRecovery; '
                  'r=DockerRecovery(sys.argv[1],docker_executable=sys.argv[2],docker_host=sys.argv[3]); '
                  'print(json.dumps(r.plan_batch("run",["one","two"],"a"*64)),flush=True); os._exit(23)')
        process = subprocess.run([sys.executable, '-c', script, self.database, self.executable, HOST],
                                 capture_output=True, text=True, timeout=20, check=False)
        self.assertEqual(process.returncode, 23, process.stderr)
        self.assertEqual(json.loads(process.stdout), self.plan())


if __name__ == '__main__':
    unittest.main()
