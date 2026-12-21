"""Recognize integer reductions and generate only fixed implementations."""

import ast
import difflib
import hashlib
import random
import statistics
from dataclasses import asdict

from sandbox import DockerRunner
from verification.equivalence import check_equivalence

NAMES = ["Baseline", "Native sum", "Cached reduction", "Distinct values", "Combined reduction"]


def find(source):
    tree = ast.parse(source)
    for f in tree.body:
        if not isinstance(f, ast.FunctionDef) or f.decorator_list or getattr(f, "type_params", None):
            continue
        a = f.args
        if (
            a.posonlyargs
            or a.vararg
            or a.kwarg
            or a.defaults
            or a.kwonlyargs
            or len(a.args) not in (1, 2)
            or f.name.startswith("_")
            or sum(getattr(g, "name", "") == f.name for g in tree.body) != 1
        ):
            continue
        body = f.body
        if (
            isinstance(body[0], ast.Expr)
            and isinstance(body[0].value, ast.Constant)
            and isinstance(body[0].value.value, str)
        ):
            body = body[1:]
        if len(body) != 3 or not isinstance(body[0], ast.Assign) or not isinstance(body[1], ast.For):
            continue
        init, loop, _ = body
        if not isinstance(init.targets[0], ast.Name) or not isinstance(loop.target, ast.Name):
            continue
        acc, item = init.targets[0].id, loop.target.id
        args = [p.arg for p in a.args]
        names = args + [acc, item]
        if len(set(names)) != len(names) or set(names) & {
            "range",
            "sum",
            "_ev",
            "_part",
            "_cached",
            "__debug__",
        }:
            continue
        x = args[0]
        repeated = len(args) == 2
        iterable = f"range({args[1]})" if repeated else x
        operand = f"sum({x})" if repeated else item
        model = f"{acc} = 0\nfor {item} in {iterable}:\n    {acc} += {operand}\nreturn {acc}"
        if [ast.dump(n) for n in body] != [ast.dump(n) for n in ast.parse(model).body]:
            continue
        if repeated and f.name in ("range", "sum"):
            continue
        return f, args, model, body


def alternatives(args, model):
    x = args[0]
    pre = "import builtins as _ev\n"
    if len(args) == 2:
        count = args[1]
        count_expr = f"_ev.max(0, {count})"
        return [
            model,
            pre + f"return _ev.sum({x}) * {count_expr}",
            pre + f"_cached = _ev.sum({x})\nreturn _ev.sum(_cached for _part in _ev.range({count}))",
            pre + f"return _ev.sum(_ev.set({x})) * {count_expr}",
            pre + f"if {count} <= 0:\n    return 0\n_cached = _ev.sum({x})\nreturn _cached * {count}",
        ]
    return [
        model,
        pre + f"return _ev.sum({x})",
        pre
        + f"return _ev.sum(_ev.sum({x}[_part:_part+128]) for _part in _ev.range(0, _ev.len({x}), 128))",
        pre + f"return _ev.sum(_ev.set({x}))",
        pre
        + f"if _ev.len({x}) < 128:\n    return _ev.sum({x})\nreturn _ev.sum(_ev.sum({x}[_part:_part+128]) for _part in _ev.range(0, _ev.len({x}), 128))",
    ]


