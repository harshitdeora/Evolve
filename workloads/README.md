# Reproducible integer-array workloads

This module defines bounded, deterministic JSON inputs and compares **caller-supplied** duration observations. It also provides an opt-in connection to the pipeline's restricted Docker benchmark for functions accepting one integer array. The comparison helper does not execute code or authenticate observations. Neither path verifies correctness or demonstrates a production speedup.

```python
from workloads import generate, compare_observations
from benchmarks.summary import Measurements

work = generate("small", "uniform", seed=42)
json_text = work.to_json()  # persist or transport as inert JSON
# Supply independently collected observations, not values from a candidate process.
# Both records must use work.fingerprint, and the same environment and unit.
baseline = Measurements(work.fingerprint, "environment-id", "ms", "baseline-source", [], baseline_samples)
candidate = Measurements(work.fingerprint, "environment-id", "ms", "candidate-source", [], candidate_samples)
result = compare_observations(work, baseline, candidate)
```

The example intentionally does not define `baseline_samples` or `candidate_samples`:
provide real observations from an independently controlled collection protocol.
The fingerprint binds the records to the specific workload content as a caller
assertion; it does not establish that anyone actually ran that content or that the
source was trustworthy. Environment, unit and provenance are also caller claims.
Results do not establish behavioral equivalence, security, or eligibility for a
performance optimization. See `benchmarks/README.md` for thresholds, minimum five
samples per record, warmups, limitations, and independent correctness requirements.

## Measuring a scenario in the pipeline

`measure_workload(store, run_id, candidate_id, baseline_source, candidate_source, workload, runner, **benchmark_options)` passes one generated integer array to the pipeline benchmark. Its scenario identity is the workload fingerprint, so distinct workloads get distinct checkpoints and identical retries replay. The caller must ensure the target accepts that input, and a prior sampled match with identical source and runner is required. Benchmarking uses separate restricted Docker invocations and the parent clock, including startup and teardown; timings are not isolated function measurements. Results remain simulated, untrusted, unverified and ineligible, and are not production predictions. This does not simulate concurrency, request volume, or configurable resource limits. See `pipeline/README.md` for configuration, provenance, replay and security limitations.

## Definition and stability

`generate(size, distribution, seed)` accepts an integer size 1–10,000 or presets
`small` (32), `medium` (512), `large` (4096), and an integer seed from 0 through
2**64-1 (booleans excluded). All values are integers in 0–999. The distributions are:

- `uniform`: SHA-256 stream values reduced modulo 1000 (nearly uniform, not exact).
- `few_unique`: stream values modulo 4.
- `skewed`: zero when stream value modulo 10 is less than 9, otherwise the integer
  divided by 10 modulo 1000; the latter branch may also produce zero.
- `sorted` and `reverse`: the same values as `uniform`, sorted ascending or descending.

Version `evolve-integers-v1` hashes the ASCII prefix `evolve-integers-v1` followed
by a zero byte, the seed encoded as 8-byte unsigned big-endian, and each zero-based
counter encoded likewise. The first 8 digest bytes are interpreted as an unsigned
big-endian integer, then transformed as above. This fixed algorithm avoids reliance
on the Python random implementation. Change the version if the algorithm changes.

The payload has `version`, `seed`, `distribution`, `size`, and `values` fields.
Its fingerprint is `sha256:` plus the lowercase SHA-256 hex digest of the ASCII JSON
payload encoded with sorted keys, separators `,` and `:`, and ASCII escaping. The
exported JSON adds the `fingerprint` field after hashing; the hash does not include
itself. The same canonical encoding is used for export. A directly constructed
`Workload` is range-validated but not verified against the generator; its hash
identifies its actual fields, not proof that the seeded algorithm produced them.
Do not treat hashes as authentication or accept untrusted input without suitable
limits at the transport boundary.

Run `python -m unittest discover -s tests/workloads -v` from the repository root.
