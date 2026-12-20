"""Checkpointed orchestration over inert source and caller-supplied observations."""
from __future__ import annotations

import ast
import difflib
import hashlib
import json
import random
import uuid
from dataclasses import asdict
from collections.abc import Mapping

from benchmarks.container_bench import run_comparison
from benchmarks.summary import Measurements, compare as compare_measurements

from database.store import Store
from discovery.ranking import rank_sources
from engine.core import crossover as _crossover
from immune import Case, compare
from immune.differential import MAX_CASES, MAX_TEXT, _snapshot
from learning import ImmuneMemory
from learning.memory import _fingerprint
from mutations.strategies import generate_candidates
from sandbox import DockerRunner
from validation import ReferenceCase, execute
from validation.coordinator import MAX_SOURCE_BYTES
from verification import check_equivalence
from verification.equivalence import EquivalenceResult

MAX_FILES = 5
MAX_CANDIDATES = 20
MAX_PAIRS = 20


class IncompatibleParents(ValueError):
    """A well-formed parent pair cannot produce a crossover proposal."""


def _text(value):
    if type(value) is not str or not value.strip() or len(value) > 1024:
        raise ValueError("expected bounded nonempty text")
    return value


def _hash(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _id(*parts):
    return _hash(json.dumps(parts, ensure_ascii=True, separators=(",", ":")))


def _variant_id(*parts):
    """Deterministic opaque UUID for retry-stable provenance, not a secret."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, _id(*parts)))


def _same(left, right):
    return json.dumps(left, sort_keys=True, ensure_ascii=True) == json.dumps(right, sort_keys=True, ensure_ascii=True)


def _checkpoint(store, run_id, key, value):
    store.complete_stage(run_id, key, value)
    stored = store.stage_result(run_id, key)
    if not _same(stored, value):
        raise ValueError("checkpoint conflicts with existing evidence")
    return stored


def _variant(store, run_id, variant):
    fields = (run_id, variant["generation"], variant["strategy"], variant["source_hash"], variant["patch"])
    row = store.connection.execute(
        "SELECT run_id, generation, strategy, source_hash, patch FROM variants WHERE id=?",
        (variant["id"],)).fetchone()
    if row is None:
        store.record_variant(run_id, variant["id"], variant["generation"], variant["strategy"],
                             variant["source_hash"], variant["patch"], variant["parents"])
    else:
        parents = [r[0] for r in store.connection.execute(
            "SELECT parent_id FROM variant_parents WHERE child_id=? ORDER BY parent_id", (variant["id"],))]
        if row != fields or parents != sorted(variant["parents"]):
            raise ValueError("variant provenance conflicts with existing record")


def prepare(store: Store, run_id: str, repository: str, baseline_commit: str,
            sources: dict[str, str], issues=(), *, max_files: int = MAX_FILES,
            max_candidates: int = MAX_CANDIDATES, input_domain: str | None = None) -> dict:
    """Rank a snapshot and persist baseline and single-site proposals; never execute it.

    Identical retries reconcile partially written provenance; conflicting input fails.
    Callers must serialize writers for each run and preserve the source snapshot.
    """
    if not isinstance(store, Store):
        raise ValueError("store must be a Store")
    for value in (run_id, repository, baseline_commit):
        _text(value)
    if type(max_files) is not int or not 1 <= max_files <= MAX_FILES:
        raise ValueError("invalid file limit")
    if type(max_candidates) is not int or not 1 <= max_candidates <= MAX_CANDIDATES:
        raise ValueError("invalid candidate limit")
    if input_domain is not None and input_domain != 'json':
        raise ValueError("invalid input domain")
    # Rank validates all sources and findings before any persistent writes.
    ranked = rank_sources(sources, issues)
    paths = list(dict.fromkeys(c.path for c in ranked.candidates))[:max_files]
    baselines, candidates = [], []
    for path in paths:
        source = sources[path]
        source_hash = _hash(source)
        baseline_id = _variant_id("baseline", run_id, path, source_hash)
        baselines.append({"id": baseline_id, "path": path, "source_hash": source_hash,
                          "generation": 0, "strategy": "baseline", "patch": "", "parents": []})
        if len(candidates) < max_candidates:
            for proposal in generate_candidates(source, max_candidates=max_candidates - len(candidates),
                                                input_domain=input_domain):
                # Include the patch in the identity: distinct mutation sites may yield identical text.
                variant_id = _variant_id("candidate", run_id, path, proposal.fingerprint, proposal.diff)
                candidates.append({"id": variant_id, "path": path, "source": proposal.source,
                                   "source_hash": proposal.fingerprint, "generation": 1,
                                   "strategy": proposal.strategy, "patch": proposal.diff,
                                   "parents": [baseline_id]})
    result = {"version": 1, "repository": repository, "baseline_commit": baseline_commit,
              "snapshot_hash": _id(sorted(sources.items())),
              "issues_hash": _id(issues), "max_files": max_files, "max_candidates": max_candidates,
              "ranked": [vars(c) for c in ranked.candidates],
              "unmatched_findings": ranked.unmatched_findings,
              "baselines": baselines, "candidates": candidates}
    # Preserve old checkpoint shape for the default while binding explicit domain
    # assumptions to all future retries of that run.
    if input_domain is not None:
        result["input_domain"] = input_domain
    existing = store.connection.execute("SELECT repository, baseline_commit FROM runs WHERE id=?", (run_id,)).fetchone()
    if existing is None:
        store.create_run(run_id, repository, baseline_commit)
    elif existing != (repository, baseline_commit):
        raise ValueError("run conflicts with existing repository or baseline")
    # Pin intended input before individual provenance writes, so interrupted retries
    # cannot silently replace the immutable baseline or change the generated set.
    _checkpoint(store, run_id, "pipeline.prepare.input", result)
    _checkpoint(store, run_id, "pipeline.prepare.baseline_sources",
                {path: sources[path] for path in paths})
    for variant in baselines + candidates:
        _variant(store, run_id, variant)
    return _checkpoint(store, run_id, "pipeline.prepare.complete", result)


def _merge_edits(baseline: str, left: str, right: str) -> str:
    """Conservatively combine character edits against the same exact baseline."""
    def edits(source):
        matcher = difflib.SequenceMatcher(None, baseline, source)
        return [(i, j, source[k:l]) for tag, i, j, k, l in matcher.get_opcodes() if tag != "equal"]

    first, second = edits(left), edits(right)
    if not first or not second:
        raise ValueError("parent must change the baseline")
    for a, b, _ in first:
        for c, d, _ in second:
            # Insertions at either boundary are ambiguous and rejected as conflicts.
            if (a == b and c <= a <= d) or (c == d and a <= c <= b) or (a < d and c < b):
                raise ValueError("overlapping parent edits")
    result = baseline
    for start, end, replacement in sorted(first + second, reverse=True):
        result = result[:start] + replacement + result[end:]
    if result in (baseline, left, right):
        raise ValueError("crossover did not produce a distinct child")
    return result


def crossover(store: Store, run_id: str, recipient_id: str, donor_id: str) -> dict:
    """Prepare an unverified child from two distinct, related prepared proposals.

    This is not validation or breeding eligibility. Callers must serialize writers
    for a run. Recipient and donor order matters, including for the patch and ID.
    """
    if not isinstance(store, Store):
        raise ValueError("store must be a Store")
    for value in (run_id, recipient_id, donor_id):
        _text(value)
    if recipient_id == donor_id:
        raise ValueError("parents must be distinct")
    prepared = store.stage_result(run_id, "pipeline.prepare.complete")
    if prepared is None:
        raise ValueError("run is not prepared")
    candidates = {candidate["id"]: candidate for candidate in prepared["candidates"]}
    if recipient_id not in candidates or donor_id not in candidates:
        raise ValueError("unknown prepared parent")
    recipient, donor = candidates[recipient_id], candidates[donor_id]
    if (recipient["path"] != donor["path"] or len(recipient["parents"]) != 1
            or recipient["parents"] != donor["parents"]):
        raise ValueError("parents must share a baseline and path")
    # Verify the persisted edges rather than silently repairing or inventing parents.
    for parent in (recipient, donor):
        row = store.connection.execute(
            "SELECT run_id, generation, strategy, source_hash, patch FROM variants WHERE id=?",
            (parent["id"],)).fetchone()
        edges = [r[0] for r in store.connection.execute(
            "SELECT parent_id FROM variant_parents WHERE child_id=? ORDER BY parent_id", (parent["id"],))]
        expected = (run_id, parent["generation"], parent["strategy"], parent["source_hash"], parent["patch"])
        if row != expected or edges != sorted(parent["parents"]) or _hash(parent["source"]) != parent["source_hash"]:
            raise ValueError("parent provenance conflicts with prepared evidence")
    baseline_record = next((b for b in prepared["baselines"] if b["id"] == recipient["parents"][0]), None)
    sources = store.stage_result(run_id, "pipeline.prepare.baseline_sources")
    if baseline_record is None or baseline_record["path"] != recipient["path"] or sources is None:
        raise ValueError("baseline source unavailable; repeat prepare with the original snapshot")
    baseline = sources.get(recipient["path"])
    if type(baseline) is not str or _hash(baseline) != baseline_record["source_hash"]:
        raise ValueError("baseline source conflicts with prepared evidence")
    row = store.connection.execute(
        "SELECT run_id, generation, strategy, source_hash, patch FROM variants WHERE id=?",
        (baseline_record["id"],)).fetchone()
    edges = store.connection.execute("SELECT 1 FROM variant_parents WHERE child_id=?", (baseline_record["id"],)).fetchone()
    if row != (run_id, 0, "baseline", baseline_record["source_hash"], "") or edges is not None:
        raise ValueError("baseline provenance conflicts with prepared evidence")
    identity = _id("crossover", run_id, recipient_id, donor_id)
    try:
        source = _merge_edits(baseline, recipient["source"], donor["source"])
    except ValueError as exc:
        raise IncompatibleParents(str(exc)) from exc
    # The engine's whole-function swap cannot compose two edits in one body. Use
    # it as a bounded AST compatibility check on the already composed source;
    # retain the exact merged text, not its formatting-destructive emission.
    try:
        checked = _crossover(source, source, random.Random(identity))
        if checked is None or ast.dump(ast.parse(checked)) != ast.dump(ast.parse(source)):
            raise IncompatibleParents("merged child lacks a compatible top-level function")
        compile(source, "<prepared crossover>", "exec")
    except IncompatibleParents:
        raise
    except (SyntaxError, ValueError, OverflowError, RecursionError) as exc:
        raise IncompatibleParents("merged child is invalid or exceeds compatibility limits") from exc
    patch = "".join(difflib.unified_diff(recipient["source"].splitlines(keepends=True),
                                         source.splitlines(keepends=True),
                                         fromfile="recipient", tofile="child"))
    child = {"id": _variant_id("crossover", run_id, recipient_id, donor_id),
             "path": recipient["path"], "source": source, "source_hash": _hash(source),
             "generation": max(recipient["generation"], donor["generation"]) + 1,
             "strategy": "crossover", "patch": patch, "parents": [recipient_id, donor_id],
             "verified": False, "eligible": False}
    key = "pipeline.crossover." + identity
    _checkpoint(store, run_id, key + ".input", child)
    _variant(store, run_id, child)
    return _checkpoint(store, run_id, key + ".complete", child)


def prepare_evolution(store: Store, run_id: str, repository: str, baseline_commit: str,
                      sources: dict[str, str], issues=(), *, max_files: int = MAX_FILES,
                      max_candidates: int = MAX_CANDIDATES, input_domain: str | None = None,
                      max_pairs: int = MAX_PAIRS) -> dict:
    """Prepare bounded, unverified generations 0–2; serialize writers per run.

    Crossover only accepts original generation-1 proposals, so its children are
    not used as parents. Retries require the same inputs and reconcile each pair.
    This performs no behavioral validation, selection, or candidate execution.
    """
    if type(max_pairs) is not int or not 1 <= max_pairs <= MAX_PAIRS:
        raise ValueError("invalid pair limit")
    prepared = prepare(store, run_id, repository, baseline_commit, sources, issues,
                       max_files=max_files, max_candidates=max_candidates,
                       input_domain=input_domain)
    _checkpoint(store, run_id, "pipeline.evolution.input", {"version": 1, "max_pairs": max_pairs})
    candidates = prepared["candidates"]
    pairs = [(a, b) for index, a in enumerate(candidates) for b in candidates[index + 1:]
             if a["path"] == b["path"] and a["parents"] == b["parents"]]
    attempts = []
    for index, (recipient, donor) in enumerate(pairs[:max_pairs]):
        parents = [recipient["id"], donor["id"]]
        try:
            child = crossover(store, run_id, *parents)
        except IncompatibleParents:
            attempt = {"parents": parents, "status": "incompatible"}
        else:
            attempt = {"parents": parents, "status": "prepared", "child": child}
        attempts.append(_checkpoint(store, run_id, f"pipeline.evolution.pair.{index}", attempt))
    result = {"prepared": prepared, "attempts": attempts,
              "stop_reason": "pair_limit" if len(pairs) > max_pairs else "exhausted"}
    return _checkpoint(store, run_id, "pipeline.evolution.complete", result)


def _return_expression(source: str, function_name: str) -> str | None:
    """Extract one top-level single-return body without importing or executing it."""
    try:
        tree = ast.parse(source)
        functions = [node for node in tree.body
                     if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                     and node.name == function_name]
        if (len(functions) != 1 or not isinstance(functions[0], ast.FunctionDef)
                or len(functions[0].body) != 1
                or not isinstance(functions[0].body[0], ast.Return)
                or functions[0].body[0].value is None):
            return None
        return ast.get_source_segment(source, functions[0].body[0].value)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None


def verify_expression(store: Store, run_id: str, candidate_id: str, function_name: str,
                      bounds: Mapping, *, timeout_ms: int = 1000) -> dict:
    """Compare prepared return expressions under explicit integer bounds; never execute code."""
    if not isinstance(store, Store):
        raise ValueError("store must be a Store")
    for value in (run_id, candidate_id, function_name):
        _text(value)
    if not function_name.isidentifier():
        raise ValueError("function name must be an identifier")
    if type(timeout_ms) is not int or timeout_ms <= 0 or not isinstance(bounds, Mapping):
        raise ValueError("invalid verifier configuration")
    checked_bounds = {}
    for name, interval in bounds.items():
        if (not isinstance(name, str) or not name.isidentifier()
                or not isinstance(interval, (tuple, list)) or len(interval) != 2
                or any(type(value) is not int for value in interval)
                or interval[0] > interval[1]):
            raise ValueError("invalid verifier bounds")
        checked_bounds[name] = [interval[0], interval[1]]

    prepared = store.stage_result(run_id, "pipeline.prepare.complete")
    if prepared is None:
        raise ValueError("run is not prepared")
    candidate = next((c for c in prepared["candidates"] if c["id"] == candidate_id), None)
    if candidate is None or candidate["generation"] != 1 or len(candidate["parents"]) != 1:
        raise ValueError("unknown prepared candidate")
    baseline = next((b for b in prepared["baselines"] if b["id"] == candidate["parents"][0]), None)
    sources = store.stage_result(run_id, "pipeline.prepare.baseline_sources")
    if baseline is None or baseline["path"] != candidate["path"] or not isinstance(sources, dict):
        raise ValueError("baseline source unavailable or conflicts with prepared evidence")
    original, mutated = sources.get(candidate["path"]), candidate["source"]
    if (type(original) is not str or type(mutated) is not str
            or _hash(original) != baseline["source_hash"] or _hash(mutated) != candidate["source_hash"]):
        raise ValueError("source conflicts with prepared evidence")
    for variant in (baseline, candidate):
        row = store.connection.execute(
            "SELECT run_id, generation, strategy, source_hash, patch FROM variants WHERE id=?",
            (variant["id"],)).fetchone()
        edges = [r[0] for r in store.connection.execute(
            "SELECT parent_id FROM variant_parents WHERE child_id=? ORDER BY parent_id", (variant["id"],))]
        if (row != (run_id, variant["generation"], variant["strategy"], variant["source_hash"], variant["patch"])
                or edges != sorted(variant["parents"])):
            raise ValueError("variant provenance conflicts with prepared evidence")

    original_expr = _return_expression(original, function_name)
    candidate_expr = _return_expression(mutated, function_name)
    assumptions = {"version": 1, "candidate_id": candidate_id, "baseline_id": baseline["id"],
                   "path": candidate["path"], "baseline_hash": baseline["source_hash"],
                   "candidate_hash": candidate["source_hash"], "function_name": function_name,
                   "original_expression": original_expr, "candidate_expression": candidate_expr,
                   "bounds": checked_bounds, "timeout_ms": timeout_ms,
                   "semantics": "bounded mathematical integer expressions"}
    key = "pipeline.verification." + _id(candidate_id, function_name)
    _checkpoint(store, run_id, key + ".input", assumptions)
    completed = store.stage_result(run_id, key + ".complete")
    if completed is not None:
        if (not isinstance(completed, dict) or not _same(completed.get("assumptions"), assumptions)
                or completed.get("verified") is not False or completed.get("eligible") is not False
                or completed.get("status") not in {"equivalent", "counterexample", "unsupported", "timeout", "unknown", "unavailable"}
                or type(completed.get("reason")) is not str
                or (completed["status"] == "counterexample" and not isinstance(completed.get("counterexample"), dict))
                or (completed["status"] != "counterexample" and completed.get("counterexample") is not None)):
            raise ValueError("verification checkpoint conflicts with assumptions")
        return completed
    if original_expr is None or candidate_expr is None:
        outcome = EquivalenceResult("unsupported", "unique top-level single-return function required")
    else:
        outcome = check_equivalence(original_expr, candidate_expr, checked_bounds, timeout_ms=timeout_ms)
    result = {"assumptions": assumptions, "status": outcome.status, "reason": outcome.reason,
              "counterexample": outcome.counterexample, "verified": False, "eligible": False}
    return _checkpoint(store, run_id, key + ".complete", result)


def _reference_cases(cases):
    """Validate and detach the entire caller-supplied reference batch."""
    if type(cases) is not list or not 1 <= len(cases) <= MAX_CASES:
        raise ValueError("nonempty bounded reference cases required")
    metadata, ids, size = [], set(), 0
    for case in cases:
        if type(case) is not ReferenceCase:
            raise ValueError("invalid reference case")
        for text in (case.case_id, case.evidence):
            if type(text) is not str or not text.strip() or len(text) > MAX_TEXT:
                raise ValueError("invalid reference metadata")
            try:
                size += len(text.encode("utf-8"))
            except UnicodeError:
                raise ValueError("invalid reference metadata") from None
        if size > MAX_TEXT or case.case_id in ids:
            raise ValueError("invalid reference metadata")
        ids.add(case.case_id)
        metadata.append((case.case_id, case.evidence))
    values = _snapshot([[case.input, case.expected] for case in cases])
    return [ReferenceCase(case_id, value[0], value[1], evidence)
            for (case_id, evidence), value in zip(metadata, values)]


def _runner_config(runner: DockerRunner) -> dict:
    """Keep legacy checkpoint identities when no executable is configured."""
    config = {"image": runner.image, "function": runner.function, "timeout": runner.timeout,
              "docker_host": runner.docker_host}
    executable = getattr(runner, "docker_executable", None)
    if executable is not None:
        config["docker_executable"] = executable
    return config


def sample(store: Store, run_id: str, candidate_id: str, baseline_source: str,
           candidate_source: str, cases: list[ReferenceCase], runner: DockerRunner) -> dict:
    """Run a prepared variant against host-held references; never verify or promote.

    A single writer must serialize retries. A completed checkpoint is returned
    without re-execution. Interrupted executions may run again, and conflicting
    counterexamples fail closed. Never supply secrets in sources or case data.
    """
    if not isinstance(store, Store) or type(runner) is not DockerRunner:
        raise ValueError("Store and DockerRunner required")
    _text(run_id)
    _text(candidate_id)
    prepared = store.stage_result(run_id, "pipeline.prepare.complete")
    if prepared is None:
        raise ValueError("run is not prepared")
    candidate = next((c for c in prepared["candidates"] if c["id"] == candidate_id), None)
    if candidate is None or len(candidate["parents"]) != 1:
        raise ValueError("unknown prepared candidate")
    baseline = next((b for b in prepared["baselines"] if b["id"] == candidate["parents"][0]), None)
    sources = store.stage_result(run_id, "pipeline.prepare.baseline_sources")
    if (baseline is None or baseline["path"] != candidate["path"] or sources is None
            or type(baseline_source) is not str or type(candidate_source) is not str
            or sources.get(candidate["path"]) != baseline_source
            or candidate["source"] != candidate_source
            or _hash(baseline_source) != baseline["source_hash"]
            or _hash(candidate_source) != candidate["source_hash"]):
        raise ValueError("source conflicts with prepared evidence")
    for source in (baseline_source, candidate_source):
        if not source or len(source.encode("utf-8")) > MAX_SOURCE_BYTES:
            raise ValueError("invalid source")
    for variant in (baseline, candidate):
        row = store.connection.execute(
            "SELECT run_id, generation, strategy, source_hash, patch FROM variants WHERE id=?",
            (variant["id"],)).fetchone()
        edges = [r[0] for r in store.connection.execute(
            "SELECT parent_id FROM variant_parents WHERE child_id=? ORDER BY parent_id", (variant["id"],))]
        if row != (run_id, variant["generation"], variant["strategy"], variant["source_hash"], variant["patch"]) or edges != sorted(variant["parents"]):
            raise ValueError("variant provenance conflicts with prepared evidence")
    detached = _reference_cases(cases)
    key = "pipeline.sample." + candidate_id
    _checkpoint(store, run_id, key + ".input", {
        "baseline_hash": baseline["source_hash"], "candidate_hash": candidate["source_hash"],
        "runner": _runner_config(runner),
        "cases": [{"case_id": c.case_id, "input": c.input, "expected": c.expected,
                   "evidence": c.evidence} for c in detached]})
    completed = store.stage_result(run_id, key + ".complete")
    if completed is not None:
        return completed
    memory = ImmuneMemory(store, prepared["repository"], candidate_id, baseline["id"])
    try:
        result = execute(runner, baseline_source, candidate_source, detached, memory)
    except Exception:
        # Do not expose untrusted runner errors, source, or candidate output.
        raise RuntimeError("sample execution failed; reconcile before retry") from None
    def summary(comparison):
        return {"total": comparison.total, "matched": comparison.matched,
                "mismatched_ids": list(comparison.mismatched_ids)}
    counterexamples = memory.recall()
    current_ids = set(result.baseline.mismatched_ids) | set(result.candidate.mismatched_ids)
    if {record["case_id"] for record in counterexamples} != current_ids:
        raise ValueError("counterexample conflicts with previous execution")
    outcome = {"candidate_id": candidate_id,
               "status": "baseline_mismatch" if result.baseline.mismatched_ids else
                         ("candidate_mismatch" if result.candidate.mismatched_ids else "sampled_match"),
               "baseline": summary(result.baseline), "candidate": summary(result.candidate),
               "counterexamples": counterexamples, "sampled": True, "trusted": False,
               "verified": False, "eligible": False}
    return _checkpoint(store, run_id, key + ".complete", outcome)


def run_batch(store: Store, run_id: str, repository: str, baseline_commit: str,
              sources: dict[str, str], cases: list[ReferenceCase], runner: DockerRunner,
              *, max_candidates: int = MAX_CANDIDATES, input_domain: str | None = None) -> dict:
    """Prepare one target and sequentially sample bounded proposals; serialize writers.

    References must be independently established by the caller. Checkpoints may
    contain source, reference data, and observations: never supply secrets. An
    interruption may repeat an unfinished sandbox execution; reconcile it before
    retrying. Neither a sampled match nor completion establishes correctness.
    """
    if not isinstance(store, Store) or type(runner) is not DockerRunner:
        raise ValueError("Store and DockerRunner required")
    if type(sources) is not dict or len(sources) != 1:
        raise ValueError("exactly one target source required")
    detached = _reference_cases(cases)
    runner_config = _runner_config(runner)
    DockerRunner(**runner_config)  # Validate even for an empty candidate set.
    prepared = prepare(store, run_id, repository, baseline_commit, sources,
                       max_files=1, max_candidates=max_candidates, input_domain=input_domain)
    config = {"version": 1, "snapshot_hash": prepared["snapshot_hash"],
              "candidate_ids": [candidate["id"] for candidate in prepared["candidates"]],
              "runner": runner_config,
              "cases": [{"case_id": c.case_id, "input": c.input, "expected": c.expected,
                         "evidence": c.evidence} for c in detached]}
    _checkpoint(store, run_id, "pipeline.batch.input", config)
    results = []
    for candidate in prepared["candidates"]:
        results.append(sample(store, run_id, candidate["id"], sources[candidate["path"]],
                              candidate["source"], detached, runner))
    result = {"prepared": prepared, "results": results, "sampled": bool(results),
              "trusted": False, "verified": False, "eligible": False}
    return _checkpoint(store, run_id, "pipeline.batch.complete", result)


def sample_with_replay(store: Store, run_id: str, candidate_id: str, baseline_source: str,
                       candidate_source: str, cases: list[ReferenceCase], runner: DockerRunner,
                       replay: list[tuple[str, str, ReferenceCase]]) -> dict:
    """Sample caller-referenced inputs selected from earlier immune records.

    Database values are not an oracle: each replay entry must supply an independent
    ReferenceCase, and its input must exactly match the selected stored input. The
    stored expected value, observed value and evidence are never used as references.
    Serialize immune-memory writers for the repository and keep sources, references,
    and stored inputs free of secrets.
    """
    if not isinstance(store, Store):
        raise ValueError("Store required")
    _text(run_id)
    _text(candidate_id)
    if type(cases) is not list or type(replay) is not list or not replay or len(cases) + len(replay) > MAX_CASES:
        raise ValueError("invalid replay batch")
    prepared = store.stage_result(run_id, "pipeline.prepare.complete")
    if prepared is None:
        raise ValueError("run is not prepared")
    candidates = prepared["candidates"]
    target = next((c for c in candidates if c["id"] == candidate_id), None)
    if target is None or len(target["parents"]) != 1:
        raise ValueError("unknown prepared candidate")
    baseline = target["parents"][0]
    repository = prepared["repository"]
    # sample's existing memory API scans the whole repository/category. Bound and
    # validate that scan too, rather than only bounding the selected records.
    # As elsewhere in the pipeline, writers must be serialized during this call.
    sizes = store.connection.execute(
        "SELECT length(CAST(payload_json AS BLOB)) FROM memories "
        "WHERE repository=? AND category='immune' LIMIT 1001", (repository,)).fetchall()
    if (len(sizes) > 1000 or any(type(row[0]) is not int for row in sizes)
            or sum(row[0] for row in sizes) > 2_000_000):
        raise ValueError("immune records exceed replay limits")
    try:
        for (payload,) in store.connection.execute(
                "SELECT payload_json FROM memories WHERE repository=? AND category='immune'",
                (repository,)):
            _snapshot(json.loads(payload))
    except (ValueError, TypeError, RecursionError, UnicodeError):
        raise ValueError("invalid immune records") from None
    selected = set()
    references = []
    total_bytes = 0
    for entry in replay:
        if type(entry) is not tuple or len(entry) != 3:
            raise ValueError("invalid replay entry")
        source_id, case_id, reference = entry
        _text(source_id)
        _text(case_id)
        if type(reference) is not ReferenceCase:
            raise ValueError("invalid replay reference")
        source = next((c for c in candidates if c["id"] == source_id), None)
        if (source is None or source_id == candidate_id or source["parents"] != [baseline]
                or source["path"] != target["path"] or (source_id, case_id) in selected):
            raise ValueError("invalid replay source")
        selected.add((source_id, case_id))
        fingerprint = _fingerprint("immune", source_id, baseline, case_id)
        # Check size in SQLite before transferring arbitrary database content. The
        # aggregate cap covers both oversized rows and many individually valid rows.
        row = store.connection.execute(
            "SELECT length(CAST(payload_json AS BLOB)) FROM memories "
            "WHERE repository=? AND category='immune' AND fingerprint=?",
            (repository, fingerprint)).fetchone()
        if row is None or type(row[0]) is not int or row[0] > 2_000_000:
            raise ValueError("invalid replay record")
        total_bytes += row[0]
        if total_bytes > 2_000_000:
            raise ValueError("replay records exceed limit")
        # Include the length condition in the read in case a writer changes the row.
        row = store.connection.execute(
            "SELECT payload_json FROM memories WHERE repository=? AND category='immune' "
            "AND fingerprint=? AND length(CAST(payload_json AS BLOB))=?",
            (repository, fingerprint, row[0])).fetchone()
        if row is None:
            raise ValueError("invalid replay record")
        try:
            record = _snapshot(json.loads(row[0]))
            if (type(record) is not dict or record.get("kind") != "counterexample"
                    or type(record.get("version")) is not int or record["version"] != 1
                    or record.get("target") != source_id or record.get("baseline") != baseline
                    or record.get("case_id") != case_id):
                raise ValueError
            ImmuneMemory._validate(record)
            if not _same(record["input"], _snapshot(reference.input)):
                raise ValueError
        except (ValueError, TypeError, KeyError, RecursionError, UnicodeError):
            raise ValueError("invalid replay record or reference") from None
        references.append(reference)
    _checkpoint(store, run_id, "pipeline.sample." + candidate_id + ".replay", {
        "version": 1, "records": [{"source_candidate_id": source_id, "case_id": case_id}
                                  for source_id, case_id, _ in replay]})
    return sample(store, run_id, candidate_id, baseline_source, candidate_source,
                  cases + references, runner)


def benchmark(store: Store, run_id: str, candidate_id: str, baseline_source: str,
              candidate_source: str, inputs: list, runner: DockerRunner, *, warmups: int = 1,
              samples: int = 5, max_relative_mad: float = 0.05,
              max_relative_range: float = 0.20, scenario_id: str = "default") -> dict:
    """Measure complete runner calls only after sampled matching; never promote.

    Serialize writers per run. Interrupted work can execute again before the
    complete checkpoint; completed work is replayed, not remeasured.
    """
    if not isinstance(store, Store) or type(runner) is not DockerRunner:
        raise ValueError("Store and DockerRunner required")
    _text(run_id)
    _text(candidate_id)
    _text(scenario_id)
    prepared = store.stage_result(run_id, "pipeline.prepare.complete")
    if prepared is None:
        raise ValueError("run is not prepared")
    candidate = next((c for c in prepared["candidates"] if c["id"] == candidate_id), None)
    if candidate is None or len(candidate["parents"]) != 1:
        raise ValueError("unknown prepared candidate")
    baseline = next((b for b in prepared["baselines"] if b["id"] == candidate["parents"][0]), None)
    sources = store.stage_result(run_id, "pipeline.prepare.baseline_sources")
    if (baseline is None or baseline["path"] != candidate["path"] or sources is None
            or type(baseline_source) is not str or type(candidate_source) is not str
            or sources.get(candidate["path"]) != baseline_source
            or candidate["source"] != candidate_source
            or _hash(baseline_source) != baseline["source_hash"]
            or _hash(candidate_source) != candidate["source_hash"]):
        raise ValueError("source conflicts with prepared evidence")
    for variant in (baseline, candidate):
        row = store.connection.execute(
            "SELECT run_id, generation, strategy, source_hash, patch FROM variants WHERE id=?",
            (variant["id"],)).fetchone()
        edges = [r[0] for r in store.connection.execute(
            "SELECT parent_id FROM variant_parents WHERE child_id=? ORDER BY parent_id", (variant["id"],))]
        if row != (run_id, variant["generation"], variant["strategy"], variant["source_hash"], variant["patch"]) or edges != sorted(variant["parents"]):
            raise ValueError("variant provenance conflicts with prepared evidence")
    sampled = store.stage_result(run_id, "pipeline.sample." + candidate_id + ".complete")
    sampled_input = store.stage_result(run_id, "pipeline.sample." + candidate_id + ".input")
    runner_config = _runner_config(runner)
    if (not isinstance(sampled, dict) or sampled.get("candidate_id") != candidate_id
            or sampled.get("status") != "sampled_match" or sampled.get("sampled") is not True
            or sampled.get("trusted") is not False or sampled.get("verified") is not False
            or sampled.get("eligible") is not False or not isinstance(sampled_input, dict)
            or sampled_input.get("baseline_hash") != baseline["source_hash"]
            or sampled_input.get("candidate_hash") != candidate["source_hash"]
            or not _same(sampled_input.get("runner"), runner_config)):
        raise ValueError("matching sample evidence and runner required")
    if type(inputs) is not list or not inputs:
        raise ValueError("nonempty bounded inputs required")
    detached = _snapshot(inputs)
    for name, value, low, high in (("warmups", warmups, 0, 20), ("samples", samples, 5, 100)):
        if type(value) is not int or not low <= value <= high:
            raise ValueError("invalid benchmark count")
    placeholder = Measurements("validation", "validation", "seconds", "parent clock", (), (1,) * 5)
    compare_measurements(placeholder, placeholder, max_relative_mad=max_relative_mad,
                         max_relative_range=max_relative_range)
    # Validate the same request size and runner configuration before pinning input.
    DockerRunner(**runner_config)
    try:
        for source in (baseline_source, candidate_source):
            request = json.dumps({"source": source, "function": runner.function, "inputs": detached},
                                 allow_nan=False, separators=(',', ':')).encode('utf-8')
            if len(request) > 1024 * 1024:
                raise ValueError("request exceeds limit")
    except (TypeError, ValueError, UnicodeError, OverflowError):
        raise ValueError("invalid benchmark request") from None
    config = {"baseline_hash": baseline["source_hash"], "candidate_hash": candidate["source_hash"],
              "inputs": detached, "runner": runner_config, "warmups": warmups, "samples": samples,
              "max_relative_mad": max_relative_mad, "max_relative_range": max_relative_range}
    key = "pipeline.benchmark." + candidate_id
    if scenario_id != "default":
        key += ".scenario." + _id(scenario_id)
        config["scenario_id"] = scenario_id
    _checkpoint(store, run_id, key + ".input", config)
    completed = store.stage_result(run_id, key + ".complete")
    if completed is not None:
        return completed
    try:
        measurement = run_comparison(baseline_source, candidate_source, detached, **runner_config,
                                     warmups=warmups, samples=samples,
                                     max_relative_mad=max_relative_mad,
                                     max_relative_range=max_relative_range)
        if (measurement.baseline_source_sha256 != baseline["source_hash"]
                or measurement.candidate_source_sha256 != candidate["source_hash"]):
            raise ValueError("benchmark source mismatch")
        evidence = asdict(measurement)
        if evidence.get("docker_executable") is None:
            evidence.pop("docker_executable", None)
    except Exception:
        raise RuntimeError("benchmark execution failed; reconcile before retry") from None
    outcome = {"candidate_id": candidate_id, "measurement": evidence, "config": config,
               "sampled": True, "trusted": False, "verified": False, "eligible": False}
    return _checkpoint(store, run_id, key + ".complete", outcome)


def observe(store: Store, run_id: str, candidate_id: str, cases: list[Case]) -> dict:
    """Persist and compare caller observations for one prepared candidate.

    Cases encode supplied baseline outcomes as ``expected``; neither their origin
    nor isolation is attested here. Empty cases are explicitly inconclusive.
    """
    if not isinstance(store, Store):
        raise ValueError("store must be a Store")
    _text(run_id)
    _text(candidate_id)
    prepared = store.stage_result(run_id, "pipeline.prepare.complete")
    if prepared is None:
        raise ValueError("run is not prepared")
    candidate = next ( (c for c in prepared["candidates"] if c["id"] == candidate_id), None)
    if candidate is None:
        raise ValueError("unknown candidate")
    if type(cases) is not list or len(cases) > MAX_CASES:
        raise ValueError("invalid cases")
    checked, ids = [], set()
    for case in cases:
        if type(case) is not Case:
            raise ValueError("invalid case")
        for value in (case.case_id, case.evidence):
            if type(value) is not str or not value.strip() or len(value) > MAX_TEXT:
                raise ValueError("invalid case ID or evidence")
        if case.case_id in ids:
            raise ValueError("duplicate case ID")
        ids.add(case.case_id)
        checked.append({"case_id": case.case_id, "input": _snapshot(case.input),
                        "expected": _snapshot(case.expected), "observed": _snapshot(case.observed),
                        "evidence": case.evidence})
    key = "pipeline.observation." + candidate_id
    saved = _checkpoint(store, run_id, key + ".input", {"cases": checked})
    detached = [Case(**case) for case in saved["cases"]]
    memory = ImmuneMemory(store, prepared["repository"], candidate_id, candidate["parents"][0])
    comparison = compare(detached, memory)
    status = "inconclusive" if comparison.total == 0 else (
        "mismatch" if comparison.mismatched_ids else "observations_match")
    result = {"candidate_id": candidate_id, "status": status, "total": comparison.total,
              "matched": comparison.matched, "mismatched_ids": list(comparison.mismatched_ids),
              "verified": False, "eligible": False}
    return _checkpoint(store, run_id, key + ".complete", result)
