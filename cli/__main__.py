"""Prepare explicitly selected local Python files, without executing them."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
import sys

from database.store import Store
from pipeline import prepare

MAX_FILES = 500
MAX_FILE_BYTES = 1_000_000
MAX_TOTAL_BYTES = 5_000_000
MAX_PATH = 1024


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # Arguments may themselves contain secrets; do not echo them.
        raise ValueError("invalid command arguments")


def _parts(path):
    if (not path or len(path) > MAX_PATH or "\\" in path or ":" in path
            or "\x00" in path or any(p in ("", ".", "..") for p in path.split("/"))):
        raise ValueError("invalid source path")
    if not path.endswith(".py"):
        raise ValueError("source must be Python")
    return path.split("/")


def _open_root(root):
    # Walk from / using directory descriptors: no path component may redirect us.
    # On platforms lacking these primitives, fail closed rather than follow links.
    if (os.name != "posix" or not hasattr(os, "O_NOFOLLOW")
            or not hasattr(os, "O_DIRECTORY") or os.open not in os.supports_dir_fd):
        raise ValueError("safe snapshot acquisition is unavailable on this platform")
    if not os.path.isabs(root) or len(root) > MAX_PATH:
        raise ValueError("source directory must be an absolute path")
    parts = root.split("/")[1:]
    if any(p in ("", ".", "..") for p in parts) and root != "/":
        raise ValueError("invalid source directory")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open("/", flags)
    try:
        for part in ([] if root == "/" else parts):
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        return fd
    except BaseException:
        os.close(fd)
        raise


def snapshot(root, paths):
    if not paths or len(paths) > MAX_FILES or len(set(paths)) != len(paths):
        raise ValueError("invalid source selection")
    for path in paths:
        _parts(path)
    root_fd = _open_root(root)
    sources = {}
    total = 0
    try:
        for path in sorted(paths):
            parts = _parts(path)
            parent = os.dup(root_fd)
            try:
                for part in parts[:-1]:
                    child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
                    os.close(parent)
                    parent = child
                # NONBLOCK prevents hanging on a FIFO; fstat rejects non-regular files.
                fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
                try:
                    if not stat.S_ISREG(os.fstat(fd).st_mode):
                        raise ValueError("source is not a regular file")
                    chunks = []
                    remaining = min(MAX_FILE_BYTES, MAX_TOTAL_BYTES - total) + 1
                    while remaining:
                        chunk = os.read(fd, min(remaining, 65536))
                        if not chunk:
                            break
                        chunks.append(chunk)
                        remaining -= len(chunk)
                    data = b"".join(chunks)
                    total += len(data)
                    if len(data) > MAX_FILE_BYTES or total > MAX_TOTAL_BYTES:
                        raise ValueError("source byte limit exceeded")
                    sources[path] = data.decode("utf-8")
                finally:
                    os.close(fd)
            finally:
                os.close(parent)
    finally:
        os.close(root_fd)
    return sources


def main(argv=None):
    parser = Parser(description="Offline, non-executing local snapshot preparation")
    parser.add_argument("--source-dir", required=True, help="absolute authorized directory")
    parser.add_argument("--authorize-local", action="store_true", required=True,
                        help="confirm permission to read the selected local files")
    parser.add_argument("--db", required=True, help="absolute SQLite path in a trusted private directory")
    parser.add_argument("--run-id", required=True, help="stable opaque identifier for retries")
    parser.add_argument("--file", action="append", required=True, help="relative POSIX Python path; repeat")
    try:
        args = parser.parse_args(argv)
        if not args.authorize_local or not os.path.isabs(args.db) or args.db == ":memory:":
            raise ValueError("explicit authorization and absolute database path required")
        if not args.run_id.strip() or len(args.run_id) > 1024:
            raise ValueError("invalid run ID")
        # Prevent the store or its journals from being created inside the source tree.
        root = os.path.realpath(args.source_dir)
        db = os.path.realpath(args.db)
        if os.path.commonpath((root, db)) == root:
            raise ValueError("database must be outside source directory")
        sources = snapshot(args.source_dir, args.file)
        encoded = json.dumps(sorted(sources.items()), ensure_ascii=True, separators=(",", ":"))
        identity = "snapshot-sha256:" + hashlib.sha256(encoded.encode("utf-8")).hexdigest()
        store = Store(args.db)
        try:
            result = prepare(store, args.run_id, "local-snapshot", identity, sources)
        finally:
            store.close()
        print(json.dumps({"status": "prepared", "files": len(sources),
                          "baselines": len(result["baselines"]), "proposals": len(result["candidates"]),
                          "verified": False, "autonomous": False}))
        return 0
    except Exception:
        print("Preparation failed; check authorization, paths, limits, source and database.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
