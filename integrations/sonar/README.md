# SonarQube Cloud read-only client

`SonarClient(token, region="eu")` provides `issues(project_key, branch=None, pull_request=None)` and `quality_gate(...)`. Region can be `eu`, `us`, or `au`. The token must come from external secret configuration, not source control. Only GET requests to the official regional v1 hosts are made. Redirects and environment proxies are disabled; requests time out and response bodies are bounded at 2 MiB. Errors are sanitized and raise `SonarError`, never a passing gate. The returned gate is the raw `projectStatus` object: only `status == "OK"` is passing; `WARN`, `ERROR`, `NONE`, errors and missing data are not passing. A successful gate response is not itself evidence that a specific analysis was assessed.

Issues are deliberately **capped at 100**: a response reporting more, inconsistent paging, missing or duplicate issue keys, or an incomplete result raises `SonarError`; no partial results are returned. This is not a snapshot guarantee if Sonar data changes concurrently, nor proof that the caller has access to every project issue. Check caller permissions and use an analysis-specific verification strategy when needed. No retries are performed, including on rate limits.

## Discovery conversion (offline)

`discovery_issues(issues, project_key=...)` converts the list returned by `SonarClient.issues` to detached, minimal inputs for `discovery.rank_sources` or `pipeline.prepare(..., issues=...)`. The caller supplies the list: conversion makes no requests and does not authenticate it. At most 100 records are accepted; keys must be unique and bounded, components must have the exact expected project prefix and a canonical relative POSIX path, and severity and optional line values must be supported. Invalid, unsupported, project-level or conflicting records fail the entire conversion rather than being silently discarded. Issues without lines remain unmatched in discovery. Only component path, severity and line are retained; other Sonar data is not verified or preserved. No partial list is returned on error.

```python
from integrations.sonar import discovery_issues
from discovery import rank_sources

# supplied_issues is a caller-acquired list, for example from client.issues(...).
inputs = discovery_issues(supplied_issues, project_key="example-project")
ranking = rank_sources({"src/example.py": "def f():\n    return 1\n"}, inputs)
```

The caller must independently authenticate acquisition and bind it to the intended project, branch, analysis and source snapshot, and establish completeness and permissions. Conversion cannot prove any of these, nor can it establish a finding's truth. Rankings are unverified prioritization hints, not evidence of correctness, performance, eligibility, or a quality gate result. The quality-gate API and its fail-closed semantics are unchanged. Do not persist sensitive issue contents; pipeline checkpoints persist its supplied inputs or derived ranking.

Official sources: [Cloud Web API and bearer authentication](https://docs.sonarsource.com/sonarqube-cloud/appendices/web-api), [issues search](https://sonarcloud.io/web_api/api/issues/search), [issues response example](https://sonarcloud.io/api/webservices/response_example?controller=api%2Fissues&action=search), [quality gate response example](https://sonarcloud.io/api/webservices/response_example?controller=api%2Fqualitygates&action=project_status). The latter endpoint currently responds to `GET /api/qualitygates/project_status?projectKey=...`; it is not listed in the current public v1 service listing, despite its hosted example and observed public-project response. Availability and contract may change.

Only mocked HTTP tests have exercised this client; authenticated operation, private-project permissions, real gate status and regional availability are **unverified**. Run `python -m unittest discover -s tests/integrations/sonar -v` from the repository root.
