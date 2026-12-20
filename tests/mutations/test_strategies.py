import ast
import hashlib
import unittest

from engine import Limits
from mutations import generate_candidates


class StrategyTests(unittest.TestCase):
    def test_literal_arithmetic_and_metadata(self):
        source = 'def f():\n    return 7 + 0\n'
        candidate, = generate_candidates(source)
        self.assertEqual(candidate.source, 'def f():\n    return 7\n')
        self.assertEqual(candidate.strategy, 'redundant_integer_arithmetic')
        self.assertEqual(candidate.fingerprint, hashlib.sha256(candidate.source.encode()).hexdigest())
        self.assertIn('-    return 7 + 0', candidate.diff)
        self.assertIn('+    return 7', candidate.diff)
        self.assertFalse(candidate.verified)
        self.assertEqual(generate_candidates(source), [candidate])

    def test_loop_and_unicode_offsets(self):
        source = 'é = 1\nfor x in [1, "é", None]:\n    print(x)\nelse:\n    pass\n'
        candidate, = generate_candidates(source)
        self.assertEqual(candidate.strategy, 'loop_literal_list_to_tuple')
        self.assertEqual(candidate.source, "é = 1\nfor x in (1, 'é', None):\n    print(x)\nelse:\n    pass\n")
        self.assertIsInstance(ast.parse(candidate.source).body[1].iter, ast.Tuple)
        for text in ('for x in []: pass', 'for x in [1]: pass'):
            self.assertIsInstance(ast.parse(generate_candidates(text)[0].source).body[0].iter, ast.Tuple)

    def test_rejects_unsafe_patterns(self):
        for source in ('x + 0', '0 + x', 'x * 1', '1.0 + 0', 'True + 0',
                       'for x in [f()]: pass', 'for x in [[1]]: pass',
                       'for x in [y for y in z]: pass', 'for x in items: pass',
                       'for x in [*items]: pass'):
            with self.subTest(source=source):
                self.assertEqual(generate_candidates(source), [])

    def test_arithmetic_forms_and_limits(self):
        for text, expected in [('0 + 5', '5'), ('5 - 0', '5'),
                               ('1 * 5', '5'), ('5 * 1', '5')]:
            self.assertEqual(generate_candidates(text)[0].source, expected)
        self.assertEqual(generate_candidates('2 + 3'), [])
        self.assertEqual(generate_candidates(f'{2**257} + 0'), [])
        source = 'a = 1 + 0\nb = 2 + 0\n'
        self.assertEqual(len(generate_candidates(source, max_candidates=1)), 1)
        self.assertEqual(len(generate_candidates(source)), 2)
        for count in (0, 101, True, 1.5):
            with self.assertRaises(ValueError):
                generate_candidates(source, max_candidates=count)
        with self.assertRaises(ValueError):
            generate_candidates('def f(')
        with self.assertRaises(ValueError):
            generate_candidates(source, limits=Limits(max_nodes=2))
        with self.assertRaises(ValueError):
            generate_candidates(source, limits=Limits(max_source_bytes=3))

    def test_ordered_unique_json_opt_in_and_ast(self):
        source = ('def unique(values):\n    """First occurrences."""\n'
                  '    result = []\n    for value in values:\n'
                  '        if value not in result:\n            result.append(value)\n'
                  '    return result\n')
        self.assertEqual(generate_candidates(source), [])
        candidate, = generate_candidates(source, input_domain='json')
        self.assertEqual(candidate.strategy, 'ordered_unique_json')
        self.assertFalse(candidate.verified)
        self.assertEqual(generate_candidates(source, input_domain='json'), [candidate])
        tree = ast.parse(candidate.source)
        function = tree.body[0]
        self.assertEqual(function.body[0].value.value, 'First occurrences.')
        self.assertIsInstance(function.body[2], ast.Import)
        self.assertEqual(function.body[2].names[0].name, 'builtins')
        loop = next(node for node in function.body if isinstance(node, ast.For))
        self.assertIsInstance(loop.body[0], ast.If)
        # Scalar set and composite list buckets both append original values to
        # the same result, preserving order and bool/int/float set equality.
        self.assertIn('_evolve_seen.add(value)', candidate.source)
        self.assertIn('value not in _evolve_complex', candidate.source)
        self.assertEqual(candidate.source.count('result.append(value)'), 2)
        self.assertIn('_evolve_builtins.bool', candidate.source)
        self.assertIn('_evolve_builtins.float', candidate.source)
        with self.assertRaises(ValueError):
            generate_candidates(source, input_domain='arbitrary-python')
        # Candidates exceeding the output bound are omitted, never truncated.
        self.assertEqual(generate_candidates(source, input_domain='json',
                         limits=Limits(max_source_bytes=len(source.encode()))), [])

    def test_ordered_unique_rejects_unsupported_functions(self):
        loop = ('    result = []\n    for value in values:\n'
                '        if value not in result:\n            result.append(value)\n'
                '    return result\n')
        sources = [
            '@decorator\ndef f(values):\n' + loop,
            'async def f(values):\n' + loop,
            'def f(values=[]):\n' + loop,
            'def f(values: list):\n' + loop,
            'def f(values, other):\n' + loop,
            'def outer():\n    def f(values):\n' + ''.join('    ' + x for x in loop.splitlines(True)),
            'def f(values):\n' + loop.replace('result.append(value)', 'print(value)'),
            'def f(values):\n' + loop.replace('if value not in result:', 'if value not in result and value:'),
            'def f(values):\n' + loop.replace('return result', 'return sorted(result)'),
            'def f(values):\n' + loop.replace('result = []', 'values = []').replace('result', 'values'),
        ]
        for source in sources:
            with self.subTest(source=source):
                self.assertFalse(any(c.strategy == 'ordered_unique_json'
                                     for c in generate_candidates(source, input_domain='json')))

    def test_ordered_unique_names_and_unicode(self):
        source = ('é = 1\n_evolve_seen = 2\ndef f(values):\n    result = []\n'
                  '    for value in values:\n        if value not in result:\n'
                  '            result.append(value)\n    return result\n')
        candidate, = generate_candidates(source, input_domain='json')
        self.assertIn('_evolve_seen_ = _evolve_builtins.set()', candidate.source)
        self.assertTrue(candidate.source.startswith('é = 1\n_evolve_seen = 2\n'))
        ast.parse(candidate.source)

    def test_no_code_is_executed_and_only_one_site_changes(self):
        source = 'raise RuntimeError("never execute")\na = 1 + 0\nb = 2 + 0\n'
        candidates = generate_candidates(source)
        self.assertEqual(len(candidates), 2)
        self.assertIn('b = 2 + 0', candidates[0].source)
        self.assertIn('a = 1 + 0', candidates[1].source)


if __name__ == '__main__':
    unittest.main()
