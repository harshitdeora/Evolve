# SQLite process-kill recovery tests

Run from the repository root:

```text
python -m unittest discover -s tests/recovery -v
```

The Store-level test starts a trusted Python helper against a temporary SQLite database, waits
for its committed first stage and lease, and forcibly kills it without closing the
connection. A fresh helper checks that the lease cannot be claimed early, reclaims
it at expiry, rejects the old token even with the same owner, skips the committed
stage, completes the remaining stage, and finishes the job. The parent checks the
durable execution trace, stage events, job result and two lease attempts.

The separate QueueWorker integration test dispatches a trusted handler in a child
process, kills that process after its committed `prepare` checkpoint, and starts a
fresh QueueWorker process. It verifies that a claim before expiry does not dispatch,
that reclaim at expiry uses a new token (and fences the old one), and that the
handler reconciles the existing checkpoint before finishing `measure`. The parent
checks the persisted execution trace, events, result, and attempt count. The test
uses Python subprocess termination, including on Windows; it does not run Docker.

The timestamps passed to `Store` and QueueWorker are deterministic logical test times, not a
wall-clock wait; the subprocess termination and SQLite reopen are real. The
execution trace is a test fixture, not an atomic coupling of external effects and
checkpoints. This demonstrates recovery at the specified post-checkpoint kill point
only: a crash during a stage can cause repetition, and external effects require
idempotency or reconciliation. It makes no claim about application-wide, Omega,
arbitrary crash-point recovery, or exactly-once external effects. The handler's
checkpoint lookup and execution trace are test fixture logic, not a guarantee that
QueueWorker itself reconciles arbitrary handlers.
