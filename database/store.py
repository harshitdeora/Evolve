"""SQLite storage for checkpointed work; does not execute experiment code."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def open_database(path: str | Path, *, timeout: int) -> sqlite3.Connection:
    """Accept a filesystem path, never a caller-selected SQLite URI or VFS."""
    name = str(path)
    if name == ":memory:":
        return sqlite3.connect(":memory:", timeout=timeout)
    if not name or name.lower().startswith("file:") or "\x00" in name:
        raise ValueError("Expected a database file path")
    target = Path(name).resolve()
    if target.drive.startswith("\\\\") or any(":" in part for part in target.parts[1:]):
        raise ValueError("Expected a local database file")
    if target.exists() and not target.is_file():
        raise ValueError("Expected a regular database file")
    return sqlite3.connect(target, timeout=timeout, uri=False)


class Store:
    def __init__(self, path: str | Path):
        self.connection = open_database(path, timeout=30)
        self.connection.execute("PRAGMA foreign_keys = ON")
        self.connection.execute("PRAGMA journal_mode = WAL")
        self._migrate()

    def _migrate(self) -> None:
        with self.connection:
            self.connection.executescript("""
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY, repository TEXT NOT NULL,
                    baseline_commit TEXT NOT NULL, status TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS stages (
                    run_id TEXT NOT NULL REFERENCES runs(id), stage_key TEXT NOT NULL,
                    result_json TEXT NOT NULL, completed_at TEXT NOT NULL,
                    PRIMARY KEY (run_id, stage_key)
                );
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL REFERENCES runs(id),
                    occurred_at TEXT NOT NULL, kind TEXT NOT NULL, details_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS events_by_run ON events(run_id, id);
                CREATE TABLE IF NOT EXISTS memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, repository TEXT NOT NULL,
                    category TEXT NOT NULL CHECK (category IN
                      ('evolutionary', 'immune', 'strategy', 'checkpoint')),
                    fingerprint TEXT NOT NULL, payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL, UNIQUE(repository, category, fingerprint)
                );
                CREATE INDEX IF NOT EXISTS memories_lookup ON memories(repository, category);
                CREATE TABLE IF NOT EXISTS jobs (
                    run_id TEXT NOT NULL REFERENCES runs(id), job_key TEXT NOT NULL,
                    payload_json TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
                    attempts INTEGER NOT NULL DEFAULT 0, lease_owner TEXT, lease_until REAL,
                    result_json TEXT, PRIMARY KEY(run_id, job_key)
                );
                CREATE INDEX IF NOT EXISTS jobs_claim ON jobs(status, lease_until);
                CREATE TABLE IF NOT EXISTS variants (
                    id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(id),
                    generation INTEGER NOT NULL CHECK(generation >= 0),
                    strategy TEXT NOT NULL, source_hash TEXT NOT NULL,
                    patch TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS variants_by_run ON variants(run_id, generation);
                CREATE TABLE IF NOT EXISTS variant_parents (
                    child_id TEXT NOT NULL REFERENCES variants(id),
                    parent_id TEXT NOT NULL REFERENCES variants(id),
                    PRIMARY KEY(child_id, parent_id), CHECK(child_id != parent_id)
                );
            """)
            self.connection.execute(
                "INSERT OR IGNORE INTO schema_migrations VALUES (1, ?)", (utc_now(),)
            )
            columns = {row[1] for row in self.connection.execute("PRAGMA table_info(jobs)")}
            if "lease_token" not in columns:
                self.connection.execute("ALTER TABLE jobs ADD COLUMN lease_token TEXT")
            self.connection.execute(
                "INSERT OR IGNORE INTO schema_migrations VALUES (2, ?)", (utc_now(),)
            )

    def create_run(self, run_id: str, repository: str, baseline_commit: str) -> None:
        with self.connection:
            self.connection.execute(
                "INSERT INTO runs VALUES (?, ?, ?, 'created', ?)",
                (run_id, repository, baseline_commit, utc_now()),
            )

    def complete_stage(self, run_id: str, key: str, result: dict[str, Any]) -> bool:
        """Atomically save the first completion and its event, returning whether inserted."""
        encoded = json.dumps(result, sort_keys=True, allow_nan=False)
        with self.connection:
            cursor = self.connection.execute(
                "INSERT OR IGNORE INTO stages VALUES (?, ?, ?, ?)",
                (run_id, key, encoded, utc_now()),
            )
            if cursor.rowcount:
                self.connection.execute(
                    "INSERT INTO events(run_id, occurred_at, kind, details_json) VALUES (?, ?, ?, ?)",
                    (run_id, utc_now(), "stage_completed", json.dumps({"stage": key})),
                )
            return cursor.rowcount == 1

    def stage_result(self, run_id: str, key: str) -> dict[str, Any] | None:
        row = self.connection.execute(
            "SELECT result_json FROM stages WHERE run_id = ? AND stage_key = ?", (run_id, key)
        ).fetchone()
        return json.loads(row[0]) if row else None

    def remember(self, repository: str, category: str, fingerprint: str, payload: dict[str, Any]) -> None:
        with self.connection:
            self.connection.execute(
                "INSERT INTO memories(repository, category, fingerprint, payload_json, created_at) "
                "VALUES (?, ?, ?, ?, ?) ON CONFLICT(repository, category, fingerprint) "
                "DO UPDATE SET payload_json=excluded.payload_json, created_at=excluded.created_at",
                (repository, category, fingerprint, json.dumps(payload, allow_nan=False), utc_now()),
            )

    def remember_once(self, repository: str, category: str, fingerprint: str,
                      payload: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
        """Insert once and return the persisted payload without overwriting it.

        This serializes competing calls through the SQLite unique constraint; the
        separate upsert-based remember method can still overwrite the same key.
        """
        encoded = json.dumps(payload, allow_nan=False)
        with self.connection:
            cursor = self.connection.execute(
                "INSERT INTO memories(repository, category, fingerprint, payload_json, created_at) "
                "VALUES (?, ?, ?, ?, ?) ON CONFLICT(repository, category, fingerprint) DO NOTHING",
                (repository, category, fingerprint, encoded, utc_now()),
            )
            row = self.connection.execute(
                "SELECT payload_json FROM memories WHERE repository = ? AND category = ? AND fingerprint = ?",
                (repository, category, fingerprint),
            ).fetchone()
            return cursor.rowcount == 1, json.loads(row[0])

    def recall(self, repository: str, category: str) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            "SELECT payload_json FROM memories WHERE repository = ? AND category = ? ORDER BY id",
            (repository, category),
        )
        return [json.loads(row[0]) for row in rows]

    def record_variant(self, run_id: str, variant_id: str, generation: int, strategy: str,
                       source_hash: str, patch: str, parents: list[str]) -> None:
        """Store provenance atomically, requiring earlier parents from this run.

        This records provenance only: it does not mark a variant verified or eligible.
        """
        import re
        if (not all(isinstance(x, str) and x for x in (run_id, variant_id, strategy))
                or type(generation) is not int or generation < 0
                or not isinstance(source_hash, str) or not re.fullmatch(r"[a-f0-9]{64}", source_hash)
                or not isinstance(patch, str) or len(patch.encode('utf-8')) > 1_000_000
                or not isinstance(parents, list) or len(parents) > 2
                or any(not isinstance(p, str) or not p for p in parents)
                or len(set(parents)) != len(parents)
                or (generation == 0) != (len(parents) == 0)):
            raise ValueError("invalid variant provenance")
        with self.connection:
            for parent in parents:
                row = self.connection.execute(
                    "SELECT generation FROM variants WHERE id=? AND run_id=?", (parent, run_id)
                ).fetchone()
                if row is None or row[0] >= generation:
                    raise ValueError("parent must belong to this run and an earlier generation")
            self.connection.execute(
                "INSERT INTO variants VALUES (?, ?, ?, ?, ?, ?, ?)",
                (variant_id, run_id, generation, strategy, source_hash, patch, utc_now()),
            )
            self.connection.executemany(
                "INSERT INTO variant_parents VALUES (?, ?)", [(variant_id, p) for p in parents]
            )

    def enqueue(self, run_id: str, key: str, payload: dict[str, Any]) -> bool:
        """Add a job once; existing jobs retain their original payload and status."""
        with self.connection:
            cursor = self.connection.execute(
                "INSERT OR IGNORE INTO jobs(run_id, job_key, payload_json) VALUES (?, ?, ?)",
                (run_id, key, json.dumps(payload, allow_nan=False)),
            )
            return cursor.rowcount == 1

    def claim(self, worker: str, now: float, lease_seconds: float, max_attempts: int) -> dict[str, Any] | None:
        """Lease the oldest available job atomically, including expired leases.

        A lease does not make side effects exactly once; workers must fence or
        reconcile external actions and renew leases before expiry.
        """
        import math
        import uuid
        if (not isinstance(worker, str) or not worker or not math.isfinite(now) or not math.isfinite(lease_seconds)
                or lease_seconds <= 0 or not math.isfinite(now + lease_seconds)
                or type(max_attempts) is not int or max_attempts < 1):
            raise ValueError("invalid lease parameters")
        self.connection.execute("BEGIN IMMEDIATE")
        try:
            self.connection.execute(
                "UPDATE jobs SET status='failed', lease_owner=NULL, lease_until=NULL, lease_token=NULL "
                "WHERE attempts >= ? AND (status='pending' OR (status='leased' AND lease_until <= ?))",
                (max_attempts, now),
            )
            row = self.connection.execute(
                "SELECT run_id, job_key, payload_json FROM jobs "
                "WHERE attempts < ? AND (status = 'pending' OR (status = 'leased' AND lease_until <= ?)) "
                "ORDER BY rowid LIMIT 1", (max_attempts, now),
            ).fetchone()
            token = uuid.uuid4().hex if row else None
            if row:
                self.connection.execute(
                    "UPDATE jobs SET status='leased', attempts=attempts+1, lease_owner=?, lease_until=?, lease_token=? "
                    "WHERE run_id=? AND job_key=?", (worker, now + lease_seconds, token, row[0], row[1]),
                )
            self.connection.commit()
        except BaseException:
            self.connection.rollback()
            raise
        return {"run_id": row[0], "key": row[1], "payload": json.loads(row[2]), "lease_token": token} if row else None

    def finish_job(self, run_id: str, key: str, worker: str, token: str, now: float, result: dict[str, Any]) -> bool:
        """Finish only with the current unexpired lease token and owner."""
        import math
        if not math.isfinite(now):
            raise ValueError("invalid time")
        with self.connection:
            cursor = self.connection.execute(
                "UPDATE jobs SET status='finished', result_json=?, lease_owner=NULL, lease_until=NULL, lease_token=NULL "
                "WHERE run_id=? AND job_key=? AND status='leased' AND lease_owner=? AND lease_token=? AND lease_until>?",
                (json.dumps(result, allow_nan=False), run_id, key, worker, token, now),
            )
            return cursor.rowcount == 1

    def renew_job(self, run_id: str, key: str, worker: str, token: str,
                  now: float, lease_seconds: float) -> bool:
        """Extend an unexpired lease without allowing stale attempts to renew it."""
        import math
        if (not math.isfinite(now) or not math.isfinite(lease_seconds) or lease_seconds <= 0
                or not math.isfinite(now + lease_seconds)):
            raise ValueError("invalid lease parameters")
        with self.connection:
            cursor = self.connection.execute(
                "UPDATE jobs SET lease_until=MAX(lease_until, ?) "
                "WHERE run_id=? AND job_key=? AND status='leased' AND lease_owner=? AND lease_token=? AND lease_until>?",
                (now + lease_seconds, run_id, key, worker, token, now),
            )
            return cursor.rowcount == 1

    def cancel_job(self, run_id: str, key: str) -> bool:
        """Prevent future claims/completion; does not terminate already running code."""
        with self.connection:
            cursor = self.connection.execute(
                "UPDATE jobs SET status='cancelled', lease_owner=NULL, lease_until=NULL, lease_token=NULL "
                "WHERE run_id=? AND job_key=? AND status IN ('pending', 'leased')", (run_id, key),
            )
            return cursor.rowcount == 1

    def close(self) -> None:
        self.connection.close()
