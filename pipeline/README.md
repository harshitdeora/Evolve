# Bounded experiment pipeline

## Recovery identity planning (no execution)

`pipeline.recovery_plan.prepare_recovery_plan` combines the actual static `prepare` pipeline with `DockerRecovery.plan_batch`. It accepts a `Store`, a configured `DockerRecovery`, run ID, repository, baseline commit, one source, independently established reference cases and a `DockerRunner`, plus `max_candidates` (1–4) and optional `input_domain`. The runner and recovery component must use the same explicitly configured local endpoint and trusted absolute Docker executable. Preparation persists actual candidate provenance; the planner pins snapshot and candidate hashes, reference assertions, runner configuration and options, then reserves separate durable identities for each candidate's baseline and candidate phase. No candidate is run, no Docker command is issued, and returned flags are `sampled: false`, `trusted: false`, `verified: false`, `eligible: false`. Empty candidate sets produce no reservations.

An identical retry reuses the recovery database's reservations, including their current uncertain or closed states. If interrupted after reservation and before the pipeline identity checkpoint, the same plan can be recovered without allocating new identities. The two SQLite databases are not one transaction: protect and retain both, serialize all relevant writers and keep the same application revision and inputs. Their checkpoints contain plaintext source or reference information: never supply secrets. Conflicting configuration fails closed; restoring or replacing either database is not safe reconciliation. Reference independence is an external caller assertion, not checked by this API.

**This is not an execution fence.** The reservations are not used by `run_batch` or `DockerRunner.run`; these paths can still repeat an interrupted invocation. Different run IDs can duplicate work. A reservation does not prove Docker quiescence, establish cleanup, authorize retry, or supply independent behavioral validation. The Omega sampled bridge remains disabled. Do not use the plan to infer that execution or reconciliation is safe. See `sandbox/README.md` for the separate recovery component's trust and quiescence requirements.

## Opt-in sampled batch benchmarking

Import `run_batch_benchmark` from `pipeline.batch_benchmark` to explicitly run a bounded `run_batch` followed by sequential `benchmark` calls for its sampled matches. Pass the same batch arguments, followed by a nonempty JSON `inputs` list; benchmark keyword options are `warmups`, `samples`, `max_relative_mad`, `max_relative_range`, and `scenario_id`. For example, with an already configured `store`, independently established `cases`, and `runner`:

```python
from pipeline.batch_benchmark import run_batch_benchmark
result = run_batch_benchmark(store, 'run-001', 'repository', 'commit',
                             {'example.py': source}, cases, runner, [1, 2],
                             max_candidates=3, warmups=0, samples=5,
                             scenario_id='small')
```

The ordered `measurements` contain individual benchmark results; `skipped` records baseline or candidate mismatches. Empty batches are valid. The wrapper cross-checks each batch result against its sample checkpoint, and the existing benchmark rechecks source, lineage, matching sample and runner provenance. Scenario IDs share the existing per-candidate benchmark namespace: using the same scenario elsewhere requires exactly the same benchmark configuration. Each batch-benchmark scenario also pins its candidate order, workload and options; changed retries conflict. No winner is selected and neither a match nor a measurement certifies correctness, verification or eligibility.

The batch benchmark has a separate real-Docker integration test, disabled unless both `EVOLVE_RUN_BATCH_BENCHMARK_DOCKER=1` and `EVOLVE_DOCKER_IMAGE` are set. Provision a digest-pinned Python image locally and a trusted local Docker daemon first; optionally set `EVOLVE_DOCKER_HOST` as documented in `sandbox/README.md`. For example, in PowerShell set `$env:EVOLVE_RUN_BATCH_BENCHMARK_DOCKER = '1'` and `$env:EVOLVE_DOCKER_IMAGE = 'python@sha256:<locally-provisioned-digest>'`, then run `python -m unittest discover -s tests/pipeline -p test_batch_benchmark.py -v`. The fixed fixture runs only through the restricted Docker runner; the test makes no speedup claim. Its completed retry checks checkpoint reuse, not exactly-once execution after interruption.

Serialize all relevant writers for the entire run, including sampling and immune memory. Reconcile external effects before retrying an interruption: completed individual benchmark checkpoints replay, but a Docker invocation may have happened without its completion checkpoint, and an unfinished benchmark may execute again. Checkpoints do not provide exactly-once execution. Inputs, references, source and measurements may be stored in plaintext: supply no secrets. The benchmark and sandbox limitations below apply unchanged.

## `run_batch`

