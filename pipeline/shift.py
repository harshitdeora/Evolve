"""Evaluate only closed templates in restricted containers."""

import ast
import difflib
import hashlib
import json
import keyword
import math
import random
import re
import statistics
import sys
from dataclasses import asdict

from discovery import rank_sources
from mutations.strategies import _ordered_unique_loop, generate_candidates
from pipeline import assets, totals
from pipeline.analysis import populations, predict
from sandbox import DockerRunner, SandboxError
from selection.pareto import Candidate, Objective, select
from verification.equivalence import check_equivalence

IMAGE = "python@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016"


def discover(source):
    if len(source.encode()) > 100000 or not source.isascii() or "\r" in source.replace("\r\n", ""):
        return {}
    if any(re.search(r"coding[:=]", line) for line in source.splitlines()[:2]):
        return {}
    tree = ast.parse(source)
    matches = [f for f in tree.body if _ordered_unique_loop(f) and not getattr(f, "type_params", ())]
    if len(matches) != 1:
        return {}
    f = matches[0]
    if sum(getattr(n, "name", None) == f.name for n in tree.body) != 1:
        return {}
    # The probe and all builtins it references must remain outside the function namespace.
    if f.name.startswith("_") or f.name in dir(__import__("builtins")):
        return {}
    return {"name": f.name, "start": f.lineno - 1, "end": f.end_lineno}


def proposals(job):
    if job.get("kind") == "total":
        return [totals.proposal(job, i) for i in range(5 if job.get("generations") == 2 else 4)]
    source, path = job["source"], job["path"]
    target = discover(source)
    if not target:
        raise ValueError("Unsupported target")
    lines = source.splitlines(True)
    start, end = target["start"], target["end"]
    original = "".join(lines[start:end])
    (f,) = ast.parse(original).body
    loop = _ordered_unique_loop(f)
    x, item, out = loop.iter.id, loop.target.id, loop.body[0].test.comparators[0].id
    for name in (f.name, x, item, out):
        if not name.isidentifier() or keyword.iskeyword(name) or name in ("_ev", "__debug__"):
            raise ValueError("Unsupported identifier")
    # Rebuild from identifiers, never splice repository statements into executable code.
    prefix = f"def {f.name}({x}):\n    {out} = []\n"
    tail = (
        f"    for {item} in {x}:\n        if {item} not in {out}:\n"
        f"            {out}.append({item})\n    return {out}\n"
    )
    baseline = prefix + tail
    if isinstance(f.body[0], ast.Expr):
        f.body.pop(0)
    if ast.dump(f) != ast.dump(ast.parse(baseline).body[0]):
        raise ValueError("Unexpected baseline")
    fast = generate_candidates(baseline, input_domain="json")[0].source
    fallback = (
        f"    import builtins as _ev\n    try:\n        return _ev.list(_ev.dict.fromkeys({x}))\n"
        "    except _ev.TypeError:\n        pass\n"
    )
    alternatives = [
        ("Baseline", baseline),
        ("Scalar index", fast),
        ("Dictionary fast path", prefix + fallback + tail),
        ("Sorted unique", prefix + f"    import builtins as _ev\n    return _ev.sorted(_ev.set({x}))\n"),
    ]
    if job.get("generations") == 2:
        # Recombine the dictionary parent's scalar path and the indexed
        # parent's fallback. No previously persisted source is executed.
        hybrid = prefix + fallback + "".join(fast.splitlines(True)[2:])
        alternatives.append(("Hybrid index", hybrid))
    variants = []
    for strategy, body in alternatives:
        proposed = ast.parse(body).body[0]
        tree = ast.parse(source)
        node = next(n for n in tree.body if getattr(n, "lineno", 0) == start + 1)
        if isinstance(node.body[0], ast.Expr):
            proposed.body.insert(0, node.body[0])
        node.body = proposed.body
        replacement = ast.unparse(node) + "\n"
        if "\r\n" in original:
            replacement = replacement.replace("\n", "\r\n")
        updated = source if not variants else "".join(lines[:start]) + replacement + "".join(lines[end:])
        if ast.dump(ast.parse(updated)) != ast.dump(tree):
            raise ValueError("Patch changed surrounding statements")
        diff = "".join(difflib.unified_diff(lines, updated.splitlines(True), "a/" + path, "b/" + path))
        variants.append({"strategy": strategy, "diff": diff, "body": body, "updated": updated})
    return variants


