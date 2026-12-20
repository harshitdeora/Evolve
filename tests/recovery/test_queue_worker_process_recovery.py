"""Abrupt-process recovery of QueueWorker with explicitly trusted test handlers."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from database.store import Store
from database.worker import QueueWorker

RUN = "worker-recovery-run"
JOB = "worker-recovery-job"
OWNER = "same-worker"


def first_process(path, marker):
    store = Store(path)
    store.create_run(RUN, "test-repository", "test-commit")
    with store.connection:
        store.connection.execute("CREATE TABLE test_worker_executions (stage_key TEXT NOT NULL)")
    assert store.enqueue(RUN, JOB, {"handler": "trusted"})

    def handler(payload, lease):
        assert payload == {"handler": "trusted"}
        with store.connection:
            store.connection.execute("INSERT INTO test_worker_executions VALUES ('prepare')")
        assert store.complete_stage(RUN, "prepare", {"value": 1})
        # Both the lease and checkpoint are committed before the parent may kill us.
        marker.write_text(json.dumps({"token": lease.token}), encoding="utf-8")
        while True:
            time.sleep(1)

    QueueWorker(store, OWNER, {"trusted": handler}, 10, 3, clock=lambda: 100).run(1)
    raise AssertionError("handler unexpectedly returned")


def recovery_process(path, old_token):
    store = Store(path)
    try:
        def handler(payload, lease):
            assert payload == {"handler": "trusted"}
            assert lease.token != old_token
            assert not store.renew_job(RUN, JOB, OWNER, old_token, 110, 10)
            assert not store.finish_job(RUN, JOB, OWNER, old_token, 110, {"wrong": True})
            for key, result in (("prepare", {"value": 1}), ("measure", {"value": 2})):
                if store.stage_result(RUN, key) is not None:
                    continue
                with store.connection:
                    store.connection.execute("INSERT INTO test_worker_executions VALUES (?)", (key,))
                assert store.complete_stage(RUN, key, result)
            return {"ok": True}

        early = QueueWorker(store, OWNER, {"trusted": handler}, 10, 3, clock=lambda: 109)
        assert early.run(1) == []
        worker = QueueWorker(store, OWNER, {"trusted": handler}, 10, 3, clock=lambda: 110)
        outcomes = worker.run(1)
        assert [(outcome.run_id, outcome.key, outcome.status) for outcome in outcomes] == [
            (RUN, JOB, "finished")
        ]
        assert worker.run(1) == []
    finally:
        store.close()


class QueueWorkerProcessRecoveryTests(unittest.TestCase):
    def test_killed_handler_reconciles_checkpoint_after_lease_expiry(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "queue.db"
            marker = Path(directory) / "ready.json"
            log_path = Path(directory) / "child.log"
            with log_path.open("w+", encoding="utf-8") as log:
                child = subprocess.Popen(
                    [sys.executable, str(Path(__file__).resolve()), "first", str(path), str(marker)],
                    stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                )
                try:
                    deadline = time.monotonic() + 20
                    old_token = None
                    while time.monotonic() < deadline and child.poll() is None:
                        if marker.exists():
                            try:
                                old_token = json.loads(marker.read_text(encoding="utf-8"))["token"]
                                break
                            except (json.JSONDecodeError, KeyError):
                                pass
                        time.sleep(0.02)
                    if old_token is None:
                        log.flush()
                        log.seek(0)
                        self.fail(f"worker did not publish committed checkpoint: {log.read()}")
                    self.assertIsNone(child.poll(), "handler exited before termination")
                    child.kill()
                    child.wait(timeout=10)
                    self.assertNotEqual(child.returncode, 0)
                finally:
                    if child.poll() is None:
                        child.kill()
                        child.wait(timeout=10)

            store = Store(path)
            try:
                self.assertEqual(store.stage_result(RUN, "prepare"), {"value": 1})
                self.assertIsNone(store.stage_result(RUN, "measure"))
                self.assertEqual(store.connection.execute(
                    "SELECT status, attempts, lease_owner, lease_until, lease_token FROM jobs "
                    "WHERE run_id=? AND job_key=?", (RUN, JOB)
                ).fetchone(), ("leased", 1, OWNER, 110, old_token))
            finally:
                store.close()

            recovered = subprocess.run(
                [sys.executable, str(Path(__file__).resolve()), "recovery", str(path), old_token],
                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20,
            )
            self.assertEqual(recovered.returncode, 0, recovered.stdout + recovered.stderr)
            store = Store(path)
            try:
                self.assertEqual(store.stage_result(RUN, "prepare"), {"value": 1})
                self.assertEqual(store.stage_result(RUN, "measure"), {"value": 2})
                self.assertEqual(store.connection.execute(
                    "SELECT stage_key, COUNT(*) FROM test_worker_executions "
                    "GROUP BY stage_key ORDER BY stage_key"
                ).fetchall(), [("measure", 1), ("prepare", 1)])
                events = store.connection.execute(
                    "SELECT details_json FROM events WHERE run_id=? AND kind='stage_completed' ORDER BY id",
                    (RUN,),
                ).fetchall()
                self.assertEqual([json.loads(row[0])["stage"] for row in events], ["prepare", "measure"])
                job = store.connection.execute(
                    "SELECT status, attempts, lease_owner, lease_until, lease_token, result_json "
                    "FROM jobs WHERE run_id=? AND job_key=?", (RUN, JOB)
                ).fetchone()
                self.assertEqual(job[:5], ("finished", 2, None, None, None))
                self.assertEqual(json.loads(job[5]), {"ok": True})
            finally:
                store.close()


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "first":
        first_process(Path(sys.argv[2]), Path(sys.argv[3]))
    elif len(sys.argv) == 4 and sys.argv[1] == "recovery":
        recovery_process(Path(sys.argv[2]), sys.argv[3])
    else:
        unittest.main()
