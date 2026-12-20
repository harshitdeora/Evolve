import argparse
from contextlib import closing
import http.client
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from urllib.parse import quote
from unittest.mock import patch

from backend.server import LocalServer, read_memory_summary, read_report, validate_origin
from database.store import Store


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "state.db"
        store = Store(self.path)
        store.create_run("run/one", "https://user:secret@example.test/repo", "secret-commit")
        store.complete_stage("run/one", "secret-stage", {"token": "secret-payload"})
        store.remember("repo", "immune", "fingerprint", {"token": "secret-memory"})
        store.close()
        self.server = LocalServer(self.path, "http://localhost:3000", 0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.temp.cleanup()

    def request(self, path, method="GET", headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        try:
            connection.request(method, path, headers=headers or {})
            response = connection.getresponse()
            raw = response.read()
            return response.status, dict(response.getheaders()), raw
        finally:
            connection.close()

    def test_real_state_and_secret_omission(self):
        status, headers, raw = self.request("/runs/" + quote("run/one", safe=""), headers={"Origin": "http://localhost:3000"})
        self.assertEqual(status, 200)
        self.assertEqual(headers["Access-Control-Allow-Origin"], "http://localhost:3000")
        self.assertEqual(headers["Cache-Control"], "no-store")
        data = json.loads(raw)
        self.assertEqual(data["status"], "created")
        self.assertEqual(data["completed_stage_count"], 1)
        self.assertEqual(data["event_count"], 1)
        self.assertIsNotNone(data["created_at"])
        self.assertNotIn(b"secret", raw)
        self.assertNotIn(b"run/one", raw)

    def test_run_list_only_exposes_canonical_ids(self):
        store = Store(self.path)
        run_id = "360bd910-7d72-45c3-ac47-fd2f1abf418b"
        store.create_run(run_id, "secret-repository", "secret-commit")
        store.close()
        status, _, raw = self.request("/runs", headers={"Origin": "http://localhost:3000"})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw), {"runs": [{"id": run_id, "status": "created"}], "truncated": False})
        self.assertNotIn(b"secret", raw)
        self.assertNotIn(b"run/one", raw)
        self.assertEqual(self.request("/runs", headers={"Origin": "http://evil.test"})[0], 403)
        self.assertEqual(self.request("/runs", "POST")[0], 405)

    def test_missing_and_unimplemented(self):
        self.assertEqual(self.request("/runs/missing")[0], 404)
        self.assertEqual(json.loads(self.request("/runs/run%2Fone/variants")[2]),
                         {"variants": [], "omitted": 0})
        self.assertEqual(self.request("/runs/run%2Fone/report")[0], 200)
        for suffix in ("variants", "report"):
            self.assertEqual(self.request("/runs/missing/" + suffix)[0], 404)
        self.assertEqual(self.request("/runs/run%2Fone/other")[0], 404)

    def test_strategy_memory_counts_only_matching_repository_category(self):
        store = Store(self.path)
        repository = "https://user:secret@example.test/repo"
        store.create_run("same", repository, "secret-baseline")
        store.create_run("other", "other-repository", "secret-baseline")
        for repo, category, fingerprint in ((repository, "strategy", "secret-one"),
                                             (repository, "strategy", "secret-two"),
                                             (repository, "immune", "secret-three"),
                                             ("other-repository", "strategy", "secret-four")):
            store.remember(repo, category, fingerprint, {"secret": "payload"})
        store.close()
        status, headers, raw = self.request("/runs/run%2Fone/strategy-memory")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(json.loads(raw), {"strategy_memory_records": 2})
        self.assertNotIn(b"secret", raw)
        self.assertEqual(json.loads(self.request("/runs/same/strategy-memory")[2]), {"strategy_memory_records": 2})
        self.assertEqual(json.loads(self.request("/runs/other/strategy-memory")[2]), {"strategy_memory_records": 1})
        self.assertEqual(self.request("/runs/missing/strategy-memory")[0], 404)
        for headers, expected in (({"Origin": "http://evil.test"}, 403), ({"Host": "evil.test"}, 400)):
            self.assertEqual(self.request("/runs/run%2Fone/strategy-memory", headers=headers)[0], expected)
        self.assertEqual(self.request("/runs/run%2Fone/strategy-memory", "POST")[0], 405)
        with closing(sqlite3.connect(self.path)) as connection:
            connection.execute("DROP TABLE memories")
        self.assertEqual(self.request("/runs/run%2Fone/strategy-memory")[0], 503)

    def test_memory_summary_repository_scope_security_and_errors(self):
        repository = "https://user:secret@example.test/repo"
        store = Store(self.path)
        store.create_run("same", repository, "secret-baseline")
        store.create_run("other", "other-repository", "secret-baseline")
        store.create_run("empty", "empty-repository", "secret-baseline")
        for index, category in enumerate(("evolutionary", "immune", "strategy", "strategy", "checkpoint")):
            store.remember(repository, category, f"secret-{index}", {"secret": "payload"})
        store.remember("other-repository", "immune", "secret-other", {"secret": "payload"})
        with store.connection:
            store.connection.execute("PRAGMA ignore_check_constraints = ON")
            store.connection.execute(
                "INSERT INTO memories(repository, category, fingerprint, payload_json, created_at) VALUES (?, ?, ?, ?, ?)",
                (repository, "secret-unknown", "secret-id", "secret-payload", "secret-time"))
            store.connection.execute("PRAGMA ignore_check_constraints = OFF")
        store.close()
        path = "/runs/run%2Fone/memory-summary"
        status, headers, raw = self.request(path, headers={"Origin": "http://localhost:3000"})
        self.assertEqual(status, 200)
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(headers["Access-Control-Allow-Origin"], "http://localhost:3000")
        expected = {"categories": {"evolutionary": 1, "immune": 1, "strategy": 2, "checkpoint": 1}}
        self.assertEqual(json.loads(raw), expected)
        self.assertNotIn(b"secret", raw)
        self.assertNotIn(b"run/one", raw)
        self.assertEqual(json.loads(self.request("/runs/same/memory-summary")[2]), expected)
        self.assertEqual(json.loads(self.request("/runs/other/memory-summary")[2])["categories"],
                         {"evolutionary": 0, "immune": 1, "strategy": 0, "checkpoint": 0})
        self.assertEqual(json.loads(self.request("/runs/empty/memory-summary")[2])["categories"],
                         dict.fromkeys(("evolutionary", "immune", "strategy", "checkpoint"), 0))
        self.assertEqual(self.request("/runs/missing/memory-summary")[0], 404)
        self.assertEqual(self.request(path + "?secret=1")[0], 404)
        for headers, expected_status in (({"Origin": "http://evil.test"}, 403), ({"Host": "evil.test"}, 400)):
            self.assertEqual(self.request(path, headers=headers)[0], expected_status)
        for method in ("POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"):
            self.assertEqual(self.request(path, method)[0], 405)
        with closing(sqlite3.connect(self.path)) as connection:
            connection.execute("DROP TABLE memories")
        status, _, raw = self.request(path)
        self.assertEqual(status, 503)
        self.assertNotIn(str(self.path).encode(), raw)
        self.assertEqual(self.request("/runs/missing/memory-summary")[0], 404)
        self.server.database = Path(self.temp.name) / "missing.db"
        self.assertEqual(self.request(path)[0], 503)
        self.assertFalse(self.server.database.exists())

    def test_memory_summary_uses_one_snapshot(self):
        writer = Store(self.path)
        repository = "https://user:secret@example.test/repo"
        original_connect = sqlite3.connect
        class ConnectionProxy:
            def __init__(self, connection):
                self.connection = connection
            def execute(self, sql, *args):
                result = self.connection.execute(sql, *args)
                if sql.startswith("SELECT repository FROM runs"):
                    writer.remember(repository, "strategy", "later", {"secret": "payload"})
                return result
            def close(self):
                self.connection.close()
        try:
            with patch("backend.server.sqlite3.connect", side_effect=lambda *a, **kw:
                       ConnectionProxy(original_connect(*a, **kw))):
                summary = read_memory_summary(self.path, "run/one")
            self.assertEqual(summary["categories"]["strategy"], 0)
            self.assertEqual(read_memory_summary(self.path, "run/one")["categories"]["strategy"], 1)
        finally:
            writer.close()

    def test_report_aggregates_are_run_scoped_and_do_not_disclose_payloads(self):
        store = Store(self.path)
        store.create_run("other", "secret-repository", "secret-commit")
        store.complete_stage("other", "secret-other-stage", {"secret": "value"})
        store.record_variant("run/one", "secret-variant", 0, "secret-strategy",
                             "a" * 64, "secret-patch", [])
        store.record_variant("other", "other-variant", 0, "secret-strategy",
                             "b" * 64, "secret-patch", [])
        for i, job_status in enumerate(("pending", "leased", "finished", "failed",
                                        "cancelled", "secret-status")):
            store.enqueue("run/one", str(i), {"secret": "payload"})
            with store.connection:
                store.connection.execute("UPDATE jobs SET status=?, result_json=? WHERE run_id=? AND job_key=?",
                                         (job_status, '{"secret":"result"}', "run/one", str(i)))
        store.enqueue("other", "other-job", {"secret": "other"})
        store.close()
        status, headers, raw = self.request("/runs/run%2Fone/report")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Cache-Control"], "no-store")
        result = json.loads(raw)
        evidence = result.pop('recorded_evidence')
        self.assertEqual(evidence['scanned_records'], 1)
        self.assertEqual(evidence['benchmark_records'], 0)
        self.assertEqual(sum(evidence['sample_status_counts'].values()), 0)
        self.assertIn('unauthenticated', evidence['interpretation'])
        self.assertEqual(result, {
            "status": "created", "counts": {"completed_stages": 1, "events": 1, "variants": 1},
            "jobs": {"total": 6, "pending": 1, "leased": 1, "finished": 1,
                     "failed": 1, "cancelled": 1, "unknown": 1},
            "benchmark": None, "equivalence": None,
        })
        self.assertNotIn(b"secret", raw)
        self.assertNotIn(b"run/one", raw)
        for headers, expected in (({"Origin": "http://evil.test"}, 403),
                                  ({"Host": "evil.test"}, 400)):
            self.assertEqual(self.request("/runs/run%2Fone/report", headers=headers)[0], expected)
        with closing(sqlite3.connect(self.path)) as connection:
            with connection:
                connection.execute("UPDATE runs SET status='secret-status' WHERE id='run/one'")
        self.assertIsNone(json.loads(self.request("/runs/run%2Fone/report")[2])["status"])

    def test_report_snapshot_and_incompatible_schema(self):
        # Commit between the first read and the aggregate queries; WAL permits this
        # and the report must continue to see the original snapshot.
        writer = Store(self.path)
        original_connect = sqlite3.connect
        class ConnectionProxy:
            def __init__(self, connection):
                self.connection = connection
            def execute(self, sql, *args):
                result = self.connection.execute(sql, *args)
                if sql.startswith("SELECT status FROM runs"):
                    writer.complete_stage("run/one", "later", {"secret": "payload"})
                return result
            def close(self):
                self.connection.close()
        try:
            with patch("backend.server.sqlite3.connect", side_effect=lambda *a, **kw:
                       ConnectionProxy(original_connect(*a, **kw))):
                report = read_report(self.path, "run/one")
            self.assertEqual(report["counts"]["completed_stages"], 1)
            self.assertEqual(report["counts"]["events"], 1)
            self.assertEqual(read_report(self.path, "run/one")["counts"]["completed_stages"], 2)
        finally:
            writer.close()
        with closing(sqlite3.connect(self.path)) as connection:
            with connection:
                connection.execute("DROP TABLE jobs")
        status, _, raw = self.request("/runs/run%2Fone/report")
        self.assertEqual(status, 503)
        self.assertNotIn(str(self.path).encode(), raw)

    def test_variants_publish_only_safe_complete_lineage(self):
        base = "00000000-0000-4000-8000-000000000001"
        child = "00000000-0000-4000-8000-000000000002"
        descendant = "00000000-0000-4000-8000-000000000003"
        foreign = "00000000-0000-4000-8000-000000000004"
        cross = "00000000-0000-4000-8000-000000000005"
        sibling = "00000000-0000-4000-8000-000000000006"
        merge = "00000000-0000-4000-8000-000000000007"
        invalid_generation = "00000000-0000-4000-8000-000000000008"
        store = Store(self.path)
        store.create_run("other", "secret-repository", "secret-commit")
        for run, ident, generation, parents in (
            ("run/one", base, 0, []), ("run/one", child, 1, [base]),
            ("run/one", sibling, 1, [base]),
            ("run/one", merge, 2, [sibling, child]),
            ("run/one", invalid_generation, 2**53, [base]),
            ("run/one", "secret-identifier", 0, []),
            ("run/one", descendant, 1, ["secret-identifier"]),
            ("other", foreign, 0, []), ("run/one", cross, 0, []),
        ):
            store.record_variant(run, ident, generation, "secret-strategy", "a" * 64,
                                 "secret-patch", parents)
        # Corrupt provenance bypassing Store's guards: a foreign parent must not leak.
        with store.connection:
            store.connection.execute("UPDATE variants SET generation=1 WHERE id=?", (cross,))
            store.connection.execute("INSERT INTO variant_parents VALUES (?, ?)", (cross, foreign))
        store.close()
        status, _, raw = self.request("/runs/run%2Fone/variants")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw), {"variants": [
            {"id": base, "generation": 0, "parents": []},
            {"id": child, "generation": 1, "parents": [base]},
            {"id": sibling, "generation": 1, "parents": [base]},
            {"id": merge, "generation": 2, "parents": [child, sibling]},
        ], "omitted": 4})
        self.assertNotIn(b"secret", raw)
        self.assertNotIn(foreign.encode(), raw)
        for headers, expected in (({"Origin": "http://evil.test"}, 403),
                                  ({"Host": "evil.test"}, 400)):
            self.assertEqual(self.request("/runs/run%2Fone/variants", headers=headers)[0], expected)

    def test_variants_incompatible_schema_fails_closed(self):
        with closing(sqlite3.connect(self.path)) as connection:
            with connection:
                connection.execute("DROP TABLE variant_parents")
        self.assertEqual(self.request("/runs/run%2Fone/variants")[0], 503)

    def test_fail_closed_and_read_only(self):
        self.assertEqual(self.request("/runs/run%2Fone", headers={"Origin": "http://evil.test"})[0], 403)
        self.assertEqual(self.request("/runs/run%2Fone", headers={"Host": "evil.test"})[0], 400)
        for method in ("POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"):
            for suffix in ("", "/report"):
                self.assertEqual(self.request("/runs/run%2Fone" + suffix, method)[0], 405)
        store = Store(self.path)
        self.assertEqual(store.connection.execute("SELECT count(*) FROM runs").fetchone()[0], 1)
        store.close()

    def test_unavailable_database_does_not_get_created(self):
        self.server.database = Path(self.temp.name) / "missing.db"
        for suffix in ("", "/report"):
            status, _, raw = self.request("/runs/one" + suffix)
            self.assertEqual(status, 503)
            self.assertNotIn(str(self.server.database).encode(), raw)
            self.assertFalse(self.server.database.exists())

    def test_untrusted_text_is_not_echoed(self):
        with closing(sqlite3.connect(self.path)) as connection:
            with connection:
                connection.execute("UPDATE runs SET status=?, created_at=?", ("secret-status", "secret-time"))
        status, _, raw = self.request("/runs/run%2Fone")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)["status"], None)
        self.assertEqual(json.loads(raw)["created_at"], None)
        self.assertNotIn(b"secret", raw)

    def test_origin_validation(self):
        self.assertEqual(validate_origin("http://localhost:3000"), "http://localhost:3000")
        for invalid in ("*", "null", "http://localhost/path", "http://user:pass@localhost", "http://localhost:bad"):
            with self.assertRaises(argparse.ArgumentTypeError, msg=invalid):
                validate_origin(invalid)


if __name__ == "__main__":
    unittest.main()
