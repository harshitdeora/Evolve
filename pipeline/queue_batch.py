"""Opt-in trusted queue adapter for one explicitly configured local batch.

The queue carries only a fixed dispatch marker; all experiment inputs and the
runner come from trusted caller configuration, not the job payload.
"""
from __future__ import annotations

from database.store import Store
from database.worker import Lease
from pipeline.experiment import MAX_CANDIDATES, _reference_cases, _runner_config, _text, run_batch
from sandbox import DockerRunner
from validation.coordinator import MAX_SOURCE_BYTES

BATCH_HANDLER = "local_batch_v1"


def make_batch_handler(store: Store, run_id: str, job_key: str, repository: str,
                       baseline_commit: str, sources: dict, cases: list,
                       runner: DockerRunner, *, max_candidates: int = MAX_CANDIDATES,
                       input_domain: str | None = None):
    """Bind one job identity to caller-supplied inert inputs and references.

    The caller must serialize all relevant pipeline and immune-memory writers,
    including across lease expiry, and reconcile interruptions before retrying.
    """
    if not isinstance(store, Store) or type(runner) is not DockerRunner:
        raise ValueError("Store and DockerRunner required")
    for value in (run_id, job_key, repository, baseline_commit):
        _text(value)
    if type(sources) is not dict or len(sources) != 1:
        raise ValueError("exactly one target source required")
    path, source = next(iter(sources.items()))
    _text(path)
    if type(source) is not str or not source or len(source.encode('utf-8')) > MAX_SOURCE_BYTES:
        raise ValueError("invalid source")
    if type(max_candidates) is not int or not 1 <= max_candidates <= MAX_CANDIDATES:
        raise ValueError("invalid candidate limit")
    if input_domain not in (None, 'json'):
        raise ValueError("invalid input domain")
    detached_sources = {path: source}
    detached_cases = _reference_cases(cases)
    # Validate configuration now as well as at execution. Do not accept a runner
    # implementation or configuration supplied by the queue.
    DockerRunner(**_runner_config(runner))

    def handle(payload: dict, lease: Lease) -> dict:
        if (type(payload) is not dict or payload != {"handler": BATCH_HANDLER}
                or lease.store is not store or lease.run_id != run_id or lease.key != job_key):
            raise ValueError("unexpected batch job")
        if not lease.renew():
            raise RuntimeError("lease lost before batch")
        run_batch(store, run_id, repository, baseline_commit, detached_sources,
                  detached_cases, runner, max_candidates=max_candidates, input_domain=input_domain)
        # The actual result remains in the batch checkpoint, not duplicated in jobs.
        return {"checkpoint": "pipeline.batch.complete", "verified": False, "eligible": False}

    return handle
