"""Bounded equivalence for a deliberately small subset of Python expressions.

No input is executed. See README.md for the exact semantics and limitations.
"""

import ast
from dataclasses import dataclass
from typing import Mapping

try:
    import z3
except ImportError:  # An absent optional solver must never count as a proof.
    z3 = None


@dataclass(frozen=True)
class EquivalenceResult:
    status: str
    reason: str = ""
    counterexample: dict[str, int] | None = None


class _Unsupported(Exception):
    pass


def _parse(source: str) -> ast.Expression:
    if not isinstance(source, str) or len(source) > 10000:
        raise _Unsupported("expression must be a string of at most 10000 characters")
    try:
        tree = ast.parse(source, mode="eval")
    except (SyntaxError, ValueError, RecursionError, MemoryError) as exc:
        raise _Unsupported("invalid or excessively complex expression") from exc
    if sum(1 for _ in ast.walk(tree)) > 1000:
        raise _Unsupported("expression exceeds the AST size limit")
    return tree


def _translate(node: ast.AST, variables: dict):
    if isinstance(node, ast.Constant) and type(node.value) is int:
        if node.value.bit_length() > 1024:
            raise _Unsupported("integer literal exceeds 1024 bits")
        return z3.IntVal(node.value)
    if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
        if node.id not in variables:
            variables[node.id] = z3.Int(node.id)
        return variables[node.id]
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        value = _translate(node.operand, variables)
        return value if isinstance(node.op, ast.UAdd) else -value
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult)):
        left = _translate(node.left, variables)
        right = _translate(node.right, variables)
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        return left * right
    raise _Unsupported(f"unsupported expression node: {type(node).__name__}")


def check_equivalence(
    original: str,
    candidate: str,
    bounds: Mapping[str, tuple[int, int]],
    *,
    timeout_ms: int = 1000,
) -> EquivalenceResult:
    """Compare expressions for all integer inputs in inclusive per-variable bounds.

    Invalid configuration raises ValueError; unsupported syntax and solver outcomes
    are returned as distinct statuses. Every referenced name must have a bound.
    """
    if type(timeout_ms) is not int or timeout_ms <= 0:
        raise ValueError("timeout_ms must be a positive integer")
    if not isinstance(bounds, Mapping):
        raise ValueError("bounds must map variable names to inclusive integer pairs")
    checked_bounds = {}
    for name, interval in bounds.items():
        if not isinstance(name, str) or not name.isidentifier():
            raise ValueError("bounds keys must be identifiers")
        if (not isinstance(interval, (tuple, list)) or len(interval) != 2
                or any(type(value) is not int for value in interval)
                or interval[0] > interval[1]):
            raise ValueError("each bound must be an ordered pair of integers")
        checked_bounds[name] = (interval[0], interval[1])
    if z3 is None:
        return EquivalenceResult("unavailable", "z3-solver is not installed")
    try:
        first, second = _parse(original), _parse(candidate)
        variables = {}
        left = _translate(first.body, variables)
        right = _translate(second.body, variables)
    except (_Unsupported, RecursionError) as exc:
        return EquivalenceResult("unsupported", str(exc) or "expression nesting too deep")
    missing = sorted(variables.keys() - checked_bounds.keys())
    if missing:
        return EquivalenceResult("unsupported", "missing bounds for: " + ", ".join(missing))
    solver = z3.Solver()
    solver.set(timeout=timeout_ms)
    for name, variable in variables.items():
        lower, upper = checked_bounds[name]
        solver.add(variable >= lower, variable <= upper)
    solver.add(left != right)
    result = solver.check()
    if result == z3.unsat:
        return EquivalenceResult("equivalent")
    if result == z3.sat:
        model = solver.model()
        witness = {name: model.eval(var, model_completion=True).as_long()
                   for name, var in variables.items()}
        return EquivalenceResult("counterexample", counterexample=witness)
    reason = solver.reason_unknown()
    return EquivalenceResult("timeout" if "timeout" in reason.lower() else "unknown", reason)
