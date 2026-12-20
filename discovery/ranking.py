"""Static prioritization of functions in an in-memory repository snapshot.

Sonar input is the already-decoded ``issues`` array from a Sonar response.
No network access, source import, execution, profiling, or filesystem access
is performed. Scores cannot establish that a function is slow or optimizable.
"""

import ast
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Mapping


@dataclass(frozen=True)
class Limits:
    max_files: int = 500
    max_source_bytes: int = 1_000_000
    max_total_source_bytes: int = 5_000_000
    max_ast_nodes: int = 100_000
    max_issues: int = 10_000
    max_issue_comparisons: int = 1_000_000
    max_path_chars: int = 1024

    def __post_init__(self):
        for value in vars(self).values():
            if type(value) is not int or value <= 0:
                raise ValueError("limits must be positive integers")


@dataclass(frozen=True)
class Candidate:
    path: str
    qualified_name: str
    line: int
    end_line: int
    is_async: bool
    complexity: int
    loops: int
    sonar_findings: int
    sonar_weight: int
    static_score: int


@dataclass(frozen=True)
class DiscoveryResult:
    candidates: tuple[Candidate, ...]
    unmatched_findings: int


def _path(value, limits):
    # Canonical relative POSIX paths only; no normalization of hostile aliases.
    if not isinstance(value, str) or not value or len(value) > limits.max_path_chars:
        raise ValueError("invalid path")
    if "\\" in value or "\x00" in value or ":" in value:
        raise ValueError("invalid path")
    parts = value.split("/")
    if any(part in ("", ".", "..") for part in parts) or PurePosixPath(value).is_absolute():
        raise ValueError("path must be a canonical relative POSIX path")
    return value


def _signals(node):
    complexity, loops = 1, 0
    stack = list(node.body)
    while stack:
        child = stack.pop()
        # Nested definitions have independent scores; do not attribute their
        # bodies, decorators, or class bodies to the enclosing function.
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        if isinstance(child, (ast.For, ast.AsyncFor, ast.While, ast.comprehension)):
            loops += 1
            complexity += 1
            if isinstance(child, ast.comprehension):
                complexity += len(child.ifs)
        elif isinstance(child, (ast.If, ast.IfExp, ast.ExceptHandler)):
            complexity += 1
        elif isinstance(child, ast.BoolOp):
            complexity += len(child.values) - 1
        elif isinstance(child, ast.Match):
            # Cases after the first represent alternative paths.
            complexity += max(0, len(child.cases) - 1)
        stack.extend(ast.iter_child_nodes(child))
    return complexity, loops


def _functions(tree, path):
    result = []
    stack = [(tree, ())]
    while stack:
        node, scope = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            scope = (*scope, node.name)
            complexity, loops = _signals(node)
            result.append([path, ".".join(scope), node.lineno, node.end_lineno,
                           isinstance(node, ast.AsyncFunctionDef), complexity, loops, 0, 0])
        elif isinstance(node, ast.ClassDef):
            scope = (*scope, node.name)
        stack.extend((child, scope) for child in ast.iter_child_nodes(node))
    return result


def rank_sources(sources: Mapping[str, str], issues=(), *, limits=None):
    """Rank Python functions using static structure and supplied Sonar issues.

    ``sources`` maps canonical repository-relative POSIX paths to source text.
    ``issues`` is a list/tuple of decoded Sonar issues with ``component``
    (``project-key:path`` or path), optional ``line`` or ``textRange.startLine``,
    and optional severity. Findings with no matching function are counted but
    do not affect scores. Invalid or oversized inputs raise ValueError. The
    caller must enforce safe snapshot acquisition and JSON decoding separately.
    """
    limits = Limits() if limits is None else limits
    if not isinstance(limits, Limits) or not isinstance(sources, Mapping):
        raise ValueError("invalid sources or limits")
    if len(sources) > limits.max_files or not isinstance(issues, (list, tuple)) or len(issues) > limits.max_issues:
        raise ValueError("input count limit exceeded")
    candidates = []
    total_bytes = total_nodes = 0
    for path, source in sources.items():
        _path(path, limits)
        if not path.endswith(".py") or not isinstance(source, str):
            raise ValueError("sources must be Python text")
        try:
            size = len(source.encode("utf-8"))
        except UnicodeError as exc:
            raise ValueError("invalid source encoding") from exc
        total_bytes += size
        if size > limits.max_source_bytes or total_bytes > limits.max_total_source_bytes:
            raise ValueError("source byte limit exceeded")
        try:
            tree = ast.parse(source, filename=path)
            for _ in ast.walk(tree):
                total_nodes += 1
                if total_nodes > limits.max_ast_nodes:
                    raise ValueError("AST node limit exceeded")
            candidates.extend(_functions(tree, path))
        except (SyntaxError, RecursionError, MemoryError) as exc:
            raise ValueError("source cannot be parsed safely") from exc

    by_path = {}
    for candidate in candidates:
        by_path.setdefault(candidate[0], []).append(candidate)
    unmatched = 0
    comparisons = 0
    weights = {"BLOCKER": 5, "CRITICAL": 4, "MAJOR": 3, "MINOR": 2, "INFO": 1}
    for issue in issues:
        if not isinstance(issue, dict):
            raise ValueError("invalid Sonar issue")
        component = issue.get("component")
        if not isinstance(component, str) or len(component) > limits.max_path_chars * 2 + 1:
            raise ValueError("invalid Sonar component")
        # Sonar component keys contain a project prefix separated by ':';
        # paths themselves may not contain colons.
        path = _path(component.rsplit(":", 1)[-1], limits)
        text_range = issue.get("textRange", {})
        if not isinstance(text_range, dict):
            raise ValueError("invalid Sonar textRange")
        line = issue.get("line", text_range.get("startLine"))
        if line is not None and (type(line) is not int or line <= 0):
            raise ValueError("invalid Sonar line")
        severity = issue.get("severity", "INFO")
        if not isinstance(severity, str) or severity not in weights:
            raise ValueError("invalid Sonar severity")
        path_candidates = by_path.get(path, ()) if line is not None else ()
        comparisons += len(path_candidates)
        if comparisons > limits.max_issue_comparisons:
            raise ValueError("Sonar matching work limit exceeded")
        matches = [c for c in path_candidates if c[2] <= line <= c[3]]
        if not matches:
            unmatched += 1
            continue
        # Innermost range wins; deterministic tie-breaking for unusual ASTs.
        chosen = min(matches, key=lambda c: (c[3] - c[2], -c[2], c[1]))
        chosen[7] += 1
        chosen[8] += weights[severity]
    ranked = [Candidate(*c, static_score=c[5] + 2 * c[6] + c[8]) for c in candidates]
    ranked.sort(key=lambda c: (-c.static_score, c.path, c.line, c.qualified_name))
    return DiscoveryResult(tuple(ranked), unmatched)
