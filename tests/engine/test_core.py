import ast
import math
import random
import unittest

from engine import (Case, Limits, Observation, UCBSelector, crossover, discover,
                    evaluate, mutate, pareto_front)


class EvolutionTests(unittest.TestCase):
    def test_discovery_and_limits(self):
        source = 'class C:\n    async def f(self):\n        def inner():\n            pass\n'
        self.assertEqual([(x.qualified_name, x.line, x.is_async) for x in discover(source)],
                         [('C.f', 2, True), ('C.f.inner', 3, False)])
        with self.assertRaises(ValueError):
            discover('def broken(')
        with self.assertRaises(ValueError):
            discover(source, Limits(max_source_bytes=4))
        with self.assertRaises(ValueError):
            discover(source, Limits(max_nodes=2))

    def test_mutation_changes_real_operator_and_is_reproducible(self):
        source = 'def f(x):\n    return x + 1\n'
        first = mutate(source, random.Random(4))
        self.assertEqual(first, mutate(source, random.Random(4)))
        self.assertIsInstance(ast.parse(first).body[0].body[0].value.op, ast.Sub)
        self.assertIsNone(mutate('pass', random.Random(1)))

    def test_crossover_swaps_body_only_when_compatible(self):
        result = crossover('def f(x):\n    return x + 1\n',
                           'def f(x):\n    return x * 2\n', random.Random(0))
        self.assertIsInstance(ast.parse(result).body[0].body[0].value.op, ast.Mult)
        self.assertIsNone(crossover('def f(x):\n    return x\n',
                                    'def f(y):\n    return y\n', random.Random(0)))
        self.assertIsNone(crossover('async def f(x):\n    return x\n',
                                    'def f(x):\n    return x\n', random.Random(0)))

    def test_gate_and_benchmark(self):
        class Runner:
            calls = 0
            def run(self, source, inputs):
                self.calls += 1
                return [Observation(x * 2, 0.01 * x) for x in inputs]
        runner = Runner()
        result = evaluate('def f(x): return x * 2', [Case(1, 2), Case(3, 6)], runner, 3)
        self.assertTrue(result.correct)
        self.assertAlmostEqual(result.mean_seconds, 0.02)
        self.assertEqual(runner.calls, 3)
        bad = evaluate('pass', [Case(1, 3)], runner)
        self.assertFalse(bad.correct)
        self.assertIsNone(bad.mean_seconds)

    def test_gate_rejects_runner_failures_and_malformed_results(self):
        class Runner:
            def __init__(self, value): self.value = value
            def run(self, source, inputs):
                if isinstance(self.value, Exception): raise self.value
                return self.value
        for value in (RuntimeError('failure'), [], [Observation(1, math.nan)],
                      [Observation(1, -1)], [object()]):
            self.assertFalse(evaluate('pass', [Case(1, 1)], Runner(value)).correct)
        with self.assertRaises(ValueError):
            evaluate('pass', [], Runner([]))
        with self.assertRaises(ValueError):
            evaluate('pass', [Case(1, 1)], Runner([]), repeats=21)

    def test_pareto(self):
        self.assertEqual(pareto_front([(1, 3), (2, 2), (3, 3), (1, 3)]), [0, 1, 3])
        self.assertEqual(pareto_front([]), [])
        with self.assertRaises(ValueError): pareto_front([(1,), (1, 2)])
        with self.assertRaises(ValueError): pareto_front([(math.inf,)])

    def test_ucb_exploration_and_update(self):
        selector = UCBSelector(2)
        self.assertEqual(selector.select(), 0)
        selector.update(0, 1)
        self.assertEqual(selector.select(), 1)
        selector.update(1, 0)
        self.assertEqual(selector.select(), 0)
        with self.assertRaises(ValueError): selector.update(-1, 0)
        with self.assertRaises(ValueError): selector.update(0, math.nan)


if __name__ == '__main__':
    unittest.main()
