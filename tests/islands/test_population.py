import json
import unittest

from islands import Island, migrate
from selection import Objective


def record(identifier, latency=1, memory=1, correctness='pass', quality='pass', lineage=None):
    return {'identifier': identifier, 'measurements': {'latency': latency, 'memory': memory},
            'correctness': {'tests': correctness}, 'quality': {'gate': quality},
            'lineage': [] if lineage is None else lineage}


def island(name='one', capacity=3, objective='latency', baseline=None):
    return Island(name=name, capacity=capacity, baseline=baseline or record('base', 10, 10),
                  objectives=[Objective(objective, 'min')],
                  correctness_required=['tests'], quality_required=['gate'])


class IslandTests(unittest.TestCase):
    def test_bounded_selection_and_independent_objectives(self):
        a, b = island(), island('two', objective='memory')
        records = [record('fast', 1, 9, lineage=['p', 'root']), record('small', 9, 1),
                   record('bad', 0, 0, correctness='fail')]
        a, ar = a.consider(records)
        b, br = b.consider(records)
        self.assertEqual(ar.selected, ('base', 'fast', 'small'))
        self.assertEqual(br.selected, ('base', 'small', 'fast'))
        self.assertIn('bad', ar.rejected)
        self.assertEqual(a.snapshot['members'][1]['lineage'], ['p', 'root'])
        self.assertEqual(len(island().snapshot['members']), 1)
        a, result = a.consider([record('best', 0, 0)])
        self.assertEqual(result.selected, ('base', 'best', 'fast'))
        self.assertEqual(len(a.snapshot['members']), 3)

    def test_migration_requires_attestation_and_both_gates(self):
        source, _ = island().consider([record('x', 1, 2, lineage=['ancestor'])])
        dest = Island(name='dest', capacity=2, baseline=record('base2'),
                      objectives=[Objective('memory', 'min')],
                      correctness_required=['tests', 'independent'], quality_required=['gate'])
        for attestation in (False, 1, None, 'pass'):
            with self.subTest(attestation=attestation), self.assertRaises(ValueError):
                migrate(source, dest, 'x', eligible=attestation)
        new, result = migrate(source, dest, 'x', eligible=True)
        self.assertIn('x', result.rejected)
        self.assertEqual(len(new.snapshot['members']), 1)
        self.assertEqual(len(dest.snapshot['members']), 1)
        dest2 = island('dest2', baseline=record('other'))
        new, result = migrate(source, dest2, 'x', eligible=True)
        self.assertIn('x', result.selected)
        self.assertEqual(new.snapshot['members'][1]['lineage'], ['ancestor'])
        with self.assertRaises(ValueError):
            migrate(source, new, 'x', eligible=True)
        with self.assertRaises(ValueError):
            migrate(source, dest2, 'missing', eligible=True)

    def test_baseline_retention_is_not_eligibility(self):
        source = island(baseline=record('base', correctness='unknown'))
        self.assertFalse(source._select(source.snapshot['members']).baseline_eligible)
        with self.assertRaises(ValueError):
            migrate(source, island('d', baseline=record('other')), 'base', eligible=True)
        state, result = source.consider([record('fast', 0, 0, quality='fail')])
        self.assertEqual(result.selected, ('base',))
        self.assertEqual(len(state.snapshot['members']), 1)

    def test_roundtrip_detachment_and_tampering(self):
        s, _ = island().consider([record('x', lineage=['parent'])])
        encoded = s.to_json()
        self.assertEqual(Island.from_json(encoded).to_json(), encoded)
        copy = s.snapshot
        copy['members'][1]['lineage'].append('tampered')
        self.assertEqual(s.to_json(), encoded)
        for mutate in (
            lambda x: x['members'].append(x['members'][1]),
            lambda x: x['members'][1]['correctness'].update(tests='fail'),
            lambda x: x.update(capacity=1),
            lambda x: x.update(baseline='missing'),
        ):
            bad = json.loads(encoded)
            mutate(bad)
            with self.assertRaises(ValueError):
                Island.from_json(json.dumps(bad))
        with self.assertRaises(ValueError):
            Island.from_json('{"name":1,"name":2}')

    def test_invalid_configuration_and_records(self):
        with self.assertRaises(ValueError):
            island(capacity=True)
        with self.assertRaises(ValueError):
            island().consider([record('base')])
        with self.assertRaises(ValueError):
            island().consider([record('bad', latency=float('nan'))])
        with self.assertRaises(ValueError):
            island().consider([record('bad', lineage=['p', 'p'])])
        with self.assertRaises(ValueError):
            island().consider([record('bad', correctness='fail'), record('bad')])


if __name__ == '__main__':
    unittest.main()
