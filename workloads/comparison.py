"""Compare caller-supplied measurements for a specific workload fingerprint."""

from benchmarks.summary import Measurements, compare
from .definitions import Workload


def compare_observations(workload, baseline, candidate, *, max_relative_mad=0.05,
                         max_relative_range=0.20):
    """Use benchmark heuristics without running or independently verifying anything.

    Both records must explicitly identify this exact workload by its fingerprint.
    Environment, unit, provenance and observation authenticity remain caller claims.
    """
    if not isinstance(workload, Workload):
        raise ValueError("workload must be a Workload")
    if not isinstance(baseline, Measurements) or not isinstance(candidate, Measurements):
        raise ValueError("baseline and candidate must be Measurements")
    if baseline.workload != workload.fingerprint or candidate.workload != workload.fingerprint:
        raise ValueError("measurement workload must match the workload fingerprint")
    return compare(baseline, candidate, max_relative_mad=max_relative_mad,
                   max_relative_range=max_relative_range)
