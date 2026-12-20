"""Contract tests for aggregates over persisted, untrusted pipeline checkpoints."""
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from database.store import Store
from engine import Observation
from pipeline import benchmark, prepare, sample, verify_expression
from reporting import generate_report, report_json, report_markdown
from sandbox import DockerRunner
from validation import ReferenceCase
from verification import equivalence


SOURCE = 'def f(x):\n    return x + (0 + 2)\n'
SAMPLE_STATUSES = ('sampled_match', 'baseline_mismatch', 'candidate_mismatch')
VERIFY_STATUSES = ('equivalent', 'counterexample', 'unsupported', 'timeout', 'unknown', 'unavailable')


class MorningEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / 'store.db'
        self.store = Store(self.db)
        self.start = datetime(2000, 1, 1, tzinfo=timezone.utc)
        self.end = datetime(2100, 1, 1, tzinfo=timezone.utc)
        self.runner = DockerRunner('python@sha256:' + 'a' * 64, 'f')

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def pipeline_sample(self, run, baseline, candidate):
        variant = prepare(self.store, run, 'repo', 'commit', {'a.py': SOURCE})['candidates'][0]
        with patch.object(self.runner, 'run', side_effect=[[Observation(baseline, 0)],
                                                           [Observation(candidate, 0)]]):
            outcome = sample(self.store, run, variant['id'], SOURCE, variant['source'],
                             [ReferenceCase('case', 2, 4, 'reference')], self.runner)
        return variant, outcome

    def test_empty_evidence_has_fixed_zero_counts(self):
        evidence = generate_report(self.store, self.start, self.end)['evidence']
        self.assertEqual(evidence['sample_status_counts'], dict.fromkeys(SAMPLE_STATUSES, 0))
        self.assertEqual(evidence['verification_status_counts'], dict.fromkeys(VERIFY_STATUSES, 0))
        for key in ('benchmark_records', 'benchmark_baseline_container_calls',
                    'benchmark_candidate_container_calls', 'malformed_records', 'scanned_records'):
            self.assertEqual(evidence[key], 0, key)
        self.assertIs(evidence['scan_truncated'], False)

    def test_real_checkpoints_aggregate_after_reopen_and_render_as_untrusted(self):
        variant, outcome = self.pipeline_sample('match', 4, 4)
        self.assertEqual(outcome['status'], 'sampled_match')
        self.assertEqual(self.pipeline_sample('baseline', 0, 4)[1]['status'], 'baseline_mismatch')
        self.assertEqual(self.pipeline_sample('candidate', 4, 0)[1]['status'], 'candidate_mismatch')
        with patch.object(DockerRunner, 'run', return_value=[Observation(4, 0)]) as run:
            benchmark(self.store, 'match', variant['id'], SOURCE, variant['source'], [2],
                      self.runner, warmups=1, samples=5)
        self.assertEqual(run.call_count, 12)
        with patch.object(equivalence, 'z3', None):
            verified = verify_expression(self.store, 'match', variant['id'], 'f', {'x': (-3, 3)})
        self.assertEqual(verified['status'], 'unavailable')
        self.store.close()
        self.store = Store(self.db)
        evidence = generate_report(self.store, self.start, self.end)['evidence']
        self.assertEqual(evidence['sample_status_counts'], dict.fromkeys(SAMPLE_STATUSES, 1))
        self.assertEqual(evidence['verification_status_counts'],
                         {key: int(key == 'unavailable') for key in VERIFY_STATUSES})
        self.assertEqual(evidence['benchmark_records'], 1)
        # The report labels these counts as excluding warmups.
        self.assertEqual(evidence['benchmark_baseline_container_calls'], 5)
        self.assertEqual(evidence['benchmark_candidate_container_calls'], 5)
        self.assertEqual(evidence['malformed_records'], 0)
        self.assertFalse(evidence['scan_truncated'])
        self.assertGreaterEqual(evidence['scanned_records'], 5)
        self.assertEqual(json.loads(report_json(self.store, self.start, self.end))['evidence'], evidence)
        markdown = report_markdown(self.store, self.start, self.end).lower()
        self.assertIn('untrusted', markdown)
        self.assertIn('unauthenticated', markdown)
        self.assertIn('not verified', markdown)

    def test_scan_and_payload_limits_are_reported(self):
        self.store.create_run('r', 'repo', 'commit')
        self.store.complete_stage('r', 'pipeline.sample.fake.complete', {'payload': 'x' * 100})
        self.store.complete_stage('r', 'other.complete', {})
        with patch('reporting.morning.MAX_SCAN_ROWS', 1), patch('reporting.morning.MAX_PAYLOAD_BYTES', 32):
            evidence = generate_report(self.store, self.start, self.end)['evidence']
        self.assertEqual(evidence['scanned_records'], 1)
        self.assertTrue(evidence['scan_truncated'])
        self.assertEqual(evidence['malformed_records'], 1)
        self.assertEqual(sum(evidence['sample_status_counts'].values()), 0)

    def test_malformed_payloads_excluded_and_never_rendered(self):
        self.pipeline_sample('valid', 4, 4)
        marker = 'malicious-secret-<script>DO_NOT_RENDER</script>'
        self.store.create_run('evil', 'repo', 'commit')
        # These are deliberately not valid pipeline records: a status alone is
        # insufficient, and invalid JSON must not abort the report.
        with self.store.connection:
            for key, payload in (
                ('pipeline.sample.fake.complete', json.dumps({'status': 'sampled_match', 'secret': marker})),
                ('pipeline.verification.fake.complete', '{' + marker),
                ('pipeline.benchmark.fake.complete', json.dumps({'measurement': marker})),
            ):
                self.store.connection.execute('INSERT INTO stages VALUES (?, ?, ?, ?)',
                                              ('evil', key, payload, self.start.isoformat()))
        result = generate_report(self.store, self.start, self.end)
        evidence = result['evidence']
        self.assertEqual(evidence['sample_status_counts']['sampled_match'], 1)
        self.assertEqual(sum(evidence['verification_status_counts'].values()), 0)
        self.assertEqual(evidence['benchmark_records'], 0)
        self.assertEqual(evidence['benchmark_baseline_container_calls'], 0)
        self.assertEqual(evidence['benchmark_candidate_container_calls'], 0)
        self.assertGreaterEqual(evidence['malformed_records'], 3)
        for rendered in (report_json(self.store, self.start, self.end),
                         report_markdown(self.store, self.start, self.end)):
            self.assertNotIn(marker, rendered)
            self.assertNotIn('<script>', rendered)


if __name__ == '__main__':
    unittest.main()
