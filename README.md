# EVOLVE — Autonomous Software Evolution Engine

**Code is no longer static. It evolves.**  
Your software evolves while you sleep.

EVOLVE is an in-development Python-first research laboratory for discovering bottlenecks, generating competing implementations, challenging them with independent evidence and retaining measured evolutionary knowledge. It is intended to use Tirion for development and Future AGI Omega for runtime orchestration. No autonomous execution, security, quality gate or hackathon compliance is claimed merely by this description.

Read [the implementation plan](IMPLEMENTATION_PLAN.md), [architecture](ARCHITECTURE.md), [decisions](DECISIONS.md) and [actual progress](PROGRESS.md). The complete specification is `docs/EVOLVE_Project_Blueprint.pdf` and the user’s updated requirements. Do not execute untrusted repositories on the host. No credentials belong in Git.

## Development and event

The event [rules](https://www.wemakedevs.org/hackathons/nightshift/rules) require Tirion development, Omega runtime, an unchanged passing SonarQube gate on main, a genuine six-hour unattended run with logs, crash recovery, an open-source public repo and a three-minute maximum demo. Confirm project creation and event eligibility independently. The active development agent is Tirion using OpenAI GPT-6.1 Terra; update this list if other AI development tools are used. ChatGPT Plus is not an API credit guarantee. No event outcome has been verified.

## Current development checks

The repository is an incomplete foundation, not a deployable autonomous engine. Python's standard library runs the isolated primitive tests:

```powershell
python -m unittest discover -s tests/engine -v
python -m unittest discover -s tests/database -v
```

The Omega adapter requires Node 22.18+ and installed dependencies: `npm.cmd --prefix apps/orchestrator ci` then `npm.cmd --prefix apps/orchestrator test` on Windows. Its real SDK inspect-only workflow uses deterministic tools and does not constitute an autonomous EVOLVE agent run. See [its limitations](apps/orchestrator/README.md). The frontend builds with `npm.cmd --prefix apps/web ci` followed by `npm.cmd --prefix apps/web run build`. A limited loopback-only read API is described in [backend/README.md](backend/README.md); it exposes run metadata, restricted UUIDv4/UUIDv5 lineage and aggregate report counts but not run creation, and is not safe for remote exposure. Docker Desktop was used for limited real-container smoke tests; daemon availability must be checked in each environment and those tests do not establish complete isolation. The `sandbox` runner's candidate-controlled results and timings are untrusted and cannot serve as correctness or benchmark evidence. The `verification` module supports only the documented bounded integer-expression subset. Static discovery, persisted strategy and immune records, and aggregate reporting are components of an incomplete, non-executing preparation pipeline; they do not yet form an autonomous run. An [offline preparation CLI](cli/README.md) is available on supported POSIX systems and fails closed on Windows.

For SonarQube, configure GitHub's `SONAR_TOKEN` secret and select CI-based analysis in the SonarQube project settings, disabling automatic analysis to avoid conflict. The workflow generates Python coverage before scanning and waits for the quality gate; it has not yet run. Do not change the event gate. See PROGRESS.md for blockers and missing requirements.