def proposal(job, index):
    source = job["source"]
    f, args, model, body = find(source)
    statements = alternatives(args, model)[index]
    strategy = NAMES[index]
    if index == 3 and job.get("expression") and len(args) == 2:
        expr = job["expression"]
        proof = check_equivalence("x*y", expr, {"x": (-(10**15), 10**15), "y": (0, 10**6)})
        if len(expr) > 80 or proof.status != "equivalent":
            raise ValueError("Model expression rejected")
        # Rebuild only the solver's arithmetic subset. Never execute model text.
        parsed = ast.parse(expr, mode="eval")
        for n in ast.walk(parsed):
            if isinstance(n, ast.Name):
                n.id = {"x": "_total", "y": "_count"}[n.id]
        if set(args) & {"_total", "_count"}:
            raise ValueError("Reserved name")
        statements = (
            f"import builtins as _ev\n_total = _ev.sum({args[0]})\n"
            f"_count = _ev.max(0, {args[1]})\nreturn " + ast.unparse(parsed.body)
        )
        strategy = "Local model expression"
    code = "def total(" + ", ".join(args) + "):\n    " + statements.replace("\n", "\n    ") + "\n"
    lines = source.splitlines(True)
    offset = body[0].lineno - 1
    indent = lines[offset][: body[0].col_offset]
    if indent.strip() or not indent:
        raise ValueError("Expected multiline body")
    newline = "\r\n" if "\r\n" in source else "\n"
    replacement = indent + statements.replace("\n", newline + indent) + newline
    updated = "".join(lines[:offset]) + replacement + "".join(lines[f.end_lineno :]) if index else source
    expected = ast.parse(source)
    node = next(n for n in expected.body if n.lineno == f.lineno)
    node.body[-3:] = ast.parse(code).body[0].body
    if ast.dump(expected) != ast.dump(ast.parse(updated)):
        raise ValueError("Unsafe edit")
    diff = "".join(
        difflib.unified_diff(lines, updated.splitlines(True), "a/" + job["path"], "b/" + job["path"])
    )
    return {"strategy": strategy, "body": code, "updated": updated, "diff": diff}


HARNESS = """
def probe(req):
    import time, tracemalloc
    if req[0]=='test':
        args = req[1]
        return [total(*args), args]
    values = list(range(req[1]))
    args = [values, 32] if req[3] else [values]
    expected = req[1]*(req[1]-1)//2*(32 if req[3] else 1)
    times = []
    total(*args)
    for _ in range(req[2]):
        start = time.perf_counter_ns()
        value = total(*args)
        times.append((time.perf_counter_ns()-start)/1000)
        if value != expected:
            raise ValueError('Wrong benchmark value')
    tracemalloc.start()
    total(*args)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    return [times,peak]
"""


def measure(job, index, image):
    variant = proposal(job, index)
    repeated = len(find(job["source"])[1]) == 2
    rng = random.Random(job.get("seed", 131))
    values = [[], [1, 1], [-1, 2, -1], [2**40, -(2**40), 1], list(range(257)), [0] * 512]
    values += [[rng.randint(-50, 50) for _ in range(rng.randrange(90))] for _ in range(60)]
    cases = job.get("replay", []) + [
        [v, [0, 3, -2, 1, 32][i % 5]] if repeated else [v] for i, v in enumerate(values)
    ]
    result = {
        "strategy": variant["strategy"],
        "diff": variant["diff"],
        "tests": len(cases),
        "samples": [],
        "sha256": hashlib.sha256(variant["updated"].encode()).hexdigest(),
    }
    if repeated and index in (1, 4):
        result["proof"] = dict(
            **asdict(check_equivalence("x*y+x", "x*(y+1)", {"x": (-(10**15), 10**15), "y": (0, 10**6)})),
            scope="Induction step only: x*y+x = x*(y+1), |x| ≤ 10^15, 0 ≤ y ≤ 10^6",
        )
    if index == 3 and job.get("expression"):
        result["proof"] = dict(
            **job["modelProof"], scope="Generated arithmetic vs x*y for |x| ≤ 10^15 and 0 ≤ y ≤ 10^6"
        )
    runner = DockerRunner(image, "probe", 30, cpu=job.get("cpu", 1), ram=job.get("ram", 256))
    code = variant["body"] + HARNESS
    observations = runner.run(code, [["test", case] for case in cases])
    for case, obs in zip(cases, observations, strict=True):
        expected = sum(case[0]) * (max(case[1], 0) if repeated else 1)
        if obs.output != [expected, case]:
            return dict(result, failure={"input": case, "expected": expected, "observed": obs.output})
    sizes = [256, 2048, 6144]
    for n, obs in zip(
        sizes, runner.run(code, [["bench", n, job["samples"], repeated] for n in sizes]), strict=True
    ):
        raw, peak = obs.output
        med = statistics.median(raw)
        result["samples"].append(
            {
                "size": n,
                "us": med,
                "raw": raw,
                "peak": peak,
                "mad": statistics.median(abs(t - med) for t in raw),
            }
        )
    return result
