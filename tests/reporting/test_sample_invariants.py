"""Reject contradictory counts in genuine sample checkpoints."""
import json
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from database.store import Store
from engine import Observation
from pipeline import prepare, sample
from reporting import generate_report
from sandbox import DockerRunner
from validation import ReferenceCase


class SampleInvariantTests(unittest.TestCase):
    def test_unequal_baseline_and_candidate_totals_are_excluded(self):
        with tempfile.TemporaryDirectory() as tmp, closing(Store(Path(tmp) / 'store.db')) as store:
            source = 'def f(x):\n    return x + (0 + 2)\n'
            variant = prepare(store, 'run', 'repo', 'commit', {'a.py': source})['candidates'][0]
            runner = DockerRunner('python@sha256:' + 'a' * 64, 'f')
            with patch.object(runner, 'run', return_value=[Observation(4, 0)]):
                outcome = sample(store, 'run', variant['id'], source, variant['source'],
                                 [ReferenceCase('case', 2, 4, 'reference')], runner)
            start = datetime(2000, 1, 1, tzinfo=timezone.utc)
            end = datetime(2100, 1, 1, tzinfo=timezone.utc)
            self.assertEqual(generate_report(store, start, end)['evidence']['sample_status_counts']['sampled_match'], 1)
            outcome['candidate']['total'] = 2
            outcome['candidate']['matched'] = 2
            with store.connection:
                store.connection.execute('UPDATE stages SET result_json=? WHERE run_id=? AND stage_key=?',
                                         (json.dumps(outcome), 'run', 'pipeline.sample.' + variant['id'] + '.complete'))
            evidence = generate_report(store, start, end)['evidence']
            self.assertEqual(evidence['sample_status_counts']['sampled_match'], 0)
            self.assertEqual(evidence['malformed_records'], 1)


if __name__ == '__main__':
    unittest.main()