HARNESS = """
def _probe(args):
    import time, tracemalloc
    fn = globals()['TARGET']
    if args[0] == 'test':
        value = args[1]
        try:
            return [fn(value), value]
        except Exception as exc:
            return [type(exc).__name__, value]
    values = list(range(args[1])) * 2
    fn(values)
    samples = []
    for _ in range(args[2]):
        begin = time.perf_counter_ns()
        result = fn(values)
        samples.append((time.perf_counter_ns()-begin)/1000)
        if result != list(range(args[1])):
            return None
    tracemalloc.start()
    result = fn(values)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    return [samples, peak]
"""


def measure(job, index):
    if job.get("kind") in ("asset", "compact"):
        return assets.measure(job, index, IMAGE)
    if job.get("kind") == "total":
        return totals.measure(job, index, IMAGE)
    variant = proposals(job)[index]
    name = discover(job["source"])["name"]
    if index == 4 and any("failure" in job["rows"][i] for i in (1, 2)):
        raise ValueError("Crossover requires passing parents")
    code = variant["body"] + "\n" + HARNESS.replace("TARGET", name)
    rng = random.Random(job.get("seed", 131))
    cases = [[], [2, 1, 2], [[1], {}, [1]], [True, 1, 0.0, False], ["a", None, "a"], [{}, False, {}, 0]]
    cases += [rng.choices([1, 2, True, None, {}, [0], "x", 3.5], k=rng.randrange(30)) for _ in range(60)]
    cases = job.get("replay", []) + cases
    runner = DockerRunner(IMAGE, "_probe", 30, cpu=job.get("cpu", 1), ram=job.get("ram", 256))
    observed = runner.run(code, [["test", v] for v in cases])
    result = {
        "strategy": variant["strategy"],
        "diff": variant["diff"],
        "tests": len(cases),
        "samples": [],
        "sha256": hashlib.sha256(variant["updated"].encode()).hexdigest(),
    }
    for case, obs in zip(cases, observed, strict=True):
        expected = [v for i, v in enumerate(case) if v not in case[:i]]
        if json.dumps(obs.output) != json.dumps([expected, case]):
            return dict(result, failure={"input": case, "expected": expected, "observed": obs.output})
    sizes = (128, 1024, 3072)
    benchmarks = runner.run(code, [["bench", n, job["samples"]] for n in sizes])
    for n, observation in zip(sizes, benchmarks, strict=True):
        times, peak = observation.output
        if (
            len(times) != job["samples"]
            or any(t <= 0 or not math.isfinite(t) for t in times)
            or peak <= 0
        ):
            raise ValueError("Invalid measurement")
        med = statistics.median(times)
        result["samples"].append(
            {
                "size": n * 2,
                "us": med,
                "peak": peak,
                "raw": times,
                "mad": statistics.median(abs(t - med) for t in times),
            }
        )
    return result


