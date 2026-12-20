import json
import tempfile
import unittest
from pathlib import Path

from database.store import Store
from database.worker import QueueWorker


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / "state.db"
        self.store = Store(self.path)
        self.store.create_run("r", "repo", "commit")
        self.now = 100

    def tearDown(self):
        self.store.close()
        self.directory.cleanup()

    def worker(self, handlers, attempts=2, owner="worker"):
        return QueueWorker(self.store, owner, handlers, 10, attempts, lambda: self.now)

    def row(self, key):
        return self.store.connection.execute(
            "SELECT status, attempts, result_json FROM jobs WHERE job_key=?", (key,)
        ).fetchone()

    def test_bounded_dispatch_and_persisted_completion(self):
        for key in ("a", "b", "c"):
            self.store.enqueue("r", key, {"handler": "double", "value": 3})
        worker = self.worker({"double": lambda payload, lease: {"value": payload["value"] * 2}})
        self.assertEqual([o.key for o in worker.run(2)], ["a", "b"])
        self.assertEqual(self.row("c")[:2], ("pending", 0))
        self.assertEqual(json.loads(self.row("a")[2]), {"value": 6})
        self.store.close()
        self.store = Store(self.path)
        self.assertEqual(self.row("a")[:2], ("finished", 1))
        self.assertEqual([o.key for o in self.worker({"double": lambda p, l: {}}).run(5)], ["c"])
        self.assertEqual(self.worker({}).run(5), [])

    def test_unknown_and_malformed_payloads_never_invoke_handlers_and_exhaust(self):
        called = []
        for key, payload in (("bad", {}), ("unknown", {"handler": "os.system"}),
                             ("nonstring", {"handler": []})):
            self.store.enqueue("r", key, payload)
        worker = self.worker({"safe": lambda p, l: called.append(p)})
        self.assertEqual([o.status for o in worker.run(10)], ["rejected"] * 3)
        self.assertEqual(called, [])
        self.now += 10
        self.assertEqual([o.status for o in worker.run(10)], ["rejected"] * 3)
        self.now += 10
        self.assertEqual(worker.run(10), [])
        self.assertEqual(self.row("bad")[:2], ("failed", 2))

    def test_exception_and_invalid_result_retry_after_expiry(self):
        self.store.enqueue("r", "error", {"handler": "error"})
        self.store.enqueue("r", "invalid", {"handler": "invalid"})
        def fail(payload, lease):
            raise RuntimeError("private details")
        worker = self.worker({"error": fail, "invalid": lambda p, l: {"x": float("nan")}})
        self.assertEqual([o.status for o in worker.run(5)], ["handler_error", "invalid_result"])
        self.assertEqual(worker.run(5), [])
        self.now += 10
        self.assertEqual([o.status for o in worker.run(5)], ["handler_error", "invalid_result"])
        self.now += 10
        self.assertEqual(worker.run(5), [])
        self.assertEqual(self.row("error")[:2], ("failed", 2))

    def test_renewal_and_expiry_fence_completion(self):
        self.store.enqueue("r", "renewed", {"handler": "renew"})
        def renew(payload, lease):
            self.now += 9
            self.assertTrue(lease.renew())
            self.now += 2
            return {"ok": True}
        self.assertEqual(self.worker({"renew": renew}).run(1)[0].status, "finished")
        self.store.enqueue("r", "expired", {"handler": "slow"})
        def slow(payload, lease):
            self.now += 10
            self.assertFalse(lease.renew())
            return {"ok": True}
        self.assertEqual(self.worker({"slow": slow}).run(1)[0].status, "lease_lost")
        self.assertEqual(self.row("expired")[:2], ("leased", 1))
        self.assertEqual(self.worker({"slow": lambda p, l: {"retry": True}}).run(1)[0].status,
                         "finished")

    def test_reclaimed_job_fences_stale_handler(self):
        self.store.enqueue("r", "a", {"handler": "work"})
        other = Store(self.path)
        try:
            def work(payload, lease):
                self.now += 10
                replacement = other.claim("other", self.now, 10, 2)
                self.assertIsNotNone(replacement)
                self.assertFalse(lease.renew())
                self.assertTrue(other.finish_job("r", "a", "other", replacement["lease_token"],
                                                 self.now, {"winner": "other"}))
                return {"winner": "stale"}
            self.assertEqual(self.worker({"work": work}).run(1)[0].status, "lease_lost")
            self.assertEqual(json.loads(self.row("a")[2]), {"winner": "other"})
        finally:
            other.close()

    def test_cancellation_during_handler_fences_completion(self):
        self.store.enqueue("r", "a", {"handler": "cancel"})
        def cancel(payload, lease):
            self.assertTrue(self.store.cancel_job(lease.run_id, lease.key))
            return {}
        self.assertEqual(self.worker({"cancel": cancel}).run(1)[0].status, "lease_lost")
        self.assertEqual(self.row("a")[0], "cancelled")

    def test_validation_and_registry_snapshot(self):
        registry = {"safe": lambda p, l: {}}
        worker = self.worker(registry)
        registry["new"] = lambda p, l: {}
        self.store.enqueue("r", "a", {"handler": "new"})
        self.assertEqual(worker.run(1)[0].status, "rejected")
        for value in (0, -1, True, 1.5):
            with self.assertRaises(ValueError):
                worker.run(value)
        for duration in (0, -1, True, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                QueueWorker(self.store, "worker", {}, duration, 1)
        with self.assertRaises(ValueError):
            QueueWorker(self.store, "worker", {"x": "not callable"}, 1, 1)


if __name__ == "__main__":
    unittest.main()
