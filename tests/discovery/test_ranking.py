import unittest

from discovery import Limits, rank_sources


class StaticDiscoveryTests(unittest.TestCase):
    def test_structure_ranking_nested_scopes_and_no_execution(self):
        source = '''raise RuntimeError("must not execute")
class A:
    async def outer(self, xs):
        for x in xs:
            if x and x > 1:
                pass
        def inner(y):
            while y:
                y -= 1
        return xs

def simple():
    return 1
'''
        result = rank_sources({'pkg/a.py': source})
        by_name = {c.qualified_name: c for c in result.candidates}
        self.assertEqual(set(by_name), {'A.outer', 'A.outer.inner', 'simple'})
        self.assertTrue(by_name['A.outer'].is_async)
        self.assertEqual((by_name['A.outer'].complexity, by_name['A.outer'].loops), (4, 1))
        self.assertEqual((by_name['A.outer.inner'].complexity, by_name['A.outer.inner'].loops), (2, 1))
        self.assertEqual(result.candidates[0].qualified_name, 'A.outer')
        self.assertEqual(result.unmatched_findings, 0)

    def test_sonar_matching_innermost_and_unmatched(self):
        source = 'def outer():\n    def inner():\n        pass\n    pass\n'
        issues = [
            {'component': 'project:src/a.py', 'line': 3, 'severity': 'CRITICAL'},
            {'component': 'project:src/a.py', 'textRange': {'startLine': 4}, 'severity': 'MINOR'},
            {'component': 'project:src/a.py', 'severity': 'MAJOR'},
            {'component': 'project:other.py', 'line': 1, 'severity': 'INFO'},
        ]
        result = rank_sources({'src/a.py': source}, issues)
        by_name = {c.qualified_name: c for c in result.candidates}
        self.assertEqual((by_name['outer.inner'].sonar_findings, by_name['outer.inner'].sonar_weight), (1, 4))
        self.assertEqual((by_name['outer'].sonar_findings, by_name['outer'].sonar_weight), (1, 2))
        self.assertEqual(result.unmatched_findings, 2)

    def test_stable_order_and_more_control_flow(self):
        source = 'def f(xs):\n    return [x for x in xs if x] if xs else []\n'
        result = rank_sources({'z.py': source, 'a.py': source})
        self.assertEqual([c.path for c in result.candidates], ['a.py', 'z.py'])
        self.assertEqual(result.candidates[0].loops, 1)
        self.assertEqual(result.candidates[0].complexity, 4)

    def test_invalid_paths_and_sonar_values(self):
        for path in ('../a.py', '/a.py', 'C:/a.py', 'x/../a.py', 'x\\a.py', 'a//b.py', './a.py', 'a\x00.py'):
            with self.subTest(path=path), self.assertRaises(ValueError):
                rank_sources({path: 'pass'})
        for issue in ({'component': 'p:../a.py', 'line': 1},
                      {'component': 'p:a.py', 'line': True},
                      {'component': 'p:a.py', 'textRange': []},
                      {'component': 'p:a.py', 'severity': 'invented'}):
            with self.subTest(issue=issue), self.assertRaises(ValueError):
                rank_sources({'a.py': 'pass'}, [issue])

    def test_limits_and_invalid_syntax(self):
        for kwargs in ({'max_files': 0}, {'max_ast_nodes': True}):
            with self.assertRaises(ValueError):
                Limits(**kwargs)
        with self.assertRaises(ValueError): rank_sources({'a.py': 'def broken('})
        with self.assertRaises(ValueError): rank_sources({'a.py': 'pass'}, limits=Limits(max_source_bytes=3))
        with self.assertRaises(ValueError): rank_sources({'a.py': 'pass'}, limits=Limits(max_ast_nodes=1))
        with self.assertRaises(ValueError): rank_sources({'a.py': 'pass', 'b.py': 'pass'}, limits=Limits(max_files=1))
        with self.assertRaises(ValueError): rank_sources({}, [{}, {}], limits=Limits(max_issues=1))
        with self.assertRaises(ValueError): rank_sources({'a.txt': 'pass'})
        with self.assertRaises(ValueError):
            rank_sources({'a.py': 'def f(): pass\ndef g(): pass'},
                         [{'component': 'a.py', 'line': 1}],
                         limits=Limits(max_issue_comparisons=1))


if __name__ == '__main__':
    unittest.main()
