#!/usr/bin/env python3
"""Run a bounded, unverified real catalog sample; see scripts/README.md."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from database.store import Store
from pipeline import prepare, sample
from sandbox import DockerRunner
from validation import ReferenceCase


def emit(event, **fields):
    print(json.dumps({"timestamp_utc": datetime.now(timezone.utc).isoformat(),
                      "event": event, **fields}, separators=(",", ":")), flush=True)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # Argument values may contain credentials or sensitive paths.
        raise ValueError("invalid arguments")


def main(argv=None):
    parser = Parser(description="Real, bounded catalog sample evidence (not verification).")
    parser.add_argument("--database", required=True, help="persistent SQLite file path")
    parser.add_argument("--run-id", required=True, help="stable run ID for checkpoint reconciliation")
    stage = "configuration"
    store = None
    try:
        args = parser.parse_args(argv)
        if (not args.database.strip() or args.database == ':memory:'
                or args.database.startswith('file:')):
            raise ValueError("persistent file required")
        image = os.environ.get("EVOLVE_DOCKER_IMAGE", "")
        runner = DockerRunner(image, "ordered_unique", 30,
                              docker_host=os.environ.get("EVOLVE_DOCKER_HOST"))
        source = (ROOT / "demo-repositories/catalog/catalog.py").read_text(encoding="utf-8")
        # Snapshot identity, not a claim about a Git commit.
        snapshot = "sha256:" + hashlib.sha256(source.encode("utf-8")).hexdigest()
        store = Store(Path(args.database))
        stage = "prepare"
        prepared = prepare(store, args.run_id, "demo-repositories/catalog", snapshot,
                           {"catalog.py": source}, input_domain="json")
        emit("prepare_completed")
        candidate = next(c for c in prepared["candidates"] if c["strategy"] == "ordered_unique_json")
        cases = [ReferenceCase("order", [5, 2, 5, 1], [5, 2, 1], "catalog fixture:order"),
                 ReferenceCase("unhashable", [[1], {"x": 1}, [1]], [[1], {"x": 1}], "catalog fixture:unhashable"),
                 ReferenceCase("numeric", [True, 1, 1.0, 0, False], [True, 0], "catalog fixture:numeric")]
        stage = "sample"
        replay = store.stage_result(args.run_id, "pipeline.sample." + candidate["id"] + ".complete") is not None
        result = sample(store, args.run_id, candidate["id"], source, candidate["source"], cases, runner)
        # A replay invokes sample but does not execute containers again.
        status = result["status"]
        if status not in ("sampled_match", "candidate_mismatch", "baseline_mismatch"):
            raise ValueError("unexpected sample status")
        store.close()
        store = None
        emit("sample_completed", disposition="checkpoint_replay" if replay else "executed",
             status=status, trusted=False, verified=False, eligible=False)
        return 0 if status == "sampled_match" else 1
    except Exception:
        # Do not print exceptions, case data, source, paths, image names or credentials.
        emit("operation_failed", stage=stage)
        return 1
    finally:
        if store is not None:
            try:
                store.close()
            except Exception:
                pass


if __name__ == "__main__":
    sys.exit(main())
