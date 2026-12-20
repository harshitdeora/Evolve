"""Opt-in sequential benchmarks of an actual checkpointed sampled batch."""
from __future__ import annotations

from benchmarks.summary import Measurements, compare
from immune.differential import _snapshot
from pipeline.experiment import (MAX_CANDIDATES, _checkpoint, _id, _same, _text,
                                 benchmark, run_batch)


def run_batch_benchmark(store, run_id, repository, baseline_commit, sources, cases,
                        runner, inputs, *, max_candidates=MAX_CANDIDATES,
                        input_domain=None, warmups=1, samples=5,
                        max_relative_mad=0.05, max_relative_range=0.20,
                        scenario_id="default"):
    """Sample a bounded batch, then benchmark matches; serialize and reconcile retries.

    Benchmark completions are replayed individually, but interrupted Docker calls
    may have occurred even when their checkpoint is missing. No result promotes a
    candidate or establishes correctness.
    """
    _text(scenario_id)
    if type(inputs) is not list or not inputs:
        raise ValueError("nonempty bounded inputs required")
    detached = _snapshot(inputs)
    for value, low, high in ((warmups, 0, 20), (samples, 5, 100)):
        if type(value) is not int or not low <= value <= high:
            raise ValueError("invalid benchmark count")
    placeholder = Measurements("validation", "validation", "seconds", "parent clock", (), (1,) * 5)
    compare(placeholder, placeholder, max_relative_mad=max_relative_mad,
            max_relative_range=max_relative_range)

    batch = run_batch(store, run_id, repository, baseline_commit, sources, cases,
                      runner, max_candidates=max_candidates, input_domain=input_domain)
    candidates = batch["prepared"]["candidates"]
    results = batch["results"]
    if len(candidates) != len(results):
        raise ValueError("batch result conflicts with prepared candidates")
    for candidate, result in zip(candidates, results):
        sampled = store.stage_result(run_id, "pipeline.sample." + candidate["id"] + ".complete")
        if (not isinstance(result, dict) or result.get("candidate_id") != candidate["id"]
                or result.get("status") not in ("sampled_match", "baseline_mismatch", "candidate_mismatch")
                or result.get("sampled") is not True or result.get("trusted") is not False
                or result.get("verified") is not False or result.get("eligible") is not False
                or not _same(result, sampled)):
            raise ValueError("batch result conflicts with sampled evidence")

    key = "pipeline.batch_benchmark." + _id(scenario_id)
    config = {"scenario_id": scenario_id, "candidate_ids": [c["id"] for c in candidates],
              "inputs": detached, "warmups": warmups, "samples": samples,
              "max_relative_mad": max_relative_mad, "max_relative_range": max_relative_range}
    _checkpoint(store, run_id, key + ".input", config)
    measurements = []
    skipped = []
    for candidate, result in zip(candidates, results):
        if result["status"] != "sampled_match":
            skipped.append({"candidate_id": candidate["id"], "status": result["status"]})
            continue
        measurements.append(benchmark(store, run_id, candidate["id"], sources[candidate["path"]],
                                      candidate["source"], detached, runner, warmups=warmups,
                                      samples=samples, max_relative_mad=max_relative_mad,
                                      max_relative_range=max_relative_range, scenario_id=scenario_id))
    outcome = {"measurements": measurements, "skipped": skipped,
               "sampled": batch["sampled"], "trusted": False, "verified": False, "eligible": False}
    return _checkpoint(store, run_id, key + ".complete", outcome)
