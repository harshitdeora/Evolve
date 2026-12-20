"""Local-only HTTP access to a deliberately limited projection of Store data."""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import sqlite3
from urllib.parse import unquote, urlsplit

from reporting.morning import _evidence
from integrations.github.public import inspect_repository, RepositoryError


# Store currently only creates runs in this state. Unknown states are not echoed:
# all persisted text, including status and repository, is potentially sensitive.
PUBLIC_STATUSES = frozenset({"created"})


def read_run(database: Path, run_id: str) -> dict | None:
    # mode=ro avoids Store's migrations, WAL configuration and accidental creation.
    uri = database.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=2)) as connection:
        connection.execute("PRAGMA query_only = ON")
        connection.execute("BEGIN")
        row = connection.execute(
            "SELECT status, created_at FROM runs WHERE id = ?", (run_id,)
        ).fetchone()
        if row is None:
            return None
        stages = connection.execute(
            "SELECT count(*) FROM stages WHERE run_id = ?", (run_id,)
        ).fetchone()[0]
        events = connection.execute(
            "SELECT count(*) FROM events WHERE run_id = ?", (run_id,)
        ).fetchone()[0]
    status, created_at = row
    # Only return timestamps in the format produced by Store, never arbitrary text.
    timestamp = None
    if isinstance(created_at, str) and re.fullmatch(
        r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?\+00:00", created_at
    ):
        try:
            datetime.fromisoformat(created_at)
            timestamp = created_at
        except ValueError:
            pass
    return {"status": status if status in PUBLIC_STATUSES else None,
            "created_at": timestamp, "completed_stage_count": stages,
            "event_count": events}


def read_report(database: Path, run_id: str) -> dict | None:
    """Return only schema-backed aggregates from one SQLite snapshot."""
    uri = database.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=2)) as connection:
        connection.execute("PRAGMA query_only = ON")
        connection.execute("BEGIN")
        row = connection.execute("SELECT status FROM runs WHERE id = ?", (run_id,)).fetchone()
        if row is None:
            return None
        counts = {}
        for name, table in (("completed_stages", "stages"), ("events", "events"),
                            ("variants", "variants")):
            counts[name] = connection.execute(
                f"SELECT count(*) FROM {table} WHERE run_id = ?", (run_id,)
            ).fetchone()[0]
        jobs = connection.execute(
            "SELECT count(*), "
            "count(CASE WHEN status = 'pending' THEN 1 END), "
            "count(CASE WHEN status = 'leased' THEN 1 END), "
            "count(CASE WHEN status = 'finished' THEN 1 END), "
            "count(CASE WHEN status = 'failed' THEN 1 END), "
            "count(CASE WHEN status = 'cancelled' THEN 1 END) "
            "FROM jobs WHERE run_id = ?", (run_id,)
        ).fetchone()
        evidence = _evidence(connection, datetime.min.replace(tzinfo=timezone.utc),
                             datetime.max.replace(tzinfo=timezone.utc), run_id=run_id)
    total, pending, leased, finished, failed, cancelled = jobs
    return {
        "status": row[0] if row[0] in PUBLIC_STATUSES else None,
        "counts": counts,
        "jobs": {"total": total, "pending": pending, "leased": leased,
                 "finished": finished, "failed": failed, "cancelled": cancelled,
                 "unknown": total - pending - leased - finished - failed - cancelled},
        "benchmark": None,
        "equivalence": None,
        "recorded_evidence": evidence,
    }


def read_strategy_memory(database: Path, run_id: str) -> dict | None:
    """Count strategy-category rows for the run's repository, not outcomes."""
    uri = database.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=2)) as connection:
        connection.execute("PRAGMA query_only = ON")
        connection.execute("BEGIN")
        row = connection.execute("SELECT repository FROM runs WHERE id = ?", (run_id,)).fetchone()
        if row is None:
            return None
        count = connection.execute(
            "SELECT count(*) FROM memories WHERE repository = ? AND category = 'strategy'",
            (row[0],),
        ).fetchone()[0]
    return {"strategy_memory_records": count}


def read_memory_summary(database: Path, run_id: str) -> dict | None:
    """Count only known memory categories for the run's repository."""
    uri = database.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=2)) as connection:
        connection.execute("PRAGMA query_only = ON")
        connection.execute("BEGIN")
        row = connection.execute("SELECT repository FROM runs WHERE id = ?", (run_id,)).fetchone()
        if row is None:
            return None
        counts = connection.execute(
            "SELECT count(CASE WHEN category = 'evolutionary' THEN 1 END), "
            "count(CASE WHEN category = 'immune' THEN 1 END), "
            "count(CASE WHEN category = 'strategy' THEN 1 END), "
            "count(CASE WHEN category = 'checkpoint' THEN 1 END) "
            "FROM memories WHERE repository = ?", (row[0],)
        ).fetchone()
    return {"categories": dict(zip(("evolutionary", "immune", "strategy", "checkpoint"), counts))}


