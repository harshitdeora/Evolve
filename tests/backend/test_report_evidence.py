"""Run-scoped report projection from persisted, unauthenticated pipeline records."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.server import read_report
from database.store import Store
from engine import Observation
from pipeline import benchmark, prepare, sample
from sandbox import DockerRunner
from validation import ReferenceCase


SOURCE = 'def f(x):\n    return x + (0 + 2)\n'


class ReportEvidenceTests(unittest.TestCase):
    def test_pipeline_checkpoints_are_run_scoped_and_redacted(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / 'state.db'
            store = Store(database)
            try:
                runner = DockerRunner('python@sha256:' + 'a' * 64, 'f')
                candidate = prepare(store, 'selected', 'secret-repo', 'secret-commit',
                                    {'a.py': SOURCE})['candidates'][0]
                cases = [ReferenceCase('secret-case', 2, 4, 'secret-reference')]
                with patch.object(DockerRunner, 'run', return_value=[Observation(4, 0)]):
                    sample(store, 'selected', candidate['id'], SOURCE, candidate['source'], cases, runner)
                    benchmark(store, 'selected', candidate['id'], SOURCE, candidate['source'],
                              [2], runner, warmups=1, samples=5)
                store.create_run('other', 'secret-repo', 'secret-commit')
                store.complete_stage('other', 'pipeline.sample.fake.complete', {'secret': 'value'})
            finally:
                store.close()
            selected = read_report(database, 'selected')
            evidence = selected['recorded_evidence']
            self.assertEqual(evidence['sample_status_counts']['sampled_match'], 1)
            self.assertEqual(evidence['benchmark_records'], 1)
            self.assertEqual(evidence['benchmark_baseline_container_calls'], 5)
            self.assertEqual(evidence['benchmark_candidate_container_calls'], 5)
            self.assertEqual(evidence['malformed_records'], 0)
            self.assertIn('unauthenticated', evidence['interpretation'])
            self.assertIsNone(selected['benchmark'])
            self.assertNotIn('secret', json.dumps(selected))
            other = read_report(database, 'other')['recorded_evidence']
            self.assertEqual(other['malformed_records'], 1)
            self.assertEqual(other['benchmark_records'], 0)
            self.assertEqual(sum(other['sample_status_counts'].values()), 0)
