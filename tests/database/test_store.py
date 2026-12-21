import sqlite3
import tempfile
import unittest
from pathlib import Path

from database.store import Store


class StoreTests(unittest.TestCase):
    def test_database_path_is_literal(self):
        for path in ("file:test?mode=memory", "FILE::memory:", "", "bad\0db"):
            with self.assertRaises(ValueError):
                Store(path)
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(sqlite3.OperationalError):
                Store(directory)
            path = Path(directory) / "test #1 %23.db"
            Store(path).close()
            self.assertTrue(path.is_file())
        Store(":memory:").close()

    def test_checkpoint_survives_restart_and_duplicate_completion(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.db"
            store = Store(path)
            store.create_run("r1", "repo", "abc")
            self.assertTrue(store.complete_stage("r1", "g1:measure", {"samples": [1, 2]}))
            store.close()
            store = Store(path)
            self.assertFalse(store.complete_stage("r1", "g1:measure", {"samples": [99]}))
            self.assertEqual(store.stage_result("r1", "g1:measure"), {"samples": [1, 2]})
            self.assertEqual(store.connection.execute("SELECT COUNT(*) FROM events").fetchone()[0], 1)
            store.close()

    def test_lineage_requires_existing_earlier_parents_and_is_atomic(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory) / "state.db")
            store.create_run("r", "repo", "commit")
            store.create_run("other", "repo", "commit")
            digest = "a" * 64
            store.record_variant("r", "base", 0, "baseline", digest, "", [])
            store.record_variant("r", "a", 1, "algorithm", digest, "patch a", ["base"])
            store.record_variant("r", "b", 1, "cache", digest, "patch b", ["base"])
            store.record_variant("r", "ab", 2, "crossover", digest, "patch ab", ["a", "b"])
            self.assertEqual(store.connection.execute(
                "SELECT parent_id FROM variant_parents WHERE child_id='ab' ORDER BY parent_id"
            ).fetchall(), [("a",), ("b",)])
            for run, parents in (("r", ["missing"]), ("other", ["a"]), ("r", ["a", "a"])):
                with self.assertRaises(ValueError):
                    store.record_variant(run, "invalid", 2, "x", digest, "", parents)
            self.assertEqual(store.connection.execute(
                "SELECT COUNT(*) FROM variants WHERE id='invalid'"
            ).fetchone()[0], 0)
            store.close()

    def test_migrates_existing_job_table(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.db"
            connection = sqlite3.connect(path)
            connection.execute("CREATE TABLE jobs (run_id TEXT, job_key TEXT, payload_json TEXT, "
                               "status TEXT, attempts INTEGER, lease_owner TEXT, lease_until REAL, "
                               "result_json TEXT, PRIMARY KEY(run_id, job_key))")
            connection.commit()
            connection.close()
            store = Store(path)
            self.assertIn("lease_token", [row[1] for row in store.connection.execute("PRAGMA table_info(jobs)")])
            self.assertEqual(store.connection.execute("SELECT COUNT(*) FROM schema_migrations WHERE version=2").fetchone()[0], 1)
            store.close()

    def test_queue_recovers_expired_lease_and_fences_old_worker(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.db"
            first = Store(path)
            first.create_run("r", "repo", "commit")
            self.assertTrue(first.enqueue("r", "job", {"n": 1}))
            self.assertFalse(first.enqueue("r", "job", {"n": 9}))
            original = first.claim("worker-a", 100, 10, 3)
            self.assertEqual(original["payload"], {"n": 1})
            first.close()
            second = Store(path)
            self.assertIsNone(second.claim("worker-a", 109, 10, 3))
            retried = second.claim("worker-a", 110, 10, 3)
            self.assertEqual(retried["key"], "job")
            self.assertNotEqual(original["lease_token"], retried["lease_token"])
            self.assertFalse(second.finish_job("r", "job", "worker-a", original["lease_token"], 111, {}))
            self.assertTrue(second.finish_job("r", "job", "worker-a", retried["lease_token"], 111, {"ok": True}))
            self.assertIsNone(second.claim("worker-c", 200, 10, 3))
            second.close()

    def test_renew_cancel_and_exhausted_attempts(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory) / "state.db")
            store.create_run("r", "repo", "commit")
            store.enqueue("r", "a", {})
            attempt = store.claim("worker", 0, 10, 1)
            token = attempt["lease_token"]
            self.assertTrue(store.renew_job("r", "a", "worker", token, 9, 10))
            self.assertIsNone(store.claim("other", 10, 10, 1))
            self.assertFalse(store.renew_job("r", "a", "worker", "stale", 11, 10))
            self.assertIsNone(store.claim("other", 19, 10, 1))
            self.assertEqual(store.connection.execute("SELECT status FROM jobs WHERE job_key='a'").fetchone()[0], "failed")
            store.enqueue("r", "b", {})
            attempt = store.claim("worker", 20, 10, 1)
            self.assertTrue(store.cancel_job("r", "b"))
            self.assertFalse(store.finish_job("r", "b", "worker", attempt["lease_token"], 21, {}))
            self.assertFalse(store.cancel_job("r", "b"))
            store.close()

    def test_remember_once_preserves_first_value_and_existing_upsert(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory) / "state.db")
            try:
                self.assertEqual(store.remember_once("repo", "strategy", "key", {"n": 1}), (True, {"n": 1}))
                self.assertEqual(store.remember_once("repo", "strategy", "key", {"n": 2}), (False, {"n": 1}))
                store.remember("repo", "strategy", "key", {"n": 3})
                self.assertEqual(store.remember_once("repo", "strategy", "key", {"n": 4}), (False, {"n": 3}))
                with self.assertRaises(sqlite3.IntegrityError):
                    store.remember_once("repo", "invalid", "key", {})
            finally:
                store.close()

    def test_memories_are_scoped_and_persistent(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.db"
            store = Store(path)
            store.remember("repo", "immune", "case1", {"input": [1, 2]})
            store.close()
            store = Store(path)
            self.assertEqual(store.recall("repo", "immune"), [{"input": [1, 2]}])
            self.assertEqual(store.recall("other", "immune"), [])
            with self.assertRaises(sqlite3.IntegrityError):
                store.remember("repo", "unknown", "x", {})
            store.close()


if __name__ == "__main__":
    unittest.main()