`run_batch(store, run_id, repository, baseline_commit, sources, cases, runner, *, max_candidates=20, input_domain=None)` prepares a snapshot containing exactly one Python source file, then samples its bounded generation-one proposals sequentially, in preparation order. `max_candidates` is an integer from 1 through 20; fewer proposals, including none, may be available. `cases` is a nonempty bounded list of independently established `validation.ReferenceCase` values, and `runner` is a configured `sandbox.DockerRunner`. The caller must independently establish the expected outcomes and their provenance. The result contains `prepared` and an ordered `results` list of the individual sample result dictionaries, plus `sampled` (true only when the results list is nonempty), `trusted: false`, `verified: false`, and `eligible: false`. An empty results list means no candidates were sampled, not that any candidate passed.

Batch inputs are checkpointed before sampling. Retry with the identical snapshot, references, runner configuration and options; conflicting inputs fail closed. Preparation is reconciled and completed per-candidate sample checkpoints are reused, so after interruption only unfinished samples need execute again. Interruption can still repeat work before its checkpoint, and errors are not skipped; reconcile failures before retrying. Serialize writers for the run: checkpoints are neither a concurrency fence nor an exactly-once guarantee.

```python
from database.store import Store
from pipeline import run_batch
from sandbox import DockerRunner
from validation import ReferenceCase

store = Store('evolve.sqlite3')
try:
    runner = DockerRunner('python@sha256:' + '<locally-provisioned-image-digest>', 'add_one')
    result = run_batch(
        store, 'run-001', 'example-repository', 'baseline-commit-id',
        {'example.py': 'def add_one(x):\n    return x + 1\n'},
        [ReferenceCase('one', 1, 2, 'independent-reference')], runner,
        max_candidates=5,
    )
finally:
    store.close()
```

Replace the placeholder with a real, locally provisioned digest-pinned image and configure the trusted local Docker daemon as described in `sandbox/README.md`. Sources and candidate outputs are untrusted, and source text, cases, evidence and outputs can be persisted in plaintext; never supply secrets. Sample matches do not establish general correctness, isolation, safety, speed or eligibility, and this operation does not promote or merge. The individual `sample` limitations below apply to every result.

## `prepare_evolution`

`prepare_evolution(store, run_id, repository, baseline_commit, sources, issues=(), *, max_files=5, max_candidates=20, input_domain=None, max_pairs=20)` composes `prepare` with a bounded set of deterministic crossover attempts. It first prepares the supplied source snapshot as described below, then considers unordered pairs of distinct generation-one proposals that share the same baseline. Each unordered pair is considered at most once, in deterministic order; `max_pairs` limits the number of pair attempts (including incompatible pairs that are skipped) and must be an integer from 1 through 20. Pairs that cannot be crossed are skipped; successful crossover children are generation two. Since crossover accepts only original generation-one proposals, generation two is the limit: this API does not cross its children or create further generations.

Preparation results, each pair attempt, and the overall evolution result have durable SQLite checkpoints. A retry recomputes preparation and pair attempts to reconcile their checkpoints and provenance, including after completion; interruption can also repeat work before its checkpoint is saved. Retrying must provide the original inputs, including the same source snapshot and options, and callers must serialize writers for a run. Reconcile storage failures before retrying. This checkpointing is not a concurrency fence or an exactly-once guarantee.

Example using the public pipeline API and SQLite `Store`:

```python
from database.store import Store
from pipeline import prepare_evolution

store = Store("evolve.sqlite3")
try:
    result = prepare_evolution(
        store,
        "run-001",
        "example-repository",
        "baseline-commit-id",
        {"src/example.py": "def add(a, b):\n    return a + b\n"},
        issues=[],
        max_pairs=10,
    )
finally:
    store.close()
```

This API prepares source text only. It does not execute candidates, collect observations, verify behavior, establish breeding eligibility, calculate fitness, select candidates, run an autonomous runtime, or breed beyond generation two. No unsafe execution is needed for this example. Treat the supplied source and resulting proposals as untrusted: crossover is not a hostile-input sandbox and gives no sandbox guarantee. Do not use this API as evidence of correctness, safety, or performance.


`prepare(store, run_id, repository, baseline_commit, sources, issues=(), *, max_files=5, max_candidates=20, input_domain=None)` statically ranks caller-supplied Python source and Sonar issues, selects up to five distinct ranked files, and makes at most 20 deterministic single-site proposals across those files. Proposals can occur anywhere in a selected file, not necessarily within its ranked function. It records a generation-zero baseline per selected file and generation-one candidates with their actual baseline parent, source hashes and patches. The returned prepared checkpoint also contains candidate text and ranking. Snapshot acquisition, commit identity and provenance authenticity are the caller's responsibility. Files without discovered functions are not mutated; no candidates is a valid result. Engine limits may reject a selected source even if discovery accepted it. An explicit `input_domain='json'` enables the bounded ordered-unique proposal described in `mutations/README.md`; it is a caller assertion, not runtime validation, and is checkpointed to prevent changing assumptions on retry.

