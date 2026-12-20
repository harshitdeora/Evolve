"""Plan durable recovery identities from actual pipeline preparation, without execution.

This module does not fence run_batch or DockerRunner and cannot make either safe
for automatic retry. All database writers must be serialized by the caller.
"""
from __future__ import annotations

import hashlib
import json
import re

from database.store import Store
from pipeline.experiment import _checkpoint, _reference_cases, _runner_config, prepare
from sandbox import DockerRunner
from sandbox.recovery import DockerRecovery


def prepare_recovery_plan(store: Store, recovery: DockerRecovery, run_id: str,
                          repository: str, baseline_commit: str, sources: dict,
                          cases: list, runner: DockerRunner, *, max_candidates: int = 4,
                          input_domain: str | None = None) -> dict:
    """Bind pipeline preparation and independent reference assertions to reservations.

    This is inert planning only: it must not be interpreted as execution authority,
    verification, a guarantee of quiescence, or an automatic-retry mechanism.
    """
    if not isinstance(store, Store) or type(recovery) is not DockerRecovery or type(runner) is not DockerRunner:
        raise ValueError('Store, DockerRecovery and DockerRunner required')
    if type(run_id) is not str or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', run_id):
        raise ValueError('invalid recovery run id')
    if type(max_candidates) is not int or not 1 <= max_candidates <= 4:
        raise ValueError('invalid candidate limit')
    if type(sources) is not dict or len(sources) != 1:
        raise ValueError('exactly one source required')
    detached = _reference_cases(cases)
    runner_config = _runner_config(runner)
    DockerRunner(**runner_config)
    if runner.docker_host != recovery.host or runner.docker_executable != recovery.executable:
        raise ValueError('runner and recovery endpoint or executable differ')
    prepared = prepare(store, run_id, repository, baseline_commit, sources,
                       max_files=1, max_candidates=max_candidates, input_domain=input_domain)
    candidates = [candidate['id'] for candidate in prepared['candidates']]
    config = {'version': 1, 'repository': repository, 'baseline_commit': baseline_commit,
              'snapshot_hash': prepared['snapshot_hash'], 'candidate_ids': candidates,
              'candidate_hashes': [candidate['source_hash'] for candidate in prepared['candidates']],
              'max_candidates': max_candidates, 'input_domain': input_domain,
              'runner': runner_config,
              'cases': [{'case_id': case.case_id, 'input': case.input,
                         'expected': case.expected, 'evidence': case.evidence} for case in detached]}
    _checkpoint(store, run_id, 'pipeline.recovery_plan.input', config)
    binding = hashlib.sha256(json.dumps(config, sort_keys=True, ensure_ascii=True,
                                        allow_nan=False, separators=(',', ':')).encode('ascii')).hexdigest()
    reservations = recovery.plan_batch(run_id, candidates, binding) if candidates else []
    # States may advance independently; only the immutable identity projection belongs
    # in the pipeline checkpoint. A missing checkpoint after a crash is reconciled by
    # re-reading the recovery plan, never by allocating another set of identities.
    identities = [{k: item[k] for k in ('candidate', 'phase', 'invocation', 'name')}
                  for item in reservations]
    _checkpoint(store, run_id, 'pipeline.recovery_plan.identities',
                {'binding': binding, 'reservations': identities})
    return {'prepared': prepared, 'reservations': reservations, 'binding': binding,
            'sampled': False, 'trusted': False, 'verified': False, 'eligible': False}
