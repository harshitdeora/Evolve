# EVOLVE — Autonomous Software Evolution Engine

**Code is no longer static. It evolves.**  
Your software evolves while you sleep.

EVOLVE is an in-development Python-first research laboratory for discovering bottlenecks, generating competing implementations, challenging them with independent evidence and retaining measured evolutionary knowledge. It is intended to use Tirion for development and Future AGI Omega for runtime orchestration. No autonomous execution, security, quality gate or hackathon compliance is claimed merely by this description.

Read [the implementation plan](IMPLEMENTATION_PLAN.md), [architecture](ARCHITECTURE.md), [decisions](DECISIONS.md) and [actual progress](PROGRESS.md). The complete specification is `docs/EVOLVE_Project_Blueprint.pdf` and the user’s updated requirements. Do not execute untrusted repositories on the host. No credentials belong in Git.

## Development and event

The event [rules](https://www.wemakedevs.org/hackathons/nightshift/rules) require Tirion development, Omega runtime, an unchanged passing SonarQube gate on main, a genuine six-hour unattended run with logs, crash recovery, an open-source public repo and a three-minute maximum demo. Confirm project creation and event eligibility independently. Development tools reported for this project include Tirion with OpenAI GPT-6.1 Terra and OpenAI Codex (GPT-6); the latter contributed the local test runner and Omega fixture demo. ChatGPT Plus is not an API credit guarantee. No event outcome has been verified.

## Local website

Use Node.js 22.18 or later, Python 3.10 or later, and a local Docker daemon running Linux containers. The following PowerShell commands install the dependencies and the pinned image once from the repository root.

```powershell
npm.cmd --prefix apps/web ci
npm.cmd --prefix apps/orchestrator ci
docker pull python@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
```

Start Docker, then launch all services with one command.

```powershell
python scripts/start_local.py
```

Open [the command center](http://127.0.0.1:3000) using this exact origin. The Omega service listens on loopback port 8011. The archived preparation API uses port 8000. Keep the terminal open and use Ctrl+C to stop. This is a single-user local workspace. Do not expose the ports or share the plaintext snapshots in `runs/`.

1. Paste a GitHub repository URL and choose **Connect GitHub**. Public repositories need no authentication. For a private repository or higher API limits, set `EVOLVE_REPO` to the exact `owner/repository` and supply `GITHUB_TOKEN` via the launcher environment before startup. Restrict the token to read-only Contents and Metadata for that repository. The service only sends it to the GitHub API for that exact repository. Never paste a token into the URL.
2. For a reproducible first run, use `https://github.com/harshitdeora/Evolve`, branch `main`, file `demo-repositories/catalog/catalog.py`. Choose **Inspect function**. EVOLVE checks the Git blob and pins the commit. The picker supports the first 100 branches and complete trees up to 10,000 entries, bounded API responses and regular ASCII Python files up to 100 KB with simple paths and a final newline.
3. Choose latency or peak Python allocation, one generation or two with crossover, and a sample count. Click **Start evolution**. One shift runs at a time. Pause and stop take effect between stages. **Run saved snapshot again** reuses the saved file. Reconnect to fetch newer commits.
4. Inspect **Results**, **Lineage** and **Activity**. The checkpoint slider reconstructs the graph from recorded stages. Export the JSON report and, when there is a winner, download the patch. Check the diff against the pinned revision and run your own tests. The website never modifies GitHub or opens a PR.

### What the evidence covers

The worker recognizes a single undecorated, unannotated Python function like `ordered_unique` in the catalog. Its contract is first occurrences in order on lists of ordinary JSON values with finite numbers and standard builtins. The worker parses the module as data and rebuilds the function from approved templates. It checks the proposed file AST, runs only those templates under restricted Docker and compares results and input state with an independent host reference on 66 cases plus replayed counterexamples. Arbitrary repository code, imports and project tests are excluded. The generic Docker runner cannot authenticate arbitrary candidate output or timings.

Each passing template is timed on repeated integer lists of 256, 2,048 and 6,144 entries. The report includes individual timings, medians, median absolute deviations and a separate peak allocation reading per size. The Pareto front uses both metrics at the largest size. A winner must improve the selected objective by over 5% at every size. Latency reductions also have to exceed three times the sum of both median absolute deviations. Review trade-offs and measurement noise. These are workload-specific samples, without formal proof, repository-wide validation or a SonarQube gate.

### Recovery

The website stores the input snapshot, progress cursor, event log and completed observations in `runs/website-v1.sqlite`. The launcher restarts a failed Omega worker up to three times per minute. After a machine or launcher restart, run the same startup command. A new Omega invocation skips committed stages. An interrupted isolated probe may execute again. An existing paused shift remains paused. A sandbox failure gets one automatic retry. If it persists, check Docker and the pinned image, then choose **Retry**. Run history shows up to 100 recent shifts. Use trusted local storage. This mechanism does not reconcile unrelated legacy container reservations.

For an opt-in test with its own temporary database and worker, set `$env:EVOLVE_TEST_LAB='1'` and run `python -m unittest discover -s tests/pipeline -p test_website_recovery.py`. This contacts public GitHub, uses Docker and terminates the test worker during a run.

## Current development checks

Python's standard library runs the isolated primitive tests:

```powershell
python scripts/test_python.py
```

The runner discovers each test directory separately, including nested integration directories. Review skipped tests in the output: optional Docker and Z3 checks need their respective dependencies. `python -m unittest discover -s tests` alone finds no tests because these directories are not Python packages.

The Omega adapter requires Node 22.18+ and installed dependencies: `npm.cmd --prefix apps/orchestrator ci` then `npm.cmd --prefix apps/orchestrator test` on Windows. To prepare the checked-in synthetic fixture using real Omega, run `npm.cmd --prefix apps/orchestrator run demo` with a trusted `python` on PATH. It prints a run ID and the path to its SQLite database under `runs/`. This static demonstration does not execute candidates or establish correctness or speed. To inspect it, start the local API with `python -m backend --database <printed-database-path> --port 8000 --origin http://localhost:3000`, then configure the web app as described in [backend/README.md](backend/README.md) and enter the printed run ID. The databases contain plaintext input and must remain private. Omega may replay tool calls after interruption; do not treat this demo as a crash recovery or unattended-run demonstration. See [its limitations](apps/orchestrator/README.md). The frontend builds with `npm.cmd --prefix apps/web ci` followed by `npm.cmd --prefix apps/web run build`. The API is loopback-only and not safe for remote exposure. Docker Desktop was used for limited real-container smoke tests; daemon availability must be checked in each environment and those tests do not establish complete isolation. The `sandbox` runner's candidate-controlled results and timings are untrusted and cannot serve as correctness or benchmark evidence. The `verification` module supports only the documented bounded integer-expression subset. Static discovery, persisted strategy and immune records, and aggregate reporting are components of an incomplete, non-executing preparation pipeline; they do not yet form an autonomous run. An [offline preparation CLI](cli/README.md) is available on supported POSIX systems and fails closed on Windows.

For SonarQube, configure GitHub's `SONAR_TOKEN` secret and select CI-based analysis in the SonarQube project settings, disabling automatic analysis to avoid conflict. The workflow generates Python coverage before scanning and waits for the quality gate; it has not yet run. Do not change the event gate. See PROGRESS.md for blockers and missing requirements.
