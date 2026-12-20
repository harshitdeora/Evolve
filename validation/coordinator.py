"""Bounded sampled execution against host-held reference values.

Docker's in-container harness and returned observations are untrusted. A match is
not proof, approval, or a measurement of performance. The caller must supply
independently established reference values and unique, stable case IDs/evidence.
The coordinator cannot establish their independence or provenance.
"""
from dataclasses import dataclass
import hashlib
from typing import Any

from engine import Observation
from immune import Case, Comparison, compare
from immune.differential import MAX_CASES, MAX_TEXT, _snapshot
from learning import ImmuneMemory
from sandbox import DockerRunner

MAX_SOURCE_BYTES = 100_000


@dataclass(frozen=True)
class ReferenceCase:
    case_id: str
    input: Any
    expected: Any
    evidence: str


@dataclass(frozen=True)
class Result:
    baseline: Comparison
    candidate: Comparison
    # Deliberately no verified, eligible, or fitness fields.
    sampled: bool = True
    trusted: bool = False

    @property
    def matches_reference(self) -> bool:
        return not self.baseline.mismatched_ids and not self.candidate.mismatched_ids


def _observed(runner: DockerRunner, source: str, inputs: list) -> list:
    # Each call to DockerRunner.run starts a fresh restricted container. Clone so
    # even a test double cannot mutate the pristine snapshots used for comparison.
    observations = runner.run(source, _snapshot(inputs))
    if type(observations) is not list or len(observations) != len(inputs):
        raise ValueError("incomplete execution results")
    if any(type(item) is not Observation for item in observations):
        raise ValueError("invalid execution observations")
    # Apply the aggregate bound before any memory write; ignore untrusted timings.
    return _snapshot([item.output for item in observations])


def execute(runner: DockerRunner, baseline_source: str, candidate_source: str,
            cases: list[ReferenceCase], memory: ImmuneMemory) -> Result:
    """Execute both versions separately and compare each with host-only expected data.

    Invalid data, execution errors, and storage errors raise and never produce a
    successful result. Writes may be partial on storage failure: retry with the
    same IDs, evidence and results after reconciliation; concurrent writers must
    be serialized externally. Neither Docker nor this function proves isolation.
    """
    if not isinstance(runner, DockerRunner) or not isinstance(memory, ImmuneMemory):
        raise ValueError("DockerRunner and ImmuneMemory required")
    for source in (baseline_source, candidate_source):
        if type(source) is not str or not source or len(source.encode('utf-8')) > MAX_SOURCE_BYTES:
            raise ValueError("source must be nonempty bounded UTF-8 text")
    if type(cases) is not list or not 1 <= len(cases) <= MAX_CASES:
        raise ValueError("nonempty bounded case list required")
    ids = set()
    metadata_bytes = 0
    for case in cases:
        if type(case) is not ReferenceCase:
            raise ValueError("invalid reference case")
        for text in (case.case_id, case.evidence):
            if type(text) is not str or not text.strip() or len(text) > MAX_TEXT:
                raise ValueError("case ID and evidence must be bounded nonempty strings")
            try:
                metadata_bytes += len(text.encode('utf-8'))
            except UnicodeError as exc:
                raise ValueError("metadata must be UTF-8") from exc
            if metadata_bytes > MAX_TEXT:
                raise ValueError("metadata exceeds aggregate limit")
        if case.case_id in ids:
            raise ValueError("duplicate case ID")
        ids.add(case.case_id)
    # Snapshot the whole batch, bounding total data rather than only each case.
    values = _snapshot([[c.input, c.expected] for c in cases])
    metadata = [(c.case_id, c.evidence) for c in cases]
    inputs = [value[0] for value in values]
    baseline = _observed(runner, baseline_source, inputs)
    candidate = _observed(runner, candidate_source, inputs)

    def comparison(phase: str, outputs: list) -> Comparison:
        entries = []
        for (case_id, evidence), (input_value, expected), output in zip(metadata, values, outputs):
            # Namespaced, bounded IDs avoid collisions between the two comparisons.
            key = hashlib.sha256(case_id.encode('utf-8')).hexdigest()
            entries.append(Case(f'{phase}:{key}', input_value, expected, output, evidence))
        return compare(entries, memory)

    return Result(comparison('baseline', baseline), comparison('candidate', candidate))
