# Benchmark utilities

## Parent-clock container comparison

`benchmarks.container_bench.run_comparison` measures complete, sequential calls to `DockerRunner.run` using the host's `time.monotonic_ns()` clock. Each invocation uses a fresh restricted container. This is the actual container benchmark; it is not an isolated function-time benchmark. The measured duration includes container startup, request/protocol handling, execution, output handling and teardown. Startup and host/daemon load can dominate small workloads.

### Setup and invocation

Use Python 3.11+ and a working local Docker daemon, and provision a trusted Python image by immutable digest. Do not pull an unpinned image or treat the example historical digest as a current recommendation. The repository's documented smoke-test image is `python@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016`; provision it locally and confirm it is available to the daemon. On Windows Docker Desktop, set `EVOLVE_DOCKER_HOST` to `npipe:////./pipe/dockerDesktopLinuxEngine` when needed. For a different supported local endpoint, use the Docker endpoint appropriate to that environment; remote endpoints are rejected by the runner.

Run the real-daemon benchmark test from the repository root after setting `EVOLVE_DOCKER_IMAGE` to the locally provisioned digest-pinned image (and optionally `EVOLVE_DOCKER_HOST`):

```powershell
$env:EVOLVE_DOCKER_IMAGE = 'python@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016'
$env:EVOLVE_DOCKER_HOST = 'npipe:////./pipe/dockerDesktopLinuxEngine' # Windows Docker Desktop only, if needed
python -m unittest tests.benchmarks.test_container_bench -v
```

The test runs the same small function as both variants with zero warmups and five measured invocations per variant. If `EVOLVE_DOCKER_IMAGE` is absent, the real-daemon test is skipped; mocked tests are not evidence of real measurements. The function can also be used directly:

```python
from benchmarks.container_bench import run_comparison

result = run_comparison(
    baseline_source="def f(x): return x + 1",
    candidate_source="def f(x): return x + 1",
    inputs=[1, 2],
    image="python@sha256:<locally-provisioned-image-digest>",
    function="f",
    timeout=30,
    warmups=1,
    samples=5,
    # On Windows Docker Desktop, when needed:
    docker_host="npipe:////./pipe/dockerDesktopLinuxEngine",
)
print(result.baseline.samples, result.candidate.samples, result.comparison)
```

`warmups` is 0–20 per variant and `samples` is 5–100 per variant. The loop alternates AB/BA order by pair, executes sequentially, and gives each call a fresh JSON copy of the workload. A runner failure aborts the comparison; it is not silently dropped. The returned records include workload SHA-256, the image/endpoint identity, source hashes, warmup and sample durations in seconds, and the comparison. Keep raw results, full source revisions and environment details with any report; this utility does not persist them.

### Interpretation and limitations

The parent clock avoids relying on candidate-reported timing, but returned behavior and protocol outputs still come from candidate-controlled code. This benchmark is not an independent correctness check, proof of equivalence, security assessment, candidate eligibility decision, or evidence that an optimization is safe. Candidate code may influence whether the invocation succeeds and may forge outputs; benchmark results alone cannot establish correctness or performance. The sandbox has its own stated limitations (see `sandbox/README.md`).

Environment identity is only the image string and Docker endpoint supplied to the comparison. Host CPU/load, daemon and kernel versions, power/thermal state, background activity and other environmental factors are not controlled. Workload identity hashes serialized JSON bytes, not semantic equivalence. Equal identity strings are caller assertions. Container startup can obscure differences in the function under test. One alternating sequence is not a substitute for repeated independent, interleaved runs under controlled conditions.

The comparison's MAD and range thresholds are heuristics, not confidence intervals or statistical significance tests. Five samples are a minimum, not proof of adequate power. Drift, autocorrelation, selection bias, insufficient warmup and future variability can invalidate apparent differences. Strictly disjoint observed ranges are not proof of a true improvement; overlapping ranges are inconclusive, and a noisy result should not be presented as a win. No benchmark measurements or experimental claims are included here.

## External measurement summaries

The standard-library utility `benchmarks.summary` does not execute code, collect measurements, establish correctness, or validate a measurement's origin. For externally collected positive finite durations, create `Measurements` with nonempty workload, environment, unit and provenance strings plus separate warmup and sample sequences. Warmups are excluded from statistics; an empty list is allowed if explicitly stated, and at least five measured samples are required. Retain raw measurements and collection protocol elsewhere.

`summarize(record)` reports counts, median, median absolute deviation (MAD), MAD/median, range/median, minimum and maximum. `compare(baseline, candidate)` requires exactly matching workload, environment and unit strings. It applies default per-distribution limits MAD/median <= 0.05 and range/median <= 0.20 (configurable). A breach is `noisy`; otherwise disjoint ranges give `improvement` or `regression`, while overlapping/touching ranges are `inconclusive`. `median_change_fraction` is candidate/baseline - 1, so negative means faster. These outcomes do not imply safe or correct optimization. Do not invent measurements or experimental claims.
