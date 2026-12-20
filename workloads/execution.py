"""Run one deterministic integer-array scenario through the benchmark pipeline."""

from pipeline import benchmark
from .definitions import Workload


def measure_workload(store, run_id, candidate_id, baseline_source, candidate_source,
                     workload, runner, **benchmark_options):
    """Measure one array argument; results remain simulated and ineligible.

    The caller must establish that the function accepts a single integer array.
    A prior sampled match and all benchmark provenance checks are still required.
    """
    if not isinstance(workload, Workload):
        raise ValueError("workload must be a Workload")
    if 'scenario_id' in benchmark_options:
        raise ValueError("scenario identity is determined by workload fingerprint")
    return benchmark(store, run_id, candidate_id, baseline_source, candidate_source,
                     [list(workload.values)], runner,
                     scenario_id=workload.fingerprint, **benchmark_options)
