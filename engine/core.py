"""Small, bounded building blocks for evolving Python source.

This module never executes candidate source. Evaluation delegates to a caller-owned
isolated runner; this interface does not itself provide or certify isolation.
"""
from __future__ import annotations

import ast
import copy
import math
import random
from dataclasses import dataclass
from typing import Any, Protocol, Sequence


@dataclass(frozen=True)
class Limits:
    max_source_bytes: int = 100_000
    max_nodes: int = 10_000
    max_cases: int = 100
    max_repeats: int = 20

    def __post_init__(self) -> None:
        if any(type(x) is not int or x < 1 for x in
               (self.max_source_bytes, self.max_nodes, self.max_cases, self.max_repeats)):
            raise ValueError("limits must be positive integers")


@dataclass(frozen=True)
class FunctionInfo:
    qualified_name: str
    line: int
    is_async: bool


def _parse(source: str, limits: Limits) -> ast.Module:
    if not isinstance(source, str) or len(source.encode("utf-8")) > limits.max_source_bytes:
        raise ValueError("source exceeds limit or is not text")
    try:
        tree = ast.parse(source)
        if sum(1 for _ in ast.walk(tree)) > limits.max_nodes:
            raise ValueError("AST exceeds node limit")
    except (SyntaxError, RecursionError, MemoryError) as exc:
        raise ValueError("invalid or excessively complex source") from exc
    return tree


def discover(source: str, limits: Limits = Limits()) -> list[FunctionInfo]:
    """Discover definitions, including nested functions and methods, in source order."""
    tree = _parse(source, limits)
    found: list[FunctionInfo] = []
    class Visitor(ast.NodeVisitor):
        def __init__(self) -> None:
            self.path: list[str] = []

        def visit_ClassDef(self, node: ast.ClassDef) -> None:
            self.path.append(node.name)
            self.generic_visit(node)
            self.path.pop()

        def _function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
            found.append(FunctionInfo(".".join([*self.path, node.name]), node.lineno,
                                      isinstance(node, ast.AsyncFunctionDef)))
            self.path.append(node.name)
            self.generic_visit(node)
            self.path.pop()

        visit_FunctionDef = _function
        visit_AsyncFunctionDef = _function
    try:
        Visitor().visit(tree)
    except RecursionError as exc:
        raise ValueError("AST nesting exceeds interpreter capacity") from exc
    return found


def _emit(tree: ast.Module, limits: Limits) -> str:
    try:
        result = ast.unparse(ast.fix_missing_locations(tree))
        _parse(result, limits)
        return result + "\n"
    except (RecursionError, MemoryError) as exc:
        raise ValueError("cannot emit excessively complex AST") from exc


def mutate(source: str, rng: random.Random, limits: Limits = Limits()) -> str | None:
    """Apply one randomly selected operator substitution; return None if impossible.

    Changes are syntactic, not guaranteed correct. An isolated correctness gate is
    required before using the result.
    """
    tree = _parse(source, limits)
    swaps = {ast.Add: ast.Sub, ast.Sub: ast.Add, ast.Mult: ast.FloorDiv,
             ast.FloorDiv: ast.Mult, ast.Lt: ast.LtE, ast.LtE: ast.Lt,
             ast.Gt: ast.GtE, ast.GtE: ast.Gt, ast.Eq: ast.NotEq,
             ast.NotEq: ast.Eq, ast.And: ast.Or, ast.Or: ast.And}
    choices = []
    for parent in ast.walk(tree):
        for field, value in ast.iter_fields(parent):
            if type(value) in swaps:
                choices.append((parent, field, None, type(value)))
            elif isinstance(value, list):
                choices.extend((parent, field, i, type(item)) for i, item in enumerate(value)
                               if type(item) in swaps)
    if not choices:
        return None
    parent, field, index, old = rng.choice(choices)
    if index is None:
        setattr(parent, field, swaps[old]())
    else:
        getattr(parent, field)[index] = swaps[old]()
    return _emit(tree, limits)


