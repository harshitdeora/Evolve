"""Compare parent-clock durations of fresh DockerRunner invocations.

This measures the complete runner call, including container startup, input/output,
protocol handling and teardown, not just the function. Startup can dominate.
Candidate code can influence the in-container protocol and whether a run succeeds;
no candidate-reported timing is used as a measurement. This is neither an
independent correctness check nor a promotion or security decision.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import time

from benchmarks.summary import Comparison, Measurements, compare
from sandbox import DockerRunner


@dataclass(frozen=True)
class ContainerBenchmark:
    """Raw seconds and a noise-aware comparison; warmups are not samples."""

    baseline: Measurements
    candidate: Measurements
    comparison: Comparison
    baseline_source_sha256: str
    candidate_source_sha256: str
    image: str
    function: str
    timeout: float
    docker_host: str | None
    docker_executable: str | None = None


def run_comparison(baseline_source: str, candidate_source: str, inputs: list,
                   *, image: str, function: str, timeout: float = 10.0,
                   docker_host: str | None = None, warmups: int = 1,
                   samples: int = 5, max_relative_mad: float = 0.05,
                   max_relative_range: float = 0.20,
                   docker_executable: str | None = None) -> ContainerBenchmark:
    """Run alternating AB/BA pairs sequentially in fresh restricted containers.

    Counts are per variant: 0..20 warmups and 5..100 measured samples. Each
    invocation receives a fresh copy of the same JSON workload. The DockerRunner
    timeout (at most 60s), request/output limits and fixed resource restrictions
    apply per invocation; failure aborts the comparison rather than dropping a
    sample. The workload hash identifies JSON bytes, not semantic equivalence.
    Environment identity is limited to the provided image, Docker endpoint and
    optional executable path; host load, daemon version and other environmental
    conditions are not fixed.
    """
    for name, value, low, high in (("warmups", warmups, 0, 20),
                                    ("samples", samples, 5, 100)):
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f"{name} must be an integer between {low} and {high}")
    if not isinstance(baseline_source, str) or not isinstance(candidate_source, str):
        raise ValueError("sources must be strings")
    if not isinstance(inputs, list) or not inputs:
        raise ValueError("inputs must be a nonempty list")
    # Validate the runner configuration and both complete requests before doing
    # any external work, including the runner's one-megabyte request limit.
    runner_options = {'docker_host': docker_host}
    if docker_executable is not None:
        runner_options['docker_executable'] = docker_executable
    runner = DockerRunner(image, function, timeout, **runner_options)
    try:
        workload = json.dumps(inputs, allow_nan=False, separators=(',', ':'),
                              ensure_ascii=True).encode('utf-8')
        for source in (baseline_source, candidate_source):
            request = json.dumps({'source': source, 'function': function, 'inputs': inputs},
                                 allow_nan=False, separators=(',', ':')).encode('utf-8')
            if len(request) > 1024 * 1024:
                raise ValueError('request exceeds limit')
        source_hashes = tuple(hashlib.sha256(source.encode('utf-8')).hexdigest()
                              for source in (baseline_source, candidate_source))
    except (TypeError, ValueError, UnicodeError, OverflowError) as exc:
        raise ValueError('sources and inputs must fit a JSON request') from exc
    # Validate comparison thresholds before starting any containers.
    placeholder = Measurements('validation', 'validation', 'seconds', 'parent monotonic clock', (), (1,) * 5)
    compare(placeholder, placeholder, max_relative_mad=max_relative_mad,
            max_relative_range=max_relative_range)

    measurements = [[[], []], [[], []]]  # variant, warmup/sample
    sources = (baseline_source, candidate_source)
    for pair in range(warmups + samples):
        for variant in ((0, 1) if pair % 2 == 0 else (1, 0)):
            invocation_inputs = json.loads(workload)
            start = time.monotonic_ns()
            runner.run(sources[variant], invocation_inputs)
            elapsed = (time.monotonic_ns() - start) / 1_000_000_000
            if elapsed <= 0:
                raise RuntimeError('monotonic clock did not advance')
            measurements[variant][int(pair >= warmups)].append(elapsed)

    workload_id = 'sha256:' + hashlib.sha256(workload).hexdigest()
    environment_config = {'image': image, 'docker_host': docker_host}
    if docker_executable is not None:
        environment_config['docker_executable'] = docker_executable
    environment = json.dumps(environment_config, sort_keys=True)
    records = tuple(Measurements(workload_id, environment, 'seconds',
                                 'parent monotonic clock; complete DockerRunner.run',
                                 tuple(values[0]), tuple(values[1]))
                    for values in measurements)
    result = compare(*records, max_relative_mad=max_relative_mad,
                     max_relative_range=max_relative_range)
    return ContainerBenchmark(*records, result, *source_hashes, image, function,
                              timeout, docker_host, docker_executable)
