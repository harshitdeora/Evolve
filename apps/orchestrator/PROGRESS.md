# Progress

See the [website execution and recovery update](../../PROGRESS.md) and [startup guide](../../README.md) for the current local workflow. The following entries describe earlier work.

- Added an inspect-only real Omega workflow with separate deterministic scout, judge and reporter tools for bounded caller-provided evidence, wired to the existing durable SQLite checkpoint adapter. It neither verifies observations nor performs optimization; these tools are not AI agents.
- `node --test`: six tests passed, including real Omega execution of all three steps and resumption of a saved intermediate checkpoint across SQLite connections, plus the prior SDK failure/retry test. This is not a process-kill test.
- Added a real Omega static-preparation graph and fixed structured-input Python bridge calling `pipeline.prepare` into SQLite, with bounded inputs, sanitized bridge failures and retry reconciliation via the Python pipeline. It does not run source or candidates. Integration tests replay a persisted checkpoint after actual preparation; this is not a process-kill test. No tool journal or cross-process lease is provided.
- Added a separate real Omega static-evolution preparation graph using the fixed bridge and `pipeline.prepare_evolution`; it records bounded crossover attempts and unverified children, not execution or validation. Resume depends on durable Omega checkpoints and Python reconciliation, not exactly-once execution or a distributed transaction.
- Pending: remaining EVOLVE evolutionary features and agents, independent behavioral validation, sandbox execution integration, concurrency control, API, scheduling, quality gate, and end-to-end recovery validation. No benchmark or unattended-run evidence exists yet.
