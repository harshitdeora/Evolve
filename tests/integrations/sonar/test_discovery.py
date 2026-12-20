import unittest
from unittest.mock import patch

from discovery import rank_sources
from integrations.sonar import SonarClient, discovery_issues


class DiscoveryConversionTests(unittest.TestCase):
    def test_client_to_discovery_without_network(self):
        records = [
            {'key': 'one', 'component': 'org:project:src/a.py', 'severity': 'CRITICAL',
             'textRange': {'startLine': 2}, 'message': 'not retained'},
            {'key': 'two', 'component': 'org:project:src/a.py', 'severity': 'MINOR'},
        ]
        payload = {'paging': {'pageIndex': 1, 'pageSize': 100, 'total': 2}, 'issues': records}
        client = SonarClient('test-token')
        with patch.object(client, '_get', return_value=payload):
            inputs = discovery_issues(client.issues('org:project'), project_key='org:project')
        self.assertEqual(inputs, [{'component': 'src/a.py', 'severity': 'CRITICAL', 'line': 2},
                                  {'component': 'src/a.py', 'severity': 'MINOR'}])
        records[0]['textRange']['startLine'] = 999
        ranking = rank_sources({'src/a.py': 'def f():\n    return 1\n'}, inputs)
        self.assertEqual((ranking.candidates[0].sonar_findings, ranking.candidates[0].sonar_weight), (1, 4))
        self.assertEqual(ranking.unmatched_findings, 1)

    def test_invalid_inputs_fail_closed(self):
        valid = {'key': 'a', 'component': 'project:src/a.py', 'severity': 'MAJOR'}
        bad_records = [
            {}, dict(valid, key=''), dict(valid, key='x' * 401),
            dict(valid, component='other:src/a.py'), dict(valid, component='project2:src/a.py'),
            dict(valid, component='project:../a.py'), dict(valid, component='project:/a.py'),
            dict(valid, component='project:src\\a.py'), dict(valid, component='project:x:y.py'),
            dict(valid, component='project:src//a.py'), dict(valid, component='project:a\n.py'),
            dict(valid, component='project:' + 'a' * 1025),
            dict(valid, severity='UNKNOWN'), dict(valid, line=True), dict(valid, line=0),
            dict(valid, line=2**31), dict(valid, textRange=[]),
            dict(valid, textRange={'startLine': False}),
            dict(valid, line=1, textRange={'startLine': 2}),
        ]
        for record in bad_records:
            with self.subTest(record=record), self.assertRaises(ValueError):
                discovery_issues([dict(valid, key='preceding'), record], project_key='project')
        for issues in ([valid] * 101, [valid, valid], {}, (valid,)):
            with self.subTest(issues=type(issues)), self.assertRaises(ValueError):
                discovery_issues(issues, project_key='project')
        for project in ('', 'x\n', 'x,y', 'x' * 401, None):
            with self.subTest(project=project), self.assertRaises(ValueError):
                discovery_issues([], project_key=project)

    def test_boundaries_and_empty(self):
        self.assertEqual(discovery_issues([], project_key='p'), [])
        records = [{'key': str(n), 'component': 'p:a.py', 'severity': 'INFO', 'line': 1}
                   for n in range(100)]
        self.assertEqual(len(discovery_issues(records, project_key='p')), 100)
        self.assertEqual(discovery_issues([dict(records[0], line=1, textRange={'startLine': 1})],
                                          project_key='p')[0]['line'], 1)


if __name__ == '__main__':
    unittest.main()
