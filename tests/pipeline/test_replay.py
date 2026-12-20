import difflib
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from database.store import Store
from engine import Observation
from immune.differential import MAX_CASES
from mutations.strategies import Candidate
import pipeline
from sandbox import DockerRunner
from validation import ReferenceCase


SOURCE = 'def f(x):\n    return x + 10\n'


def proposals(source, **kwargs):
    result = []
    for number in ('11', '12'):
        text = source.replace('10', number)
        diff = ''.join(difflib.unified_diff(source.splitlines(keepends=True),
                                            text.splitlines(keepends=True),
                                            fromfile='original', tofile='candidate'))
        result.append(Candidate(text, 'fixture', diff, hashlib.sha256(text.encode()).hexdigest()))
    return result[:kwargs['max_candidates']]


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / 'store.db'
        self.store = Store(self.db)
        with patch('pipeline.experiment.generate_candidates', side_effect=proposals):
            prepared = pipeline.prepare(self.store, 'run', 'repo', 'commit',
                                        {'a.py': SOURCE, 'b.py': SOURCE})
            other = pipeline.prepare(self.store, 'other', 'repo', 'commit', {'a.py': SOURCE})
        a = [c for c in prepared['candidates'] if c['path'] == 'a.py']
        self.source, self.target = a
        self.other_baseline = next(c for c in prepared['candidates'] if c['path'] == 'b.py')
        self.other_run = other['candidates'][0]
        self.runner = DockerRunner('python@sha256:' + 'a' * 64, 'f')
        self.fresh = ReferenceCase('fresh', 1, 11, 'fresh reference')
        self.reference = ReferenceCase('replayed', 2, 12, 'independent replay reference')
        self.stored_id = 'candidate:' + hashlib.sha256(b'original').hexdigest()
        # Persist a genuine mismatch, with deliberately different expected and evidence.
        with patch.object(self.runner, 'run', side_effect=[[Observation(99, 0)], [Observation(100, 0)]]):
            pipeline.sample(self.store, 'run', self.source['id'], SOURCE, self.source['source'],
                            [ReferenceCase('original', 2, 99, 'old untrusted evidence')], self.runner)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def replay(self, entries=None, cases=None):
        if entries is None:
            entries = [(self.source['id'], self.stored_id, self.reference)]
        if cases is None:
            cases = [self.fresh]
        return pipeline.sample_with_replay(self.store, 'run', self.target['id'], SOURCE,
                                           self.target['source'], cases, self.runner, entries)

    def test_combines_inputs_and_uses_only_caller_reference(self):
        with patch.object(self.runner, 'run', side_effect=[
                [Observation(11, 0), Observation(12, 0)],
                [Observation(11, 0), Observation(12, 0)]]) as run:
            result = self.replay()
        self.assertEqual(run.call_count, 2)
        self.assertEqual(run.call_args_list[0].args, (SOURCE, [1, 2]))
        self.assertEqual(run.call_args_list[1].args, (self.target['source'], [1, 2]))
        self.assertEqual(result['status'], 'sampled_match')
        self.assertEqual(result['candidate']['total'], 2)
        self.assertTrue(result['sampled'])
        self.assertFalse(result['trusted'] or result['verified'] or result['eligible'])
        checkpoint = self.store.stage_result('run', 'pipeline.sample.' + self.target['id'] + '.input')
        self.assertEqual(checkpoint['cases'], [
            {'case_id': 'fresh', 'input': 1, 'expected': 11, 'evidence': 'fresh reference'},
            {'case_id': 'replayed', 'input': 2, 'expected': 12, 'evidence': 'independent replay reference'}])

    def test_missing_wrong_scope_and_exact_input_mismatch_fail_before_execution(self):
        bad_entries = [
            [('missing', self.stored_id, self.reference)],
            [(self.source['id'], 'missing', self.reference)],
            [(self.target['id'], self.stored_id, self.reference)],
            [(self.other_baseline['id'], self.stored_id, self.reference)],
            [(self.other_run['id'], self.stored_id, self.reference)],
            [(self.source['id'], self.stored_id, ReferenceCase('r', True, 12, 'ref'))],
            [(self.source['id'], self.stored_id, ReferenceCase('r', 2.0, 12, 'ref'))],
        ]
        with patch.object(self.runner, 'run') as run:
            for entries in bad_entries:
                with self.subTest(entries=entries), self.assertRaises(ValueError):
                    self.replay(entries)
            run.assert_not_called()
        self.assertIsNone(self.store.stage_result('run', 'pipeline.sample.' + self.target['id'] + '.complete'))

    def test_tampered_fingerprint_payload_or_input_is_rejected(self):
        rows = self.store.connection.execute(
            "SELECT fingerprint, payload_json FROM memories WHERE repository=? AND category='immune'",
            ('repo',)).fetchall()
        fingerprint, payload = next((f, p) for f, p in rows if json.loads(p)['case_id'] == self.stored_id)
        original = json.loads(payload)
        variants = [dict(original, target=self.target['id']), dict(original, baseline='forged'),
                    dict(original, case_id='forged'), dict(original, input=3),
                    dict(original, version=999)]
        with patch.object(self.runner, 'run') as run:
            for record in variants:
                self.store.connection.execute('UPDATE memories SET payload_json=? WHERE fingerprint=?',
                                              (json.dumps(record), fingerprint))
                self.store.connection.commit()
                with self.subTest(record=record), self.assertRaises(ValueError):
                    self.replay()
            self.store.connection.execute('UPDATE memories SET payload_json=?, fingerprint=? WHERE fingerprint=?',
                                          (payload, 'forged-fingerprint', fingerprint))
            self.store.connection.commit()
            with self.assertRaises(ValueError):
                self.replay()
            run.assert_not_called()

    def test_replay_bounds_and_combined_case_validation(self):
        entry = (self.source['id'], self.stored_id, self.reference)
        duplicate = ReferenceCase('fresh', 2, 12, 'reference')
        bad = [([], [self.fresh]), ([entry] * (MAX_CASES + 1), [self.fresh]),
               ([entry], [ReferenceCase(str(i), i, i, 'ref') for i in range(MAX_CASES)]),
               ([(self.source['id'], self.stored_id, duplicate)], [self.fresh])]
        with patch.object(self.runner, 'run') as run:
            for entries, cases in bad:
                with self.subTest(count=len(entries), cases=len(cases)), self.assertRaises(ValueError):
                    self.replay(entries, cases)
            run.assert_not_called()

    def test_unrelated_corrupt_or_oversized_memory_fails_closed(self):
        with patch.object(self.runner, 'run') as run:
            for payload in ('{"secret":', '"' + 'x' * 2_000_001 + '"'):
                self.store.connection.execute(
                    "INSERT INTO memories(repository, category, fingerprint, payload_json, created_at) "
                    "VALUES ('repo', 'immune', 'unrelated', ?, 'now')", (payload,))
                self.store.connection.commit()
                with self.assertRaises(ValueError) as error:
                    self.replay()
                self.assertNotIn('secret', str(error.exception))
                self.store.connection.execute("DELETE FROM memories WHERE fingerprint='unrelated'")
                self.store.connection.commit()
            run.assert_not_called()

    def test_completed_retry_reuses_sample_checkpoint_and_rejects_changed_reference(self):
        with patch.object(self.runner, 'run', side_effect=[
                [Observation(11, 0), Observation(12, 0)],
                [Observation(11, 0), Observation(12, 0)]]):
            result = self.replay()
        self.store.close()
        self.store = Store(self.db)
        with patch.object(self.runner, 'run', side_effect=AssertionError('unexpected execution')):
            self.assertEqual(self.replay(), result)
            changed = ReferenceCase('replayed', 2, 13, 'independent replay reference')
            with self.assertRaises(ValueError):
                self.replay([(self.source['id'], self.stored_id, changed)])
