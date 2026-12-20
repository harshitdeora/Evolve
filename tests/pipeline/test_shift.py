"""Regression checks for the website's closed template verifier."""
import hashlib
from pathlib import Path
import unittest
from unittest.mock import patch

from engine import Observation
from pipeline.shift import discover, judge, measure, proposals

CATALOG = (Path(__file__).resolve().parents[2] / 'demo-repositories/catalog/catalog.py').read_text()


class ShiftTests(unittest.TestCase):
    def setUp(self):
        self.job = dict(source=CATALOG, path='catalog.py', samples=5,
                        objective='speed', generations=2)

    def test_no_untrusted_statements_or_docstrings_in_probes(self):
        self.job['source'] = 'raise RuntimeError("untrusted")\n' + CATALOG
        variants = proposals(self.job)
        self.assertEqual(len(variants), 5)
        for v in variants:
            self.assertNotIn('untrusted', v['body'])
            self.assertNotIn('Return first', v['body'])
            self.assertIn('untrusted', v['updated'])
            self.assertIn('Return first', v['updated'])
        self.assertIn('fromkeys', variants[4]['body'])
        self.assertIn('_evolve_seen', variants[4]['body'])

    def test_non_template_functions_fail_closed(self):
        for source in (CATALOG.replace('result = []','print(1); result = []'),
                       CATALOG.replace('def ordered_unique','@decorator\ndef ordered_unique'),
                       CATALOG.replace('ordered_unique','globals'),
                       '# coding: utf-7\n'+CATALOG, CATALOG+CATALOG):
            self.assertFalse(discover(source))

    @patch('pipeline.shift.DockerRunner')
    def test_fast_wrong_output_rejected_before_benchmarking(self, runner):
        runner.return_value.run.return_value = [Observation([[1], []], 0)]
        result = measure(self.job, 1)
        self.assertIn('failure', result)
        self.assertFalse(result['samples'])
        runner.return_value.run.assert_called_once()

    def evidence(self):
        rows = []
        for i,v in enumerate(proposals(self.job)):
            samples = [dict(size=n, us=100-i*10, raw=[100-i*10]*5, peak=100+i, mad=0)
                       for n in (256,2048,6144)]
            rows.append(dict(strategy=v['strategy'], diff=v['diff'], tests=66, samples=samples,
                             sha256=hashlib.sha256(v['updated'].encode()).hexdigest()))
        rows[3].update(failure={'input':[2,1]}, samples=[])
        self.job['rows'] = rows
        return rows

    def test_objective_and_failed_evidence(self):
        self.evidence()
        result = judge(self.job)
        self.assertEqual(result['winner'], 4)
        self.assertNotIn(3, result['front'])
        self.job['objective'] = 'memory'
        self.assertIsNone(judge(self.job)['winner'])

    def test_incomplete_or_stale_evidence(self):
        for change in (dict(tests=0), dict(diff='other'), dict(sha256='wrong'), dict(samples=[])):
            rows = self.evidence()
            rows[1].update(change)
            with self.assertRaises(ValueError):
                judge(self.job)
        rows = self.evidence()
        rows[1]['samples'][0]['us'] = 0
        with self.assertRaises(ValueError):
            judge(self.job)