# Only canonical UUIDv4 or UUIDv5 identifiers are public. Store accepts arbitrary
# text IDs, which may contain repository data or credentials. UUID format alone
# cannot prove an ID is secret-free.
PUBLIC_VARIANT_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[45][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")


def list_runs(database: Path) -> dict:
    """Expose only canonical UUID IDs, scanning at most 1001 recent rows."""
    uri = database.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=2)) as connection:
        connection.execute("PRAGMA query_only = ON")
        rows = connection.execute(
            "SELECT id, status FROM runs ORDER BY rowid DESC LIMIT 1001"
        ).fetchall()
    runs = [{"id": run_id, "status": status if status in PUBLIC_STATUSES else None}
            for run_id, status in rows[:1000]
            if isinstance(run_id, str) and PUBLIC_VARIANT_ID.fullmatch(run_id)]
    return {"runs": runs[:100], "truncated": len(rows) > 1000 or len(runs) > 100}


def read_variants(database: Path, run_id: str) -> dict | None:
    uri = database.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=2)) as connection:
        connection.execute("PRAGMA query_only = ON")
        connection.execute("BEGIN")
        if connection.execute("SELECT 1 FROM runs WHERE id = ?", (run_id,)).fetchone() is None:
            return None
        rows = connection.execute(
            "SELECT id, generation FROM variants WHERE run_id = ?", (run_id,)
        ).fetchall()
        edges = connection.execute(
            "SELECT p.child_id, p.parent_id FROM variant_parents p "
            "JOIN variants v ON v.id = p.child_id WHERE v.run_id = ?", (run_id,)
        ).fetchall()

    parents = {}
    for child, parent in edges:
        parents.setdefault(child, []).append(parent)
    candidates = []
    for variant_id, generation in rows:
        if (isinstance(variant_id, str) and PUBLIC_VARIANT_ID.fullmatch(variant_id)
                and type(generation) is int and 0 <= generation <= 2**53 - 1):
            candidates.append((generation, variant_id))
    # Earlier-generation parents must themselves be publishable. This prevents
    # dangling edges, cross-run references and disclosure through unsafe IDs.
    published = {}
    variants = []
    for generation, variant_id in sorted(candidates):
        parent_ids = parents.get(variant_id, [])
        if (len(parent_ids) > 2 or (generation == 0) != (len(parent_ids) == 0)
                or any(not isinstance(p, str) or p not in published
                       or published[p] >= generation for p in parent_ids)
                or len(set(parent_ids)) != len(parent_ids)):
            continue
        published[variant_id] = generation
        variants.append({"id": variant_id, "generation": generation,
                         "parents": sorted(parent_ids)})
    return {"variants": variants, "omitted": len(rows) - len(variants)}


VERIFICATION_OUTCOMES = ("equivalent", "counterexample", "unsupported", "timeout", "unknown", "unavailable")
VERIFICATION_LIMIT = 100
VERIFICATION_PAYLOAD_LIMIT = 65536


def read_verification_summary(database: Path, run_id: str) -> dict | None:
    """Project bounded, unauthenticated checkpoint statuses, never checkpoint text."""
    uri = database.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=2)) as connection:
        connection.execute("PRAGMA query_only = ON")
        connection.execute("BEGIN")
        if connection.execute("SELECT 1 FROM runs WHERE id = ?", (run_id,)).fetchone() is None:
            return None
        prefix, suffix = "pipeline.verification.", ".complete"
        rows = connection.execute(
            "SELECT CASE WHEN length(CAST(result_json AS BLOB)) <= ? "
            "THEN CAST(result_json AS BLOB) ELSE NULL END FROM stages "
            "WHERE run_id = ? AND length(stage_key) = ? "
            "AND substr(stage_key, 1, ?) = ? AND substr(stage_key, -?) = ? "
            "AND substr(stage_key, ?, 64) NOT GLOB '*[^0-9a-f]*' "
            "ORDER BY stage_key LIMIT ?",
            (VERIFICATION_PAYLOAD_LIMIT, run_id, len(prefix) + 64 + len(suffix),
             len(prefix), prefix, len(suffix), suffix, len(prefix) + 1,
             VERIFICATION_LIMIT + 1),
        ).fetchall()
    counts = {name: 0 for name in VERIFICATION_OUTCOMES}
    unrecognized = 0
    for (raw,) in rows[:VERIFICATION_LIMIT]:
        try:
            value = json.loads(raw) if raw is not None else None
            status = value.get("status") if isinstance(value, dict) else None
            if (not isinstance(status, str) or status not in counts
                    or value.get("verified") is not False or value.get("eligible") is not False
                    or not isinstance(value.get("assumptions"), dict)
                    or not isinstance(value.get("reason"), str)
                    or (status == "counterexample" and not isinstance(value.get("counterexample"), dict))
                    or (status != "counterexample" and value.get("counterexample") is not None)):
                raise ValueError("unrecognized checkpoint")
            counts[status] += 1
        except (ValueError, UnicodeError, RecursionError, TypeError):
            unrecognized += 1
    return {"recorded": min(len(rows), VERIFICATION_LIMIT), "outcomes": counts,
            "unrecognized": unrecognized, "truncated": len(rows) > VERIFICATION_LIMIT}


class LocalServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, database: Path, origin: str | None, port: int):
        self.database = database
        self.origin = origin
        super().__init__(("127.0.0.1", port), Handler)


class Handler(BaseHTTPRequestHandler):
    # URLs may contain sensitive run identifiers, so do not log requests.
    def log_message(self, format, *args):
        pass

    def respond(self, code: int, body: dict, *, allow: str | None = None):
        data = json.dumps(body, allow_nan=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Vary", "Origin")
        origin = self.headers.get("Origin")
        if origin and origin == self.server.origin:
            self.send_header("Access-Control-Allow-Origin", origin)
        if allow:
            self.send_header("Allow", allow)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def do_GET(self):
        # Restrict Host as well as binding to loopback to resist DNS rebinding.
        port = self.server.server_port
        if self.headers.get("Host", "").lower() not in {
            f"127.0.0.1:{port}", f"localhost:{port}"
        }:
            self.respond(400, {"error": "Invalid host"})
            return
        origin = self.headers.get("Origin")
        if origin is not None and origin != self.server.origin:
            self.respond(403, {"error": "Origin not allowed"})
            return
        parts = urlsplit(self.path)
        if parts.path == "/runs" and not parts.query:
            try:
                self.respond(200, list_runs(self.server.database))
            except (sqlite3.Error, OSError):
                self.respond(503, {"error": "Persisted state unavailable"})
            return
        segments = parts.path.split("/")
        if not parts.query and len(segments) == 4 and segments[:2] == ["", "repositories"]:
            try:
                result = inspect_repository(segments[2], segments[3])
            except ValueError:
                self.respond(400, {"error": "Invalid GitHub repository"})
            except RepositoryError:
                self.respond(502, {"error": "Repository unavailable or GitHub access is limited"})
            else:
                self.respond(200, result)
            return
        if (parts.query or len(segments) not in (3, 4) or segments[0:2] != ["", "runs"]
                or not segments[2] or (len(segments) == 4 and segments[3] not in ("variants", "report", "strategy-memory", "memory-summary", "verification-summary"))):
            self.respond(404, {"error": "Not found"})
            return
        try:
            run_id = unquote(segments[2], encoding="utf-8", errors="strict")
            if not run_id or len(run_id) > 1024 or "\x00" in run_id:
                raise ValueError("invalid identifier")
            reader = (read_variants if len(segments) == 4 and segments[3] == "variants"
                      else read_report if len(segments) == 4 and segments[3] == "report"
                      else read_strategy_memory if len(segments) == 4 and segments[3] == "strategy-memory"
                      else read_memory_summary if len(segments) == 4 and segments[3] == "memory-summary"
                      else read_verification_summary if len(segments) == 4 and segments[3] == "verification-summary"
                      else read_run)
            run = reader(self.server.database, run_id)
        except (sqlite3.Error, OSError):
            self.respond(503, {"error": "Persisted state unavailable"})
            return
        except (ValueError, UnicodeError):
            self.respond(400, {"error": "Invalid run identifier"})
            return
        if run is None:
            self.respond(404, {"error": "Run not found"})
        else:
            self.respond(200, run)

    def unsupported(self):
        self.respond(405, {"error": "Method not allowed"}, allow="GET")

    do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = do_HEAD = unsupported


def validate_origin(value: str) -> str:
    parts = urlsplit(value)
    try:
        port = parts.port
    except ValueError as exc:
        raise argparse.ArgumentTypeError("invalid origin port") from exc
    if (parts.scheme not in ("http", "https") or not parts.hostname or parts.username
            or parts.password or parts.path or parts.query or parts.fragment
            or value != f"{parts.scheme}://{parts.netloc}" or port == 0):
        raise argparse.ArgumentTypeError("origin must be an exact http(s) origin without path")
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True, help="Existing Store SQLite database")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--origin", type=validate_origin, help="One exact trusted browser origin")
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("port must be between 0 and 65535")
    server = LocalServer(args.database, args.origin, args.port)
    print(f"Read-only API listening on http://127.0.0.1:{server.server_port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
