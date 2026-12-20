"""Aggregate persisted evidence without exposing untrusted store contents."""
from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from typing import Any

from database.store import Store


def _utc(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("report boundaries must be timezone-aware datetimes")
    return value.astimezone(timezone.utc)


# Limits bound rows examined and payload bytes decoded, independently of store size.
MAX_SCAN_ROWS = 10000
MAX_PAYLOAD_BYTES = 1_048_576
_SAMPLE_STATUSES = ("sampled_match", "baseline_mismatch", "candidate_mismatch")
_VERIFICATION_STATUSES = ("equivalent", "counterexample", "unsupported", "timeout", "unknown", "unavailable")


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def _flags(record, sampled=False):
    return (type(record) is dict and record.get("verified") is False
            and record.get("eligible") is False and (not sampled or
            (record.get("sampled") is True and record.get("trusted") is False)))


def _sample(record, key):
    if not _flags(record, True) or record.get("status") not in _SAMPLE_STATUSES:
        return False
    candidate = record.get("candidate_id")
    if type(candidate) is not str or not candidate or key != "pipeline.sample." + candidate + ".complete":
        return False
    summaries = []
    totals = []
    for name in ("baseline", "candidate"):
        part = record.get(name)
        if type(part) is not dict:
            return False
        total, matched, mismatches = part.get("total"), part.get("matched"), part.get("mismatched_ids")
        if (type(total) is not int or not 1 <= total <= 10000 or type(matched) is not int
                or not 0 <= matched <= total or type(mismatches) is not list
                or len(mismatches) != total - matched
                or any(type(item) is not str for item in mismatches)
                or len(set(mismatches)) != len(mismatches)):
            return False
        summaries.append(len(mismatches))
        totals.append(total)
    if totals[0] != totals[1]:
        return False
    expected = "baseline_mismatch" if summaries[0] else ("candidate_mismatch" if summaries[1] else "sampled_match")
    return record["status"] == expected and type(record.get("counterexamples")) is list


def _verification(record):
    if not _flags(record) or record.get("status") not in _VERIFICATION_STATUSES:
        return False
    assumptions = record.get("assumptions")
    return (type(assumptions) is dict and assumptions.get("version") == 1
            and assumptions.get("semantics") == "bounded mathematical integer expressions"
            and type(record.get("reason")) is str and "counterexample" in record
            and (type(record["counterexample"]) is dict if record["status"] == "counterexample"
                 else record["counterexample"] is None))


def _benchmark(record, key):
    if not _flags(record, True):
        return None
    candidate, config, measurement = record.get("candidate_id"), record.get("config"), record.get("measurement")
    if type(candidate) is not str or not candidate or type(config) is not dict or type(measurement) is not dict:
        return None
    prefix = "pipeline.benchmark." + candidate
    if key != prefix + ".complete" and not (key.startswith(prefix + ".scenario.") and key.endswith(".complete")):
        return None
    count, warmups = config.get("samples"), config.get("warmups")
    if type(count) is not int or not 5 <= count <= 100 or type(warmups) is not int or not 0 <= warmups <= 20:
        return None
    parts = []
    for name in ("baseline", "candidate"):
        part = measurement.get(name)
        if (type(part) is not dict or part.get("unit") != "seconds"
                or part.get("provenance") != "parent monotonic clock; complete DockerRunner.run"
                or type(part.get("workload")) is not str or not part["workload"]
                or type(part.get("environment")) is not str or not part["environment"]):
            return None
        for field, size in (("samples", count), ("warmups", warmups)):
            values = part.get(field)
            if type(values) is not list or len(values) != size:
                return None
            for value in values:
                try:
                    if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
                        return None
                except OverflowError:
                    return None
        parts.append(part)
    if any(parts[0][field] != parts[1][field] for field in ("workload", "environment")):
        return None
    return count


def _evidence(connection, start, end, *, run_id=None):
    result = {"sample_status_counts": dict.fromkeys(_SAMPLE_STATUSES, 0),
              "verification_status_counts": dict.fromkeys(_VERIFICATION_STATUSES, 0),
              "benchmark_records": 0, "benchmark_baseline_container_calls": 0,
              "benchmark_candidate_container_calls": 0, "malformed_records": 0,
              "scanned_records": 0, "scan_truncated": False,
              "interpretation": "Untrusted and unauthenticated stored claims; not verified improvements. Container-call counts exclude warmups."}
    query = ("SELECT stage_key, completed_at, CASE WHEN length(CAST(result_json AS BLOB)) <= ? "
             "THEN result_json ELSE NULL END FROM stages")
    params = [MAX_PAYLOAD_BYTES]
    if run_id is not None:
        query += " WHERE run_id = ?"
        params.append(run_id)
    query += " ORDER BY rowid LIMIT ?"
    params.append(MAX_SCAN_ROWS + 1)
    for index, (key, timestamp, raw) in enumerate(connection.execute(query, params)):
        if index == MAX_SCAN_ROWS:
            result["scan_truncated"] = True
            break
        result["scanned_records"] += 1
        if type(key) is not str or not key.endswith(".complete"):
            continue
        kind = next((name for name in ("sample", "benchmark", "verification")
                     if key.startswith("pipeline." + name + ".")), None)
        if kind is None:
            continue
        try:
            instant = _utc(datetime.fromisoformat(timestamp))
            if not start <= instant < end:
                continue
            if type(raw) is not str:
                raise ValueError("oversized payload")
            record = json.loads(raw, object_pairs_hook=_object,
                                parse_constant=lambda _: (_ for _ in ()).throw(ValueError("invalid number")))
            if kind == "sample" and _sample(record, key):
                result["sample_status_counts"][record["status"]] += 1
            elif kind == "verification" and _verification(record):
                result["verification_status_counts"][record["status"]] += 1
            elif kind == "benchmark" and (count := _benchmark(record, key)) is not None:
                result["benchmark_records"] += 1
                result["benchmark_baseline_container_calls"] += count
                result["benchmark_candidate_container_calls"] += count
            else:
                result["malformed_records"] += 1
        except (TypeError, ValueError, OverflowError, RecursionError):
            result["malformed_records"] += 1
    return result


def generate_report(store: Store, start: datetime, end: datetime) -> dict[str, Any]:
    """Return aggregate evidence for the half-open interval [start, end), in UTC.

    The caller owns the Store and its connection. A savepoint gives all queries
    one SQLite snapshot and works inside an existing caller transaction.
    """
    start, end = _utc(start), _utc(end)
    if start >= end:
        raise ValueError("start must be before end")
    start_text, end_text = start.isoformat(), end.isoformat()
    connection = store.connection
    connection.execute("SAVEPOINT morning_report")
    try:
        # Table and column names are static, never supplied by database contents.
        counts = {}
        invalid = {}
        for label, table, timestamp in (
            ("runs_created", "runs", "created_at"),
            ("stages_completed", "stages", "completed_at"),
            ("events_recorded", "events", "occurred_at"),
        ):
            counts[label] = invalid[label] = 0
            for (raw,) in connection.execute(f"SELECT {timestamp} FROM {table}"):
                try:
                    instant = _utc(datetime.fromisoformat(raw))
                except (TypeError, ValueError, OverflowError):
                    invalid[label] += 1
                    continue
                if start <= instant < end:
                    counts[label] += 1
        jobs = connection.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        memories = connection.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
        evidence = _evidence(connection, start, end)
    finally:
        connection.execute("RELEASE SAVEPOINT morning_report")
    return {
        "period_utc": {"start_inclusive": start_text, "end_exclusive": end_text},
        "period_counts": counts,
        "invalid_timestamps_excluded_all_time": invalid,
        "current_snapshot_counts": {"jobs": jobs, "memories": memories},
        "evidence": evidence,
        "unavailable": {
            "benchmark_results": "No validated benchmark evidence schema in the store.",
            "correctness_and_proofs": "No validated verification evidence schema in the store.",
            "lineage_and_improvements": "No validated lineage or improvement evidence schema in the store.",
            "job_and_memory_period_counts": "Jobs and memories do not both have suitable event timestamps.",
        },
    }


def report_json(store: Store, start: datetime, end: datetime) -> str:
    """Serialize a newly generated report; no store payloads are serialized."""
    return json.dumps(generate_report(store, start, end), indent=2, sort_keys=True, allow_nan=False) + "\n"


def report_markdown(store: Store, start: datetime, end: datetime) -> str:
    """Render only controlled labels, normalized boundaries, and integer counts."""
    report = generate_report(store, start, end)
    period = report["period_utc"]
    lines = [
        "# Morning report", "",
        f"UTC period: {period['start_inclusive']} (inclusive) to {period['end_exclusive']} (exclusive).",
        "", "## Persisted activity in period", "",
    ]
    for key, count in report["period_counts"].items():
        lines.append(f"- {key.replace('_', ' ').capitalize()}: {count}")
    lines.extend(["", "## Current snapshot (not period counts)", ""])
    for key, count in report["current_snapshot_counts"].items():
        lines.append(f"- {key.capitalize()}: {count}")
    lines.extend(["", "## Invalid timestamps excluded (all time)", ""])
    for key, count in report["invalid_timestamps_excluded_all_time"].items():
        lines.append(f"- {key.replace('_', ' ').capitalize()}: {count}")
    evidence = report["evidence"]
    lines.extend(["", "## Stored evidence (untrusted and unauthenticated)", "", evidence["interpretation"], ""])
    for label in ("sample_status_counts", "verification_status_counts"):
        lines.append(f"- {label.replace('_', ' ').capitalize()}:")
        for status, count in evidence[label].items():
            lines.append(f"  - {status.replace('_', ' ').capitalize()}: {count}")
    for label in ("benchmark_records", "benchmark_baseline_container_calls", "benchmark_candidate_container_calls",
                  "malformed_records", "scanned_records", "scan_truncated"):
        lines.append(f"- {label.replace('_', ' ').capitalize()}: {evidence[label]}")
    lines.extend(["", "## Unavailable", ""])
    for key, reason in report["unavailable"].items():
        lines.append(f"- {key.replace('_', ' ').capitalize()}: {reason}")
    return "\n".join(lines) + "\n"
