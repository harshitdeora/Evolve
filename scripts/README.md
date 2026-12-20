# Real sample-repository evidence command

`catalog_sample_evidence.py` is an explicitly **real, bounded sample**, not a six-hour run, benchmark, verification, promotion or PR. It statically prepares the checked-in `demo-repositories/catalog/catalog.py` with `input_domain='json'`, selects the `ordered_unique_json` proposal, then samples the baseline and candidate using three independently specified host-held reference cases. Expected values and evidence do not enter the containers. The Docker harness and candidate outputs are untrusted; even a matching sample is neither proof of equivalence nor eligibility for promotion.

Provision and start a trusted local Docker daemon yourself, and separately provision a trusted Python image locally by digest. The command never starts Docker or pulls an image. On PowerShell, for example:

```powershell
$env:EVOLVE_DOCKER_IMAGE = 'python@sha256:<locally-provisioned-digest>'
# Optional; only endpoints supported by DockerRunner are accepted:
# $env:EVOLVE_DOCKER_HOST = 'npipe:////./pipe/dockerDesktopLinuxEngine'
python scripts/catalog_sample_evidence.py --database C:\private\catalog-evidence.sqlite --run-id catalog-sample-1
```

Replace the placeholder with an actual digest, use a private persistent SQLite file and a stable, nonsecret run ID. The command uses the source's SHA-256 snapshot identity, **not** a claimed Git commit. Use a new run ID for changed source, cases, image or configuration. A completed sample checkpoint is replayed without Docker execution; `disposition` distinguishes `checkpoint_replay` from `executed`. Interrupted operations can execute again before checkpointing; reconcile failures before retrying. Serialize writers for a run. The database and SQLite sidecars contain source, cases, candidate outputs and configuration in plaintext; restrict access and do not use sensitive data. Never treat redacted console output as sanitizing the database.

Each stdout line is a UTC-timestamped JSON event for a completed prepare/sample call or a failed operation. The sample event contains only its status and trust flags, not source, case values, image, paths, credentials, observations or timing metrics. A mismatch or operation failure exits nonzero; a sampled match exits zero but is still untrusted and ineligible. Failure details are deliberately suppressed. Help output is ordinary text. No candidate executes on the host, and no automatic promotion or PR occurs. The sandbox relies on a correctly configured trusted local daemon and kernel; Docker is not a VM. See `sandbox/README.md` and `pipeline/README.md` for limits and checkpoint semantics.

Run mocked tests with `python -m unittest discover -s tests/scripts -v`. To also run the real-Docker test, set `EVOLVE_RUN_REAL_CATALOG_SAMPLE=1`, `EVOLVE_DOCKER_IMAGE` and optionally `EVOLVE_DOCKER_HOST` as above. The real test requires an already-running daemon and provisioned image; it does not provision either.
