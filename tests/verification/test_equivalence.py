import unittest
from unittest.mock import patch

from verification import check_equivalence
from verification import equivalence as module


@unittest.skipIf(module.z3 is None, "z3-solver not installed")
class EquivalenceTests(unittest.TestCase):
    def test_equivalent_under_bounds_and_unbounded_integer_arithmetic(self):
        self.assertEqual(check_equivalence("x*x + x", "x*(x+1)",
                                           {"x": (-100, 100)}).status, "equivalent")
        self.assertEqual(check_equivalence("x", "0", {"x": (0, 0)}).status,
                         "equivalent")
        self.assertEqual(check_equivalence("999999999999999999999 + 1",
                                           "1000000000000000000000", {}).status,
                         "equivalent")

    def test_counterexample_is_a_concrete_bounded_assignment(self):
        result = check_equivalence("x + y", "x - y", {"x": (-2, 2), "y": (-2, 2)})
        self.assertEqual(result.status, "counterexample")
        self.assertEqual(set(result.counterexample), {"x", "y"})
        x, y = result.counterexample["x"], result.counterexample["y"]
        self.assertTrue(-2 <= x <= 2 and -2 <= y <= 2)
        self.assertNotEqual(x + y, x - y)

    def test_unsupported_syntax_and_missing_bounds(self):
        for expression in ("f(x)", "x / 2", "x // 2", "x % 2", "x ** 2",
                           "True", "x < 2", "x.a", "x[0]", "(x := 1)"):
            with self.subTest(expression=expression):
                self.assertEqual(check_equivalence(expression, "0", {"x": (0, 2)}).status,
                                 "unsupported")
        self.assertEqual(check_equivalence("x", "y", {"x": (0, 2)}).status,
                         "unsupported")
        self.assertEqual(check_equivalence("x +", "0", {}).status, "unsupported")

    def test_invalid_configuration(self):
        for bounds in ({"x": (2, 1)}, {"x": (False, 2)}, {"x": (0,)}, {1: (0, 1)}):
            with self.subTest(bounds=bounds), self.assertRaises(ValueError):
                check_equivalence("x", "x", bounds)
        for timeout in (0, -1, True, 1.5):
            with self.subTest(timeout=timeout), self.assertRaises(ValueError):
                check_equivalence("1", "1", {}, timeout_ms=timeout)

    def test_inconclusive_solver_is_not_a_proof(self):
        for reason, expected in (("timeout", "timeout"), ("incomplete", "unknown")):
            with self.subTest(reason=reason), patch.object(module.z3, "Solver") as factory:
                solver = factory.return_value
                solver.check.return_value = module.z3.unknown
                solver.reason_unknown.return_value = reason
                result = check_equivalence("x", "x", {"x": (0, 1)})
                self.assertEqual(result.status, expected)
                self.assertIsNone(result.counterexample)


class DependencyTests(unittest.TestCase):
    def test_missing_solver_is_not_a_proof(self):
        with patch.object(module, "z3", None):
            self.assertEqual(check_equivalence("1", "1", {}).status, "unavailable")


if __name__ == "__main__":
    unittest.main()
