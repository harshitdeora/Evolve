# Omega workflows

## Sampled batch prototype (disabled)

`src/sample-batch.js` and `src/sample_batch_bridge.py` are an **incomplete, disabled prototype**, not an operational workflow. The Python bridge deliberately refuses every request before reading it or contacting Docker. Do not remove its recovery guard; its JavaScript status explicitly reports `executionAvailable: false` even when configured. The prototype requires explicit opt-in, a digest-pinned local image, an absolute trusted Docker CLI, and an explicitly supported local Docker endpoint; reference cases are caller-supplied and their independence is not established by the program. Source and reference material remain sensitive, and no sampled result establishes correctness, verification, eligibility or permission to merge.

The proposed fence is a write-ahead record in the pipeline SQLite database: an incomplete record blocks reuse and a completed record may be replayed. Mocked Python tests explicitly override the disabled guard and exercise completed replay, conflicting input, concurrent processes and a process exit after recording the fence; they never call the real runner. This has not received the required real-Docker interruption and integration validation and must not be enabled on that basis alone. It cannot coordinate other pipeline entry points, copies/restores of the database, or writers that ignore the fence; those must remain serialized and the same protected, durable database and application revision retained. An interruption can leave Docker daemon effects or containers whose identities are not recoverable here; cleanup is not assured. Reconciliation requires an operator and must not blindly rerun. A local Docker daemon and trusted image still do not constitute a VM-grade hostile-code boundary.

## Prepare a committed repository file

From the repository root on Windows, install the orchestrator dependencies and run:

```powershell
npm.cmd --prefix apps/orchestrator ci
$pythonPath = (python -c 'import sys; print(sys.executable)')
node apps/orchestrator/src/prepare-repository.js C:\absolute\path\to\authorized-repository src/target.py C:\absolute\path\to\private-existing-output-directory $pythonPath
```

This reads the file from the current committed Git `HEAD`, rather than from the working tree, and records that commit. It neither imports the target code nor executes it. The output directory must already exist and be private: the command creates a run directory with two SQLite databases containing plaintext source and checkpoints. It prints the run ID and pipeline database path for the local read-only API. Git and Python on PATH and the target repository metadata must be trusted. Only one committed regular Python file of at most 100,000 bytes is accepted.

Optionally add `json` as the final argument to assert the target inputs conform to the narrowly defined JSON domain in [the mutation documentation](../../mutations/README.md). This enables the existing ordered-unique proposal when the source matches it. The assertion is not checked against real workloads; proposals are not verified or eligible. The command performs static preparation only; it does not run tests, benchmark, recover a killed job, or run autonomously. Do not automatically retry interrupted runs.

## Static preparation

`createPreparationOrchestrator` executes real Omega validation and preparation tool steps. The latter launches the fixed `src/prepare_bridge.py` using a trusted absolute Python interpreter and isolated mode (`-I`); a bounded JSON snapshot is passed on stdin, not in shell commands or CLI arguments. The bridge calls the existing `pipeline.experiment.prepare` and writes actual pipeline records to the configured SQLite file. It parses and mutates source as data, **never executes candidate or snapshot code**, and returns counts and the snapshot hash, not verification or benchmark results. No model or paid service is used.

```js
import { loadOmega } from './src/index.js';
import { CheckpointStore } from './src/checkpoints.js';
import { createPreparationOrchestrator } from './src/prepare.js';

const store = new CheckpointStore('/secure/checkpoints.sqlite');
const app = createPreparationOrchestrator({ omega: await loadOmega(), store,
  python: '/absolute/path/to/trusted/python', database: '/secure/pipeline.sqlite' });
const { result } = await app.start({ repository: 'example', baselineCommit: 'commit-id',
  sources: { 'example.py': 'def f():\n    return 0 + 4\n' } }, 'unique-run-id');
// Check result.status; output.content holds counts and snapshotHash on success.
store.close();
```

The caller supplies an in-memory snapshot, not filesystem paths to read. Only canonical relative POSIX `.py` keys are accepted: up to 20 files, 100,000 UTF-8 bytes each and 500,000 total. Repository and commit are bounded caller assertions, not verified provenance. Sonar findings are not passed. An optional `inputDomain: 'json'` is an explicit caller assertion with the limitations above; omitting it uses the default mutation rules. Run IDs are 1–64 ASCII letters, digits, hyphens or underscores. Output and errors are intentionally minimal. The caller must trust the interpreter, installed Python environment, application source, database and parent directories; the fixed script imports this checkout's Python packages. Isolated mode and a minimal child environment reduce accidental credential exposure but this is not an OS sandbox or a security boundary against a compromised interpreter or dependencies. The bridge has a 30-second timeout but no OS memory/CPU quota. Avoid secrets in snapshots or metadata: both SQLite databases contain plaintext evidence. Restrict and back up both files.

