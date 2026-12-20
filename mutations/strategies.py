"""Bounded source-to-source optimization proposals, never execution or verification.

These narrow syntactic patterns do not prove behavioral equivalence, performance,
or safety. In particular, tracing, source inspection and implementation details
can observe changes. Independent isolated testing and measurement remain required.
Only the selected expression is rewritten, although comments inside it are lost.
"""
from __future__ import annotations

import ast
import difflib
import hashlib
from dataclasses import dataclass

from engine.core import Limits, _parse


@dataclass(frozen=True)
class Candidate:
    source: str
    strategy: str
    diff: str
    fingerprint: str  # SHA-256 of the exact UTF-8 candidate source
    verified: bool = False


def _replacement(node: ast.AST) -> tuple[str, str] | None:
    # Integer *literals* only: arbitrary operands may overload arithmetic, and
    # floats (including signed zero), bools and other types have different rules.
    if isinstance(node, ast.BinOp):
        left, right = node.left, node.right
        if (isinstance(left, ast.Constant) and type(left.value) is int
                and isinstance(right, ast.Constant) and type(right.value) is int
                and left.value.bit_length() <= 256 and right.value.bit_length() <= 256):
            if isinstance(node.op, ast.Add) and (left.value == 0 or right.value == 0):
                return "redundant_integer_arithmetic", str(left.value + right.value)
            if isinstance(node.op, ast.Sub) and right.value == 0:
                return "redundant_integer_arithmetic", str(left.value)
            if isinstance(node.op, ast.Mult) and (left.value == 1 or right.value == 1):
                return "redundant_integer_arithmetic", str(left.value * right.value)
    # A freshly created list of immutable literals used directly as a for-loop
    # iterable can be expressed as a tuple, avoiding the list construction.
    # Do not touch arbitrary iterables, comprehensions, or nested mutable values.
    if isinstance(node, ast.For) and isinstance(node.iter, ast.List):
        items = node.iter.elts
        if all(isinstance(item, ast.Constant) and
               type(item.value) in (int, str, bytes, bool, type(None)) for item in items):
            return "loop_literal_list_to_tuple", ast.unparse(ast.Tuple(elts=items, ctx=ast.Load()))
    return None


def _ordered_unique_loop(function: ast.AST) -> ast.For | None:
    """Match only the complete, undecorated catalog-style function body."""
    if not isinstance(function, ast.FunctionDef) or function.decorator_list:
        return None
    args = function.args
    if (args.posonlyargs or len(args.args) != 1 or args.vararg or args.kwarg
            or args.kwonlyargs or args.defaults or args.kw_defaults
            or args.args[0].annotation or function.returns or function.type_comment):
        return None
    body = function.body
    if (body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant)
            and type(body[0].value.value) is str):
        body = body[1:]
    if len(body) != 3 or not isinstance(body[0], ast.Assign) or not isinstance(body[1], ast.For):
        return None
    assign, loop, _ = body
    if (len(assign.targets) != 1 or not isinstance(assign.targets[0], ast.Name)
            or not isinstance(loop.target, ast.Name)):
        return None
    values, result, value = args.args[0].arg, assign.targets[0].id, loop.target.id
    if len({values, result, value}) != 3:
        return None
    template = ast.parse(f"{result} = []\nfor {value} in {values}:\n"
                         f"    if {value} not in {result}:\n"
                         f"        {result}.append({value})\nreturn {result}\n")
    if [ast.dump(node) for node in body] != [ast.dump(node) for node in template.body]:
        return None
    return loop


