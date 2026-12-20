# Morning report evidence aggregates

The morning report's `evidence` object summarizes recognized persisted pipeline
completion records. The reporting interval is UTC, inclusive of its start and
exclusive of its end, based on stage completion time. The aggregate is a view of
**untrusted, unauthenticated stored claims**, not independent validation, proof of
correctness, verified improvement, or promotion eligibility. Even a reported
`equivalent` status is only a recorded claim under its modeled assumptions.

- `sample_status_counts` has fixed keys `sampled_match`, `baseline_mismatch`,
  and `candidate_mismatch`. Matching samples are not verification.
- `verification_status_counts` has fixed keys `equivalent`, `counterexample`,
  `unsupported`, `timeout`, `unknown`, and `unavailable`.
- `benchmark_records` counts accepted benchmark completion records;
  `benchmark_baseline_container_calls` and
  `benchmark_candidate_container_calls` count measured sample calls per side,
  **excluding warmups**. These are stored claims, not authenticated execution
  logs; the recorded measurements include the entire runner invocation.
- `malformed_records` counts recognized completion records that cannot be
  accepted, including invalid timestamps or payloads. Such records do not
  contribute to the status or benchmark totals.
- `scanned_records` counts stage rows examined, including unrelated stages and
  rows outside the requested interval. `scan_truncated` means more rows existed
  than the scan limit: the resulting aggregates are incomplete and must not be
  treated as totals. The scan follows insertion order and is not a representative
  sample. Currently it examines at most 10,000 rows and decodes at most 1 MiB
  per payload; an oversized recognized in-period payload is malformed.

JSON and Markdown render controlled labels and counts, not raw checkpoint
payloads. Counts reflect the current database snapshot, not independently
established facts. Other report sections may still identify full benchmark
results, correctness/proofs, or lineage/improvements as unavailable: aggregate
claims are not a substitute for those validated results.