`crossover(store, run_id, recipient_id, donor_id)` prepares a child from two distinct generation-one candidates in the same completed preparation with the same baseline and path. Parent order is significant for identity and the patch, which is relative to the recipient. Character edits are derived against the checkpointed shared baseline and combined only when non-overlapping; ambiguous insertion boundaries and overlapping edits are rejected. The merged text must differ from the baseline and both parents and compile as Python. The engine's whole-function crossover is used as a bounded AST compatibility check on the combined text (its reformatted output is not used), so a compatible top-level function is required. Sequence-based differencing is conservative and may reject mergeable edits; textual distinctness does not imply behavioral distinctness. Existing runs prepared before baseline source checkpointing must repeat `prepare` with the original snapshot before crossover. The child has a stable UUID, two persisted parent edges and checkpointed source. This operation is preparation only, not verification or promotion: neither parent nor child is presumed verified, and they are ineligible for breeding until independently validated. This API accepts only original prepared proposals, not crossover children; it does not enforce a validation gate for using proposals as inputs to this preparation operation.

`observe(store, run_id, candidate_id, cases)` accepts a list of `immune.Case` objects. Each case supplies input, baseline expected outcome, candidate observed outcome and evidence reference as bounded JSON values. The pipeline snapshots and checkpoints these values before comparison; it never runs a sandbox or candidate. Mismatches go to scoped immune memory. Empty cases yield `inconclusive`; otherwise outcomes are `mismatch` or `observations_match`. Every outcome remains `verified: false` and `eligible: false`: supplied observations, including purported runner results, establish neither trustworthy isolation nor general equivalence or performance. There are no timings or improvement claims.

`sample(store, run_id, candidate_id, baseline_source, candidate_source, cases, runner)` executes one prepared candidate and its baseline via `validation.execute`, each in a separate DockerRunner invocation. The explicitly supplied source texts must exactly match prepared source and provenance. Supply a nonempty bounded list of `validation.ReferenceCase` with independent host-held expected values and evidence. Only inputs, not expected values or evidence, are sent to each container. The caller establishes reference provenance and independence. Results are sampled and untrusted, never verification, promotion or performance claims. A baseline mismatch yields `baseline_mismatch`, regardless of the candidate comparison; execution and storage errors do not produce a successful result. Comparison IDs are phase-prefixed SHA-256 hashes of case IDs. Matching observed values equal their reference values; mismatches and their actual observed values are checkpointed and recorded in scoped immune memory. The harness is untrusted, so even matching observations can be fabricated by the tested code.

### `verify_expression`

`verify_expression(store, run_id, candidate_id, function_name, bounds, *, timeout_ms=1000)` compares return expressions from a prepared generation-one candidate and its checkpointed baseline. It rechecks both records and their provenance, and statically extracts a uniquely named top-level synchronous function from each source. Each function body must consist of exactly one `return` with a value; nested functions, async functions, duplicate names, docstrings and additional statements do not qualify. No candidate or baseline code is executed. Extraction failure is reported as `unsupported` rather than as a proof.

The existing expression verifier models only bounded mathematical integer expressions: integer literals, names, unary `+`/`-`, and binary `+`, `-`, `*`. Every referenced name needs inclusive integer bounds. Unsupported syntax, solver timeout or unknown, and a missing optional Z3 dependency are distinct non-proof outcomes. Install the optional dependency as described in `verification/README.md`; consult that document for the full semantics and limits. A solver timeout is not a process-level resource or wall-clock limit. Even `equivalent` establishes only equality of the modeled return expressions for the stated bounds, not function or program equivalence, safety, performance, or eligibility. Function signatures, decorators, defaults, globals and runtime types can affect actual behavior outside this model. The caller must establish the applicability of assumptions and source provenance independently. Every result remains `verified: false` and `eligible: false`; nothing is promoted or merged.

Assumptions and results are checkpointed. Identical completed retries replay the stored result, including `unavailable`; installing Z3 later does not change that checkpoint. Changed assumptions for the same candidate and function conflict rather than silently replace evidence, and provenance is rechecked on retries. Interrupted work before completion can repeat; serialize writers for a run and reconcile storage failures. The sources, assumptions and results can be stored in plaintext; protect the database and do not supply secrets. This static analysis is not a hostile-input sandbox.