def _ordered_unique_replacement(loop: ast.For, source: str, tree: ast.AST) -> str | None:
    # Refuse inline suites: replacement requires a standalone indented statement.
    prefix = source.splitlines()[loop.lineno - 1].encode('utf-8')[:loop.col_offset].decode('utf-8')
    if prefix.strip():
        return None
    names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    names.update(node.arg for node in ast.walk(tree) if isinstance(node, ast.arg))
    def fresh(base: str) -> str:
        while base in names:
            base += '_'
        names.add(base)
        return base
    builtins = fresh('_evolve_builtins')
    seen = fresh('_evolve_seen')
    complex_seen = fresh('_evolve_complex')
    value = loop.target.id
    result = loop.body[0].body[0].value.func.value.id
    values = loop.iter.id
    # JSON scalars cannot compare equal to JSON arrays or objects. Python's set
    # retains its numeric/bool equality rules; arrays/objects use list membership.
    statements = [
        f'import builtins as {builtins}',
        f'{seen} = {builtins}.set()',
        f'{complex_seen} = []',
        f'for {value} in {values}:',
        f'    if {builtins}.type({value}) in ({builtins}.str, {builtins}.int, {builtins}.float, {builtins}.bool, {builtins}.type(None)):',
        f'        if {value} not in {seen}:',
        f'            {seen}.add({value})',
        f'            {result}.append({value})',
        '    else:',
        f'        if {value} not in {complex_seen}:',
        f'            {complex_seen}.append({value})',
        f'            {result}.append({value})',
    ]
    newline = '\r\n' if '\r\n' in source else '\n'
    return (newline + prefix).join(statements)


def generate_candidates(source: str, *, max_candidates: int = 20,
                        limits: Limits = Limits(), input_domain: str | None = None) -> list[Candidate]:
    """Return up to 100 deterministic, single-site proposals in AST traversal order.

    Inputs and outputs are checked against the engine's source and AST limits.
    No candidate is executed; an empty list means no applicable proposal. Invalid
    inputs and invalid candidate limits raise ValueError. The existing engine's
    random destructive `mutate` API is deliberately not changed by this module.

    input_domain='json' explicitly opts into an ordered-unique proposal for a
    list containing only recursively composed exact JSON builtins: None, bool,
    int, finite float, str, list, and dict with str keys. No subclasses, NaNs,
    cycles or custom equality are supported. It assumes normal Python builtins
    and no introspection, tracing, or resource-sensitive behavior. This is a
    caller assertion, not runtime validation or verification; other inputs may
    behave differently. The proposal accelerates scalar duplicates, not arrays
    or objects, which remain linear scans. All candidates remain unverified.
    """
    if input_domain is not None and (type(input_domain) is not str or input_domain != 'json'):
        raise ValueError("input_domain must be None or 'json'")
    if type(max_candidates) is not int or not 1 <= max_candidates <= 100:
        raise ValueError("max_candidates must be an integer from 1 to 100")
    tree = _parse(source, limits)
    # AST columns are UTF-8 byte offsets, not Python string indices.
    lines = source.encode("utf-8").splitlines(keepends=True)
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line))
    original = source.encode("utf-8")
    candidates: list[Candidate] = []
    ordered_loops = {}
    if input_domain == 'json':
        for function in tree.body:
            loop = _ordered_unique_loop(function)
            if loop is not None:
                replacement = _ordered_unique_replacement(loop, source, tree)
                if replacement is not None:
                    ordered_loops[id(loop)] = replacement
    for node in ast.walk(tree):
        if id(node) in ordered_loops:
            strategy, replacement, target = 'ordered_unique_json', ordered_loops[id(node)], node
        else:
            proposal = _replacement(node)
            if proposal is None:
                continue
            strategy, replacement = proposal
            target = node.iter if strategy == "loop_literal_list_to_tuple" else node
        start = offsets[target.lineno - 1] + target.col_offset
        end = offsets[target.end_lineno - 1] + target.end_col_offset
        result = (original[:start] + replacement.encode("utf-8") + original[end:]).decode("utf-8")
        if result == source:
            continue
        try:
            _parse(result, limits)
        except ValueError:
            # A replacement may exceed a caller's tight bounds.
            continue
        diff = "".join(difflib.unified_diff(source.splitlines(keepends=True),
                                            result.splitlines(keepends=True),
                                            fromfile="original", tofile="candidate"))
        candidates.append(Candidate(result, strategy, diff,
                                    hashlib.sha256(result.encode("utf-8")).hexdigest()))
        if len(candidates) == max_candidates:
            break
    return candidates
