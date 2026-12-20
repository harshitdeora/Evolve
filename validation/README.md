# Sampled differential execution

`execute` runs the baseline and candidate in separate invocations of the same
`DockerRunner`, each of which creates a fresh restricted container. Supply a
nonempty list of `ReferenceCase` objects with independently established expected
JSON values and evidence references. Expected values, case IDs, and evidence are
not passed to either container; inputs necessarily are. The coordinator compares
both returned output batches with the host-held reference using immune comparison
and records discrepancies in `ImmuneMemory`. Mismatch IDs are phase-prefixed
SHA-256 hashes of the supplied case IDs. Use stable, unique case IDs for each
experiment and serialize concurrent writes; reuse with different observations or
evidence raises a conflict. Storage failures may leave partial records: reconcile
and retry with identical evidence and outcomes.

All data are bounded and snapshotted, but validation cannot undo memory already
allocated by the caller. Execution, malformed/incomplete output, and storage
errors raise rather than returning a result. Exceptions are not counterexamples.
The baseline must match the reference as well as the candidate for
`matches_reference` to be true. That flag is **only a sampled observation**:
results are untrusted, never verified or eligible, and timings are discarded.
The in-container Python harness is accessible to hostile source and can be
manipulated; this does not independently authenticate outputs or establish
correctness, security, or speed. The caller is responsible for independent
reference provenance and selecting representative cases. Docker isolation
requires a correctly configured local daemon, kernel, and trusted, locally
provisioned digest-pinned image; it is not equivalent to a VM.

Run unit tests with `python -m unittest discover -s tests/validation -v`. The
real Docker integration test is opt-in by setting `EVOLVE_DOCKER_IMAGE` to a
locally available digest-pinned image; `EVOLVE_DOCKER_HOST` may select a
DockerRunner-supported local endpoint. No image is pulled. A skipped test is not
evidence that the real isolation or execution path works.
