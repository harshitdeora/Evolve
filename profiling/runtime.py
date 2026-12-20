"""Bounded, advisory Python profiling using the restricted Docker runner.

All measurements and the protocol originate in the candidate's process and can
be forged. They are not suitable for validation, selection, or promotion.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from collections.abc import Sequence

from sandbox import DockerRunner, SandboxError

_MAX_CASES = 100
_MAX_FUNCTIONS = 20

# Host-owned code, but NOT isolated from the candidate in the Python process.
_HARNESS = r'''import cProfile, json, pstats, sys, time, tracemalloc
request = json.load(sys.stdin)
namespace = {"__name__": "candidate"}
exec(compile(request["source"], "<candidate>", "exec"), namespace)
function = namespace[request["function"]]
results = []
for value in request["inputs"]:
    profiler = cProfile.Profile()
    tracemalloc.start()
    start = time.perf_counter()
    profiler.enable()
    function(value)
    profiler.disable()
    seconds = time.perf_counter() - start
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    stats = pstats.Stats(profiler).stats
    top = sorted(stats.items(), key=lambda item: item[1][3], reverse=True)[:20]
    functions = [{"file": str(key[0])[:512], "line": key[1],
                  "name": str(key[2])[:512], "calls": value[1],
                  "self_seconds": value[2], "cumulative_seconds": value[3]}
                 for key, value in top]
    results.append({"output": {"peak_bytes": peak, "functions": functions},
                    "seconds": seconds})
json.dump(results, sys.stdout, allow_nan=False, separators=(',', ':'))
'''


@dataclass(frozen=True)
class ProfileReport:
    """One case's candidate-controlled, advisory measurements."""

    seconds: float
    peak_bytes: int
    functions: tuple[dict, ...]


class _ProfileRunner(DockerRunner):
    def _command(self, name: str) -> list[str]:
        command = super()._command(name)
        command[-1] = _HARNESS
        return command


def _nonnegative_number(value: object) -> bool:
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def _report(observation) -> ProfileReport:
    try:
        payload = observation.output
        if not isinstance(payload, dict) or set(payload) != {"peak_bytes", "functions"}:
            raise ValueError
        peak, functions = payload["peak_bytes"], payload["functions"]
        if type(peak) is not int or not 0 <= peak <= 256 * 1024 * 1024:
            raise ValueError
        if not isinstance(functions, list) or len(functions) > _MAX_FUNCTIONS:
            raise ValueError
        for item in functions:
            if not isinstance(item, dict) or set(item) != {
                "file", "line", "name", "calls", "self_seconds", "cumulative_seconds"
            }:
                raise ValueError
            if any(not isinstance(item[k], str) or len(item[k]) > 512 for k in ("file", "name")):
                raise ValueError
            if any(type(item[k]) is not int or item[k] < 0 for k in ("line", "calls")):
                raise ValueError
            if any(not _nonnegative_number(item[k]) for k in ("self_seconds", "cumulative_seconds")):
                raise ValueError
        if not _nonnegative_number(observation.seconds):
            raise ValueError
        return ProfileReport(observation.seconds, peak, tuple(dict(item) for item in functions))
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError) as exc:
        raise SandboxError("invalid profiling response") from exc


class PythonProfiler:
    """Profile a unary function in a fresh restricted container per request.

    The caller selects representative JSON cases; this class cannot establish
    their representativeness, correctness, or measurement integrity.
    """

    def __init__(self, image: str, function: str, timeout: float = 10.0, *, docker_host: str | None = None):
        self._runner = _ProfileRunner(image, function, timeout, docker_host=docker_host)

    def profile(self, source: str, inputs: Sequence[object]) -> list[ProfileReport]:
        if isinstance(inputs, (str, bytes)) or not isinstance(inputs, Sequence) or not 1 <= len(inputs) <= _MAX_CASES:
            raise ValueError("provide between 1 and 100 JSON cases")
        return [_report(observation) for observation in self._runner.run(source, inputs)]
