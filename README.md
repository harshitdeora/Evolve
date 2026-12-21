# EVOLVE — Autonomous Software Evolution Engine

**Code is no longer static. It evolves.**  
Your software evolves while you sleep.

EVOLVE is an in-development Python-first research laboratory for discovering bottlenecks, generating competing implementations, challenging them with independent evidence and retaining measured evolutionary knowledge. It is intended to use Tirion for development and Future AGI Omega for runtime orchestration. No autonomous execution, security, quality gate or hackathon compliance is claimed merely by this description.

Read [the implementation plan](IMPLEMENTATION_PLAN.md), [architecture](ARCHITECTURE.md), [decisions](DECISIONS.md) and [actual progress](PROGRESS.md). The complete specification is `docs/EVOLVE_Project_Blueprint.pdf` and the user’s updated requirements. Do not execute untrusted repositories on the host. No credentials belong in Git.

## Development and event

The event [rules](https://www.wemakedevs.org/hackathons/nightshift/rules) require Tirion development, Omega runtime, an unchanged passing SonarQube gate on main, a genuine six-hour unattended run with logs, crash recovery, an open-source public repo and a three-minute maximum demo. Confirm project creation and event eligibility independently. Development tools reported for this project include Tirion with OpenAI GPT-6.1 Terra and OpenAI Codex (GPT-6); the latter contributed the local test runner and Omega fixture demo. ChatGPT Plus is not an API credit guarantee. No event outcome has been verified.

## Local website

For nonstandard installations, set `EVOLVE_GIT` and `EVOLVE_PYTHON` to trusted absolute executable paths for the Git client and standalone preparation demo. Use Git, Node.js 22.18 or later, Python 3.10 or later, and a local Docker daemon running Linux containers. The following PowerShell commands install the dependencies and the pinned image once from the repository root.

```powershell
python -m pip install -r verification/requirements.txt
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
2. Select a branch and search its paths. Public access uses a shallow Git tree without checking out repository code. If Git is unavailable the worker tries the GitHub API. Private access uses the API, with up to 100 branch names plus the selected branch. Truncated trees, oversized responses, LFS payloads behind pointers, submodules, symlinks and empty repositories are outside the supported workflow. Every inspected file is checked against the pinned Git blob.
3. For a first run use `https://github.com/harshitdeora/Evolve`, branch `main`, file `demo-repositories/catalog/catalog.py`. Choose **Inspect file**. For another project, review **Repository analysis** and choose **Rank Python functions** for static ranking across up to 16 files. **Find Python targets** tries up to 10 files. A high static score does not establish a runtime bottleneck.
4. Set the objective, sample count, generations, worker limits and duration. Click **Start evolution**. Two workers can evaluate the parent variants concurrently. Timed shifts repeat the pinned workload, save reports per round and may finish the final round after the deadline. Keep the computer awake. Pause and stop take effect between stages. **Run saved snapshot again** reuses the file. Reconnect for a new revision.
5. Review **Results**, **Lineage**, **Activity** and the verification evidence. Download reports, review diffs and apply any proposed patch in a clean checkout of the pinned revision with `git apply --check path/to/file.patch`, then `git apply path/to/file.patch`. Run your own project tests before accepting edits. EVOLVE never pushes to GitHub or opens a PR.

### What the evidence covers

| Target | Input | Evidence |
| --- | --- | --- |
| Python | Simple paths, ASCII source up to 100 KB ending in a newline. Recognized loops for ordered JSON deduplication, integer sums and repeated sums with ordinary builtins. | Restricted Docker runs of reconstructed templates. An independent reference checks results and input state for 66 cases plus replayed failures. |
| JS, TS, JSX, TSX and JSON | Simple paths and UTF-8 up to 100 KB | Source compaction preserves the TypeScript parser tree, token text and significant gaps. Review source-sensitive behavior such as stack locations or function stringification. Timings measure gzip encoding. |
| Lossless gzip | Regular files up to 500 KB in any language, including binary files | Independent decompression and exact byte comparison. A winning download is a compressed artifact. |

The lab does not install or run arbitrary project dependencies, builds or test suites. Repositories may have no supported code transformation or measured winner. The generic Docker runner alone cannot authenticate arbitrary candidate output or timings. Protect the local SQLite files, which contain source snapshots and results.

The Pareto calculation considers peak allocation and elapsed time, plus relevant file sizes. Speed and allocation winners must improve by over 5% at all three measured sizes. Latency gains must also exceed three times the sum of median absolute deviations. Size objectives use the full file. Forecasts are withheld above 25% holdout error. **Reuse memory** reorders parent strategies using previous wins for that blob and objective and replays observed failures. Inspect trade-offs before choosing a result.

The Z3 tool checks integer expressions within the displayed bounds. It cannot prove an entire application equivalent. For optional repeated-sum proposals, set `EVOLVE_LOCAL_MODEL` to an installed Ollama model and start Ollama on loopback port 11434. Only a fixed arithmetic prompt is sent. Unsupported or unverified answers fall back to a built-in variant. For branch quality checks, set `SONAR_PROJECT_KEY` alongside `EVOLVE_REPO` and optionally `SONAR_TOKEN`. The Evolve repository has a built-in public project key. The branch result is separate from candidate verification and may reflect an earlier commit.

### Recovery

The website stores the input snapshot, progress cursor, event log and completed observations in `runs/website-v1.sqlite`. The launcher restarts a failed Omega worker up to three times per minute. After a machine or launcher restart, run the same startup command. A new Omega invocation skips committed stages. An interrupted isolated probe may execute again. An existing paused shift remains paused. A sandbox failure gets one automatic retry. If it persists, check Docker and the pinned image, then choose **Retry**. Run history shows up to 100 recent shifts. Use trusted local storage. This mechanism does not reconcile unrelated legacy container reservations.

For an opt-in test with its own temporary database and worker, set `$env:EVOLVE_TEST_LAB='1'` and run `python -m unittest discover -s tests/pipeline -p test_website_recovery.py`. This contacts public GitHub, uses Docker and terminates the test worker during a run.

## Current development checks

Python's standard library runs the isolated primitive tests:

```powershell
python scripts/test_python.py
```

The runner discovers each test directory separately, including nested integration directories. Review skipped tests in the output: optional Docker and Z3 checks need their respective dependencies. `python -m unittest discover -s tests` alone finds no tests because these directories are not Python packages.

The Omega adapter requires Node 22.18+ and installed dependencies: `npm.cmd --prefix apps/orchestrator ci` then `npm.cmd --prefix apps/orchestrator test` on Windows. To prepare the checked-in synthetic fixture using real Omega, run `npm.cmd --prefix apps/orchestrator run demo` with a trusted Python installation. It prints a run ID and the path to its SQLite database under `runs/`. This static demonstration does not execute candidates or establish correctness or speed. To inspect it, start the local API with `python -m backend --database <printed-database-path> --port 8000 --origin http://localhost:3000`, then configure the web app as described in [backend/README.md](backend/README.md) and enter the printed run ID. The databases contain plaintext input and must remain private. Omega may replay tool calls after interruption; do not treat this demo as a crash recovery or unattended-run demonstration. See [its limitations](apps/orchestrator/README.md). The frontend builds with `npm.cmd --prefix apps/web ci` followed by `npm.cmd --prefix apps/web run build`. The API is loopback-only and not safe for remote exposure. Docker Desktop was used for limited real-container smoke tests; daemon availability must be checked in each environment and those tests do not establish complete isolation. The `sandbox` runner's candidate-controlled results and timings are untrusted and cannot serve as correctness or benchmark evidence. The `verification` module supports only the documented bounded integer-expression subset. Static discovery, persisted strategy and immune records, and aggregate reporting are components of an incomplete, non-executing preparation pipeline; they do not yet form an autonomous run. An [offline preparation CLI](cli/README.md) is available on supported POSIX systems and fails closed on Windows.

For SonarQube, configure GitHub's `SONAR_TOKEN` secret and select CI-based analysis in the SonarQube project settings, disabling automatic analysis to avoid conflict. The workflow generates Python coverage before scanning and waits for the quality gate; it has not yet run. Do not change the event gate. See PROGRESS.md for blockers and missing requirements.
