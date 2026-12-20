"""Process-kill integration test for the SQLite Store queue, not the application."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

# The trusted helper is this file, launched by absolute path in a fresh interpreter.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from database.store import Store


RUN = "run"
JOB = "job"
WORKER = "worker"  # Reuse the owner to exercise token fencing, not just owner fencing.
STAGES = (("prepare", {"value": 1}), ("measure", {"value": 2}))


def execute_missing_stages(store):
    for key, result in STAGES:
        if store.stage_result(RUN, key) is not None:
            continue
        # Test-only durable execution trace: it detects repeated execution even though
        # complete_stage itself discards duplicate writes. It is not an atomic side effect.
        with store.connection:
            store.connection.execute("INSERT INTO test_executions(stage_key) VALUES (?)", (key,))
        if not store.complete_stage(RUN, key, result):
            raise AssertionError("unexpected duplicate stage completion")
        if key == "prepare":
            return  # The first process pauses after this durable checkpoint.


def first_worker(path, marker):
    store = Store(path)
    store.create_run(RUN, "test-repository", "test-commit")
    with store.connection:
        store.connection.execute("CREATE TABLE test_executions (stage_key TEXT NOT NULL)")
    assert store.enqueue(RUN, JOB, {"input": "trusted fixture"})
    lease = store.claim(WORKER, 100, 10, 3)
    assert lease is not None
    execute_missing_stages(store)
    # Signal only after claim, trace and stage completion have all committed.
    marker.write_text(json.dumps({"token": lease["lease_token"]}), encoding="utf-8")
    while True:
        time.sleep(1)


def restarted_worker(path, old_token):
    store = Store(path)
    try:
        assert store.claim("contender", 109, 10, 3) is None
        lease = store.claim(WORKER, 110, 10, 3)
        assert lease is not None and lease["payload"] == {"input": "trusted fixture"}
        assert lease["lease_token"] != old_token
        assert not store.renew_job(RUN, JOB, WORKER, old_token, 111, 10)
        assert not store.finish_job(RUN, JOB, WORKER, old_token, 111, {"wrong": True})
        execute_missing_stages(store)
        assert store.finish_job(RUN, JOB, WORKER, lease["lease_token"], 111, {"ok": True})
        assert store.claim("contender", 200, 10, 3) is None
    finally:
        store.close()


class ProcessRecoveryTests(unittest.TestCase):
    def test_killed_worker_checkpoint_and_expired_lease_recovery(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.db"
            marker = Path(directory) / "ready.json"
            log_path = Path(directory) / "child.log"
            with log_path.open("w+", encoding="utf-8") as log:
                child = subprocess.Popen(
                    [sys.executable, str(Path(__file__).resolve()), "first", str(path), str(marker)],
                    stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                )
                try:
                    deadline = time.monotonic() + 20
                    while not marker.exists() and child.poll() is None and time.monotonic() < deadline:
                        time.sleep(0.02)
                    if not marker.exists():
                        log.flush()
                        log.seek(0)
                        self.fail(f"child did not reach checkpoint: {log.read()}")
                    # Wait for a complete marker, not merely file creation.
                    while True:
                        try:
                            old_token = json.loads(marker.read_text(encoding="utf-8"))["token"]
                            break
                        except (json.JSONDecodeError, KeyError):
                            if child.poll() is not None or time.monotonic() >= deadline:
                                self.fail("child did not publish its lease token")
                            time.sleep(0.02)
                    self.assertIsNone(child.poll(), "worker exited before it could be killed")
                    child.kill()
                    child.wait(timeout=10)
                    self.assertNotEqual(child.returncode, 0)
                finally:
                    if child.poll() is None:
                        child.kill()
                        child.wait(timeout=10)

            # Inspect persisted state after the abrupt death, before starting recovery.
            store = Store(path)
            try:
                self.assertEqual(store.stage_result(RUN, "prepare"), {"value": 1})
                self.assertIsNone(store.stage_result(RUN, "measure"))
                self.assertEqual(store.connection.execute(
                    "SELECT status, attempts, lease_owner, lease_until, lease_token FROM jobs"
                ).fetchone(), ("leased", 1, WORKER, 110, old_token))
            finally:
                store.close()

            recovered = subprocess.run(
                [sys.executable, str(Path(__file__).resolve()), "restart", str(path), old_token],
                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20,
            )
            self.assertEqual(recovered.returncode, 0, recovered.stdout + recovered.stderr)
            store = Store(path)
            try:
                self.assertEqual([store.stage_result(RUN, key) for key, _ in STAGES],
                                 [result for _, result in STAGES])
                self.assertEqual(store.connection.execute(
                    "SELECT stage_key, COUNT(*) FROM test_executions GROUP BY stage_key ORDER BY stage_key"
                ).fetchall(), [("measure", 1), ("prepare", 1)])
                events = store.connection.execute(
                    "SELECT details_json FROM events WHERE kind='stage_completed' ORDER BY id"
                ).fetchall()
                self.assertEqual([json.loads(row[0])["stage"] for row in events], ["prepare", "measure"])
                job = store.connection.execute(
                    "SELECT status, attempts, lease_owner, lease_until, lease_token, result_json FROM jobs"
                ).fetchone()
                self.assertEqual(job[:5], ("finished", 2, None, None, None))
                self.assertEqual(json.loads(job[5]), {"ok": True})
            finally:
                store.close()


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "first":
        first_worker(Path(sys.argv[2]), Path(sys.argv[3]))
    elif len(sys.argv) == 4 and sys.argv[1] == "restart":
        restarted_worker(Path(sys.argv[2]), sys.argv[3])
    else:
        unittest.main()