def crossover(recipient: str, donor: str, rng: random.Random,
              limits: Limits = Limits()) -> str | None:
    """Replace one top-level function body with a compatible donor body.

    Compatibility requires the same name, async kind and complete argument AST;
    globals and semantics may differ and must be checked by the caller.
    """
    target, other = _parse(recipient, limits), _parse(donor, limits)
    kinds = (ast.FunctionDef, ast.AsyncFunctionDef)
    pairs = [(a, b) for a in target.body if isinstance(a, kinds)
             for b in other.body if type(a) is type(b) and a.name == b.name
             and ast.dump(a.args, include_attributes=False) == ast.dump(b.args, include_attributes=False)]
    if not pairs:
        return None
    a, b = rng.choice(pairs)
    a.body = copy.deepcopy(b.body)
    return _emit(target, limits)


@dataclass(frozen=True)
class Case:
    """Opaque runner input plus its expected result, compared using Python equality."""
    input: Any
    expected: Any


@dataclass(frozen=True)
class Observation:
    output: Any
    seconds: float


class IsolatedRunner(Protocol):
    def run(self, source: str, inputs: Sequence[Any]) -> Sequence[Observation]:
        """Run one input per observation under caller-provided isolation and limits."""
        ...


@dataclass(frozen=True)
class Evaluation:
    correct: bool
    mean_seconds: float | None
    reason: str | None = None


def evaluate(source: str, cases: Sequence[Case], runner: IsolatedRunner,
             repeats: int = 3, limits: Limits = Limits()) -> Evaluation:
    """Correctness-gated mean runtime across every case and repetition.

    The runner MUST enforce isolation, timeouts and resource/output limits. This
    function does not launch processes, provide a sandbox, or verify a runner.
    Runner failures and malformed observations reject the candidate.
    """
    _parse(source, limits)
    if not 1 <= len(cases) <= limits.max_cases:
        raise ValueError("case count outside limits")
    if type(repeats) is not int or not 1 <= repeats <= limits.max_repeats:
        raise ValueError("repeat count outside limits")
    total = 0.0
    for _ in range(repeats):
        try:
            observations = runner.run(source, [case.input for case in cases])
            if len(observations) != len(cases):
                return Evaluation(False, None, "runner returned wrong observation count")
            for case, obs in zip(cases, observations):
                if not isinstance(obs, Observation) or type(obs.seconds) not in (int, float):
                    return Evaluation(False, None, "invalid observation")
                if not math.isfinite(obs.seconds) or obs.seconds < 0:
                    return Evaluation(False, None, "invalid timing")
                if obs.output != case.expected:
                    return Evaluation(False, None, "incorrect output")
                total += obs.seconds
                if not math.isfinite(total):
                    return Evaluation(False, None, "invalid timing")
        except Exception:
            return Evaluation(False, None, "runner or comparison failed")
    return Evaluation(True, total / (len(cases) * repeats))


def pareto_front(points: Sequence[Sequence[float]]) -> list[int]:
    """Indices of nondominated points; all objectives are minimized."""
    if not points:
        return []
    width = len(points[0])
    if width == 0 or any(len(p) != width or any(not math.isfinite(x) for x in p)
                         for p in points):
        raise ValueError("points must have equal nonzero dimension and finite values")
    return [i for i, p in enumerate(points) if not any(
        all(a <= b for a, b in zip(q, p)) and any(a < b for a, b in zip(q, p))
        for j, q in enumerate(points) if i != j)]


class UCBSelector:
    """UCB1 arm selector for rewards in [0, 1], deterministic ties by index."""
    def __init__(self, arms: int, exploration: float = math.sqrt(2)) -> None:
        if type(arms) is not int or arms < 1 or not math.isfinite(exploration) or exploration < 0:
            raise ValueError("invalid selector parameters")
        self.counts = [0] * arms
        self.rewards = [0.0] * arms
        self.exploration = exploration

    def select(self) -> int:
        for i, count in enumerate(self.counts):
            if not count:
                return i
        total = sum(self.counts)
        return max(range(len(self.counts)), key=lambda i: self.rewards[i] / self.counts[i]
                   + self.exploration * math.sqrt(math.log(total) / self.counts[i]))

    def update(self, arm: int, reward: float) -> None:
        if type(arm) is not int or not 0 <= arm < len(self.counts):
            raise ValueError("invalid arm")
        if not math.isfinite(reward) or not 0 <= reward <= 1:
            raise ValueError("reward must be finite and in [0, 1]")
        self.counts[arm] += 1
        self.rewards[arm] += reward
