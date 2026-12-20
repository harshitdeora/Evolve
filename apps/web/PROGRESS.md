# Web progress

See the [website execution and recovery update](../../PROGRESS.md) and [startup guide](../../README.md) for the current local workflow. The following entries describe earlier work.

The responsive workspace uses the backend's documented read-only run, variants and report endpoints when `NEXT_PUBLIC_API_URL` is configured at build time. Browser access requires the backend's exact trusted CORS origin. A configured URL does not establish backend health. The immune and Pareto views show the raw variants response, not specialized analysis.

The laboratory and time-machine views provide an interactive SVG graph of returned stored variants and parent links, with filtering, selection and zoom. Missing parents and omitted-record counts are disclosed. This is not replay, a diff, evaluation evidence or a correctness finding.

Adversarial activity, universes, formal verification, strategy analytics, history, workloads, PR review and repository connection now have dedicated navigation and explain which information or operations the current API does not provide. History links to stored ancestry and workloads to the report's job counts, without implying they provide full history or verification. No data or integration status is simulated.

Run creation, live events, pause/resume, detailed verification, workload details, cross-run history, full time-machine replay, repository connection and PR operations remain unimplemented. The backend intentionally publishes only a limited allowlist; report benchmark and equivalence fields are null, and job counts do not establish verification success.
