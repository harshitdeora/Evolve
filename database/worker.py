"""Bounded, synchronous queue dispatch for explicitly registered trusted code only.

This is not a sandbox. See database/WORKER.md before using it.
"""
from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass
from typing import Any, Callable, Mapping

from database.store import Store


@dataclass(frozen=True)
class Lease:
    """Lease identity and cooperative renewal for a single handler invocation."""
    store: Store
    run_id: str
    key: str
    worker: str
    token: str
    lease_seconds: float
    clock: Callable[[], float]

    def renew(self) -> bool:
        return self.store.renew_job(
            self.run_id, self.key, self.worker, self.token, self.clock(), self.lease_seconds
        )


@dataclass(frozen=True)
class Outcome:
    run_id: str
    key: str
    status: str  # finished, rejected, handler_error, invalid_result, or lease_lost


Handler = Callable[[dict[str, Any], Lease], dict[str, Any]]


class QueueWorker:
    """Dispatch at most max_jobs claims per call; handlers run synchronously."""

    def __init__(self, store: Store, worker: str, handlers: Mapping[str, Handler],
                 lease_seconds: float, max_attempts: int,
                 clock: Callable[[], float] = time.time):
        if (not isinstance(worker, str) or not worker
                or isinstance(lease_seconds, bool) or not isinstance(lease_seconds, (int, float))
                or not math.isfinite(lease_seconds) or lease_seconds <= 0
                or type(max_attempts) is not int or max_attempts < 1
                or not callable(clock)):
            raise ValueError("invalid worker configuration")
        self.handlers = dict(handlers)
        if any(not isinstance(name, str) or not name or not callable(handler)
               for name, handler in self.handlers.items()):
            raise ValueError("handlers must map nonempty names to callables")
        self.store = store
        self.worker = worker
        self.lease_seconds = lease_seconds
        self.max_attempts = max_attempts
        self.clock = clock

    def run(self, max_jobs: int) -> list[Outcome]:
        if type(max_jobs) is not int or max_jobs < 1:
            raise ValueError("max_jobs must be a positive integer")
        outcomes = []
        for _ in range(max_jobs):
            job = self.store.claim(self.worker, self.clock(), self.lease_seconds, self.max_attempts)
            if job is None:
                break
            payload = job["payload"]
            lease = Lease(self.store, job["run_id"], job["key"], self.worker,
                          job["lease_token"], self.lease_seconds, self.clock)
            status = self._dispatch(payload, lease)
            outcomes.append(Outcome(lease.run_id, lease.key, status))
        return outcomes

    def _dispatch(self, payload: Any, lease: Lease) -> str:
        if not isinstance(payload, dict) or not isinstance(payload.get("handler"), str):
            return "rejected"
        handler = self.handlers.get(payload["handler"])
        if handler is None:
            return "rejected"
        try:
            result = handler(payload, lease)
        except Exception:
            return "handler_error"
        if not isinstance(result, dict):
            return "invalid_result"
        try:
            json.dumps(result, allow_nan=False)
        except (TypeError, ValueError, OverflowError, RecursionError):
            return "invalid_result"
        if not self.store.finish_job(lease.run_id, lease.key, lease.worker, lease.token,
                                     self.clock(), result):
            return "lease_lost"
        return "finished"