def judge(job):
    rows = job["rows"]
    artifact = job.get("kind") in ("asset", "compact")
    sizes = assets.validate(job) if artifact else (256, 2048, 6144)
    variants = rows if artifact else proposals(job)
    if len(rows) != len(variants) or "failure" in rows[0]:
        raise ValueError("Missing evidence")
    for index, (row, variant) in enumerate(zip(rows, variants, strict=True)):
        if not artifact and (
            row["sha256"] != hashlib.sha256(variant["updated"].encode()).hexdigest()
            or row["diff"] != variant["diff"]
            or row["strategy"] != variant["strategy"]
            or row["tests"] != 66 + len(job.get("replay", []))
        ):
            raise ValueError("Checkpoint does not match snapshot")
        if "failure" in row:
            continue
        for n, sample in zip(sizes[index] if artifact else sizes, row["samples"], strict=True):
            raw = sample["raw"]
            if (
                len(raw) != job["samples"]
                or sample["size"] != n
                or any(t <= 0 or not math.isfinite(t) for t in raw)
                or sample["peak"] <= 0
                or sample["us"] != statistics.median(raw)
                or sample["mad"] != statistics.median(abs(t - sample["us"]) for t in raw)
            ):
                raise ValueError("Inconsistent benchmark record")
    points = []
    for i, row in enumerate(rows):
        if "failure" in row:
            continue
        worst = row["samples"][-1]
        metrics = {"speed": worst["us"], "memory": worst["peak"]}
        if job.get("kind") == "compact":
            metrics["bytes"] = worst["size"]
        if artifact:
            metrics["size"] = worst["packed"]
        points.append(Candidate(str(i), metrics, {"cases": "pass"}, {"bench": "pass"}))
    front = select(
        points,
        baseline="0",
        capacity=len(rows),
        objectives=[Objective(k, "min") for k in points[0].measurements],
        correctness_required=["cases"],
        quality_required=["bench"],
    ).fronts[0]
    metric = {"speed": "us", "memory": "peak", "size": "packed", "bytes": "size"}[job["objective"]]

    def improved(i):
        if artifact:
            last = rows[i]["samples"][-1]
            if job.get("kind") == "compact":
                if last["size"] >= rows[0]["samples"][-1]["size"]:
                    return False
                if metric == "size":
                    return True
            elif last["packed"] >= last["size"]:
                return False
            if metric == "packed":
                return last["packed"] < rows[0]["samples"][-1]["packed"]
        for a, b in zip(rows[0]["samples"], rows[i]["samples"]):
            noise = 3 * (a["mad"] + b["mad"]) if metric == "us" else 0
            if a[metric] - b[metric] <= max(noise, a[metric] * 0.05):
                return False
        return True

    winners = [int(i) for i in front if i != "0" and improved(int(i))]
    forecasts = [
        {"strategy": row["strategy"], "fit": predict(row["samples"])}
        for row in rows
        if "failure" not in row
    ]
    return {
        "forecasts": forecasts,
        "islands": populations(rows),
        "front": list(map(int, front)),
        "winner": min(winners, key=lambda i: rows[i]["samples"][-1][metric], default=None),
    }


if __name__ == "__main__":
    job = json.load(sys.stdin)
    stage = job["stage"]
    if stage == "scan":
        source = job["source"]
        output = discover(source)
        if output:
            output["kind"] = "unique"
        if (
            len(source.encode()) <= 100000
            and source.isascii()
            and not any("coding" in l for l in source.splitlines()[:2])
        ):
            total = totals.find(source)
            if total and (not output or job.get("kind") == "total"):
                output = {
                    "name": total[0].name,
                    "start": total[0].lineno - 1,
                    "kind": "total",
                    "repeated": len(total[1]) == 2,
                }
                job["kind"] = "total"
        if job.get("kind") in ("unique", "total") and output.get("kind") != job["kind"]:
            output = {}
        if output:
            proposals(job)
    elif stage == "rank":
        functions = []
        scanned = 0
        for path, source in job["sources"].items():
            try:
                ranked = rank_sources({path: source})
                functions.extend(asdict(c) for c in ranked.candidates)
                scanned += 1
            except (ValueError, RecursionError):
                continue
        functions.sort(key=lambda c: (-c["static_score"], c["path"], c["line"]))
        output = {"scanned": scanned, "functions": len(functions), "top": functions[:10]}
    elif stage == "proof":
        output = asdict(check_equivalence(job["left"], job["right"], job["bounds"]))
    elif stage == "judge":
        output = judge(job)
    else:
        try:
            output = measure(job, int(stage))
        except SandboxError:
            # Reserved exit code for transient infrastructure failures.
            sys.exit(75)
    print(json.dumps(output, allow_nan=False))
