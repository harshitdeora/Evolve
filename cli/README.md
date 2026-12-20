# Offline local preparation

From the EVOLVE repository root on POSIX with Python, for example:

```sh
python -m cli --source-dir /absolute/authorized/project --authorize-local \
  --db /absolute/private/evolve.sqlite --run-id opaque-stable-id \
  --file src/module.py --file other.py
python -m unittest discover -s tests/cli -v
```

Only explicitly named UTF-8 Python files are read. `--authorize-local` confirms you have permission to read them. The absolute source directory and all selected components must be non-symlinks; relative names are canonical POSIX paths. Limits: 500 files, 1 MB per file, 5 MB total, 1024 characters per path. Directory-descriptor and no-follow support is required; platforms without it, including Windows, fail closed. This is not a filesystem snapshot: keep the source tree stable during acquisition; concurrent writes or hard links can change file content and hard links cannot establish provenance. It does not traverse directories or read repository instructions. Supply only authorized, non-sensitive files; no secret detection is performed.

SQLite must be an absolute path outside the source directory, in a trusted, local, private directory controlled by the operator. SQLite and its WAL/journal can contain full source, patches, paths and metadata; protect, retain and delete them accordingly. Do not use untrusted database paths, existing untrusted SQLite files, network filesystems or concurrent writers. The command does not open the network. It stores a content-derived snapshot identity, **not** a Git commit or authenticated provenance. Keep a stable run ID and identical inputs for retries; the pipeline rejects conflicting retries and can retain partial checkpoints after failures. A successful JSON summary has only aggregate counts and does not expose source, file names, IDs or errors from source. Errors are deliberately generic. Output and database path arguments should not contain secrets.

Preparation uses static parsing and produces unverified proposals; it executes no repository code, performs no independent testing or benchmarks and is not an autonomous run, promotion, or evidence of improvement. `prepared` can include zero proposals. No source or generated candidate should be executed on the host.