### `sample_with_replay`

`sample_with_replay(store, run_id, candidate_id, baseline_source, candidate_source, cases, runner, replay)` accepts `replay` as a nonempty bounded list of `(source_candidate_id, stored_case_id, ReferenceCase)` tuples. Each source must be a different candidate from the same prepared run and share the target's baseline. The operation looks up the persisted immune fingerprint for that source and stored case, validates its scope, and accepts it only when its stored input exactly matches the independently supplied reference input, including JSON type distinctions. A missing, mismatched, malformed or out-of-scope record fails closed. The supplied `ReferenceCase` supplies the new case ID, input, expected value and evidence; stored expected values, observations and evidence are not trusted as references. The caller must independently establish the new reference's correctness and provenance. A record's presence does not establish either.

The caller's ordinary cases and replay references form one combined bounded batch passed to `sample`; its unique-ID, input, checkpoint, retry and runner rules still apply. Replay selection is also checkpointed. The existing memory scan is preflighted: at most 1,000 immune records for the repository and 2,000,000 aggregate payload bytes are accepted, and malformed or excessively complex JSON fails closed. Even an unrelated bad record can therefore block replay. Completed retries revalidate those records and reuse the ordinary sample checkpoint; changed inputs or selection conflict, and interrupted work can repeat before completion. Serialize all immune-memory writers for the repository throughout replay and reconcile interruptions; the replay-selection checkpoint can already exist after a failed call. A replayed sampled match is not proof of correctness, safety, performance or eligibility, and does not promote or merge a candidate. The existing isolation and untrusted-output warnings below also apply.

`benchmark(store, run_id, candidate_id, baseline_source, candidate_source, inputs, runner, *, warmups=1, samples=5, max_relative_mad=0.05, max_relative_range=0.20, scenario_id='default')` measures only a prepared candidate with a completed `sampled_match` and the same runner configuration and source fingerprints. It checks stored provenance and exact baseline and candidate sources before any execution. The benchmark workload can differ from the sampled cases and is not independently validated; a sampled match does not verify a candidate. Counts are per variant: 0–20 warmups and 5–100 samples, with a timeout of at most 60 seconds per invocation. The input, runner, counts, thresholds, source hashes, real raw warmup/sample durations and comparison are checkpointed; conflicting retries fail, completed retries replay, and interrupted work may repeat. Distinct scenario IDs permit separately checkpointed workloads for a candidate; within a scenario, changed configurations conflict. The default preserves existing checkpoint keys. Serialize writers and reconcile interruptions. Errors from measurement are sanitized. All results remain untrusted, unverified and ineligible; no promotion or merge occurs.

These are parent-clock durations of complete fresh `DockerRunner.run` calls, including container startup, IO and teardown, not reliable function-speed measurements. Alternating AB/BA order and noise thresholds do not control host load, daemon version or other environment variation. Candidate code can influence the in-container protocol and success. Even a comparison labeled improvement is not proof of a function speedup, correctness, or eligibility. See `benchmarks/README.md` for further limitations.

The reference inputs, expected values, evidence, candidate source and outputs can be persisted in plaintext or returned to the caller. **Never provide secrets or sensitive data**; code can echo its inputs. Treat outputs as untrusted and protect the database. Runner errors are suppressed by the operation, but this does not make supplied or returned data secret-safe. Docker isolation relies on a trusted local daemon, host kernel, digest-pinned locally provisioned image, and the restrictions documented in `sandbox/README.md`; it is not a VM. The caller must configure these correctly. A completed checkpoint is replayed without rerunning. On interruption, execution may repeat; stale or conflicting counterexamples fail closed and require reconciliation. Serialize writers for a run. To run the optional real-Docker test, set `EVOLVE_DOCKER_IMAGE` to a locally available digest-pinned Python image and optionally `EVOLVE_DOCKER_HOST` to a supported local endpoint, then run `python -m unittest discover -s tests/pipeline -v`.

Run IDs and observations are immutable: retries must supply identical inputs; conflicting checkpoints fail closed. Checkpoints support resuming after partial variant or mismatch writes; reconcile storage errors before retrying. Use a single writer per run (the underlying memory and provenance APIs do not fence concurrent writers). SQLite and checkpoint integrity, source and observation acquisition, secure isolated execution, independent behavioral validation, reliable performance measurement, and promotion are external responsibilities. Prepared records contain source and case data; protect the database appropriately. No merging or network calls are performed by the pipeline; `sample` and `benchmark` invoke sandboxed execution.