Pipeline preparation binds run identity to the snapshot and reconciles partial writes on identical retry; conflicting retries fail. Omega may replay the tool after a crash because there is no tool journal; the bridge relies on that Python reconciliation, not an exactly-once claim. Serialize *all* writers for a pipeline run, including across processes and both databases; there is no lease or distributed transaction. Keep the same graph, interpreter, application revision, database and input for resume. A crash before the first Omega checkpoint requires operator reconciliation; do not blindly reuse a run ID. Resume is manual. A timeout or killed bridge can leave partial pipeline records. Preparation does not perform behavioral validation, sandbox execution, quality gates or any automatic merge. Test coverage of resume uses a stored earlier checkpoint after completion, not a process kill.

## Static evolution preparation

`createEvolutionPreparationOrchestrator` in `src/prepare.js` is a separate real Omega graph with the same configuration, `start(input, runId)` and `resume(runId)` API and input validation as static preparation above. Substitute it for `createPreparationOrchestrator` in the example. Its fixed bridge calls `pipeline.prepare_evolution` with Python defaults: at most 5 ranked files, 20 single-site proposals and 20 same-baseline parent pairs. It records pair attempts, compatible crossover proposals and lineage in the pipeline SQLite database. The successful output contains `mode: 'static-evolution-preparation'`, `baselines`, `candidates`, `attempts`, `children`, and `snapshotHash`; counts are not evidence of correctness or eligibility. Children are unverified and ineligible; incompatible pairs need not produce a child. It does not execute snapshot or candidate code, validate behavior, select winners, benchmark, or autonomously evolve or deploy anything. Parsing and compiling source for static compatibility is not execution or a safety guarantee.

Both workflows use the same durable checkpoint and Python reconciliation requirements above, including serialized writers, protected plaintext databases, manual resume, and preserving the matching workflow graph and revision. Do not interchange graph types when resuming. A repeated bridge operation may reconcile existing pipeline records; there is no distributed transaction or exactly-once guarantee. The supplied interpreter and dependencies remain trusted and the bridge is not an OS sandbox.

## Inspect-only workflow

`createInspectOrchestrator` wires a real Omega `defineWorkflow` graph through the existing durable adapter. Three sequential deterministic **tool steps**, not autonomous AI agents, scout the input, judge the caller's boolean observation flags, and report a count. They do not inspect repositories, run candidate code, call models or external services, verify claims, benchmark, or perform optimization. `allObserved` means only that all caller-supplied flags are true; it is not a quality or correctness judgment. This is not a completed EVOLVE pipeline.

```js
import { loadOmega } from './src/index.js';
import { CheckpointStore } from './src/checkpoints.js';
import { createInspectOrchestrator } from './src/inspect.js';

const store = new CheckpointStore('/secure/path/checkpoints.sqlite');
const app = createInspectOrchestrator({ omega: await loadOmega(), store });
const { result } = await app.start({ evidence: [
  { id: 'case-1', claim: 'A caller-provided observation', observed: true }
] }, 'unique-run-id');
console.log(result.output.content); // Omega tool result envelope
store.close();
```

Input must contain exactly `evidence`, an array of 1–100 items each containing exactly a unique ASCII alphanumeric/underscore/hyphen `id` (1–64 characters), nonblank `claim` (at most 500 UTF-16 code units), and boolean `observed`. Validation checks structure and bounds, not truth or provenance. The caller must authenticate and trust its source and must avoid secrets. `resume(runId)` resumes an unfinished stored checkpoint with the same graph. The lower-level `createOrchestrator` remains unconfigured unless given a workflow, Omega SDK and store; `status()` indicates configuration only, not health or readiness.

Install with `npm install` in this directory; Node >=22.18 is required. Run `npm test`. SQLite files must be placed outside version control with restricted access and backups: Omega checkpoints contain full inputs, state, and outputs in plaintext. Do not put secrets in inputs. No concurrency control/leases are provided: serialize all operations on a run across processes. Do not reuse a run ID. Crashes before the first checkpoint cannot be resumed; run-level failures may leave the last saved checkpoint. A crash or resume can repeat unfinished work: any additional side-effecting workflow must provide its own durable idempotency and reconciliation; the preparation workflow relies on the Python pipeline's records as described above. The caller must keep the original workflow graph and tool implementations available; Omega rejects graph mismatches by default. Never execute generated code on the host or with credentials.

The adapter stores the original JSON input and every `workflow.checkpointed` event before Omega continues. Resume uses the original input and the latest saved checkpoint, with tools and agents registered on the resumed runtime. It does not bypass Omega graph checks. Returned results and failures are Omega's, not fabricated outcomes. This is not an HTTP API and does not wire SonarQube. Resume is not cancellation, scheduling, or automatic crash recovery.

Official references verified: [workflow SDK](https://docs.futureagi.com/docs/omega/orchestration/workflows/), [checkpoints and resume](https://docs.futureagi.com/docs/omega/orchestration/workflows-execution/), [custom checkpoint storage](https://docs.futureagi.com/docs/omega/how-to/workflows/save-checkpoints-to-your-own-store/), [published npm package](https://registry.npmjs.org/@future-agi%2fomega-core/latest). The custom saver follows the documented `onEvent`, `app.runWorkflow`, and `AgentWorkflowRunner.resume` recipe. SQLite's `node:sqlite` remains marked experimental by Node 22.
