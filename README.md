# EVOLVE — Autonomous Software Evolution Engine

**Code is no longer static. It evolves.**  
Your software evolves while you sleep.

EVOLVE is an in-development Python-first research laboratory for discovering bottlenecks, generating competing implementations, challenging them with independent evidence and retaining measured evolutionary knowledge. It is intended to use Tirion for development and Future AGI Omega for runtime orchestration. No autonomous execution, security, quality gate or hackathon compliance is claimed merely by this description.

Read [the implementation plan](IMPLEMENTATION_PLAN.md), [architecture](ARCHITECTURE.md), [decisions](DECISIONS.md) and [actual progress](PROGRESS.md). The complete specification is `docs/EVOLVE_Project_Blueprint.pdf` and the user’s updated requirements. Do not execute untrusted repositories on the host. No credentials belong in Git.

## Development and event

The event [rules](https://www.wemakedevs.org/hackathons/nightshift/rules) require Tirion development, Omega runtime, an unchanged passing SonarQube gate on main, a genuine six-hour unattended run with logs, crash recovery, an open-source public repo and a three-minute maximum demo. Confirm project creation and event eligibility independently. Development tools reported for this project include Tirion with OpenAI GPT-6.1 Terra and OpenAI Codex (GPT-6); the latter contributed the local test runner and Omega fixture demo. ChatGPT Plus is not an API credit guarantee. No event outcome has been verified.

## Current development checks

For the local interface, install Node.js 22.18+ and Python 3.10+, run `npm --prefix apps/web ci` once, then run `python scripts/start_local.py` from the repository root. Open `http://127.0.0.1:3000` and press Ctrl+C in the terminal to stop. The command creates `runs/local.sqlite` and starts the web development server and loopback API. Repository inspection works for public GitHub repositories. Run creation and autonomous execution are still under development.

The repository is an incomplete foundation, not a deployable autonomous engine. Python's standard library runs the isolated primitive tests:

```powershell
python scripts/test_python.py
```

The runner discovers each test directory separately, including nested integration directories. Review skipped tests in the output: optional Docker and Z3 checks need their respective dependencies. `python -m unittest discover -s tests` alone finds no tests because these directories are not Python packages.

The Omega adapter requires Node 22.18+ and installed dependencies: `npm.cmd --prefix apps/orchestrator ci` then `npm.cmd --prefix apps/orchestrator test` on Windows. To prepare the checked-in synthetic fixture using real Omega, run `npm.cmd --prefix apps/orchestrator run demo` with a trusted `python` on PATH. It prints a run ID and the path to its SQLite database under `runs/`. This static demonstration does not execute candidates or establish correctness or speed. To inspect it, start the local API with `python -m backend --database <printed-database-path> --port 8000 --origin http://localhost:3000`, then configure the web app as described in [backend/README.md](backend/README.md) and enter the printed run ID. The databases contain plaintext input and must remain private. Omega may replay tool calls after interruption; do not treat this demo as a crash recovery or unattended-run demonstration. See [its limitations](apps/orchestrator/README.md). The frontend builds with `npm.cmd --prefix apps/web ci` followed by `npm.cmd --prefix apps/web run build`. The API is loopback-only and not safe for remote exposure. Docker Desktop was used for limited real-container smoke tests; daemon availability must be checked in each environment and those tests do not establish complete isolation. The `sandbox` runner's candidate-controlled results and timings are untrusted and cannot serve as correctness or benchmark evidence. The `verification` module supports only the documented bounded integer-expression subset. Static discovery, persisted strategy and immune records, and aggregate reporting are components of an incomplete, non-executing preparation pipeline; they do not yet form an autonomous run. An [offline preparation CLI](cli/README.md) is available on supported POSIX systems and fails closed on Windows.

For SonarQube, configure GitHub's `SONAR_TOKEN` secret and select CI-based analysis in the SonarQube project settings, disabling automatic analysis to avoid conflict. The workflow generates Python coverage before scanning and waits for the quality gate; it has not yet run. Do not change the event gate. See PROGRESS.md for blockers and missing requirements.
