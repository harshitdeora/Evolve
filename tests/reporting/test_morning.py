import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from database.store import Store
from reporting import generate_report, report_json, report_markdown


class MorningReportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.temp.name) / "store.db")
        self.start = datetime(2025, 1, 1, tzinfo=timezone.utc)
        self.end = self.start + timedelta(days=1)

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def test_empty_store_is_zero_not_invented_evidence(self):
        result = generate_report(self.store, self.start, self.end)
        self.assertEqual(result["period_counts"], {
            "runs_created": 0, "stages_completed": 0, "events_recorded": 0,
        })
        self.assertEqual(result["current_snapshot_counts"], {"jobs": 0, "memories": 0})
        self.assertIn("benchmark_results", result["unavailable"])
        self.assertIn("## Unavailable", report_markdown(self.store, self.start, self.end))
        self.assertEqual(json.loads(report_json(self.store, self.start, self.end)), result)

    def test_persisted_data_periods_and_secret_exclusion(self):
        secret = "SENSITIVE-credential-<script>"
        self.store.create_run(secret, "https://user:password@example.test/" + secret, secret)
        self.store.complete_stage(secret, secret, {"token": secret, "samples": [100, 1]})
        self.store.enqueue(secret, secret, {"password": secret})
        self.store.remember(secret, "immune", secret, {"key": secret})
        with self.store.connection:
            self.store.connection.execute("UPDATE runs SET created_at=?", ("2025-01-01T01:00:00+01:00",))
            self.store.connection.execute("UPDATE stages SET completed_at=?", ("2025-01-01T23:59:59.999999+00:00",))
            self.store.connection.execute("UPDATE events SET occurred_at=?", ("2025-01-02T00:00:00+00:00",))
        self.store.close()
        self.store = Store(Path(self.temp.name) / "store.db")
        result = generate_report(self.store, self.start, self.end)
        self.assertEqual(result["period_counts"], {
            "runs_created": 1, "stages_completed": 1, "events_recorded": 0,
        })
        self.assertEqual(result["current_snapshot_counts"], {"jobs": 1, "memories": 1})
        for rendered in (report_json(self.store, self.start, self.end),
                         report_markdown(self.store, self.start, self.end)):
            for forbidden in (secret, "password", "example.test", "samples", "<script>"):
                self.assertNotIn(forbidden, rendered)

    def test_bad_timestamps_excluded_and_counted(self):
        self.store.create_run("a", "repo", "commit")
        self.store.create_run("b", "repo", "commit")
        with self.store.connection:
            self.store.connection.execute("UPDATE runs SET created_at='bad' WHERE id='a'")
            self.store.connection.execute("UPDATE runs SET created_at='2025-01-01T12:00:00' WHERE id='b'")
        result = generate_report(self.store, self.start, self.end)
        self.assertEqual(result["period_counts"]["runs_created"], 0)
        self.assertEqual(result["invalid_timestamps_excluded_all_time"]["runs_created"], 2)

    def test_invalid_period_and_caller_transaction(self):
        with self.assertRaises(ValueError):
            generate_report(self.store, self.end, self.start)
        with self.assertRaises(ValueError):
            generate_report(self.store, self.start.replace(tzinfo=None), self.end)
        connection = self.store.connection
        connection.execute("BEGIN")
        connection.execute("INSERT INTO runs VALUES (?, ?, ?, ?, ?)",
                           ("r", "repo", "commit", "created", self.start.isoformat()))
        self.assertEqual(generate_report(self.store, self.start, self.end)["period_counts"]["runs_created"], 1)
        self.assertTrue(connection.in_transaction)
        connection.rollback()
        self.assertEqual(generate_report(self.store, self.start, self.end)["period_counts"]["runs_created"], 0)


if __name__ == "__main__":
    unittest.main()
