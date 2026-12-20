"""Bounded comparison of supplied JSON observations, without executing candidates."""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import Any

from learning import ImmuneMemory

# Fixed limits bound the utility's traversal and serialized data, not the process
# that produced the observations or the size of already allocated caller objects.
MAX_CASES = 100
MAX_DEPTH = 32
MAX_NODES = 10000
MAX_TEXT = 100000
MAX_INTEGER_BITS = 4096


def _snapshot(value: Any) -> Any:
    """Validate bounded JSON data and detach it from caller-owned containers."""
    pending = [(value, 0)]
    nodes = text = 0
    while pending:
        item, depth = pending.pop()
        nodes += 1
        if nodes > MAX_NODES or depth > MAX_DEPTH:
            raise ValueError("JSON data exceeds node or depth limit")
        if item is None or type(item) is bool:
            continue
        if type(item) is int:
            if item.bit_length() > MAX_INTEGER_BITS:
                raise ValueError("JSON integer exceeds bit limit")
        elif type(item) is float:
            if not math.isfinite(item):
                raise ValueError("JSON numbers must be finite")
        elif type(item) is str:
            text += len(item)
        elif type(item) is list:
            if len(item) > MAX_NODES - nodes - len(pending):
                raise ValueError("JSON data exceeds node limit")
            pending.extend((child, depth + 1) for child in item)
        elif type(item) is dict:
            if len(item) > MAX_NODES - nodes - len(pending):
                raise ValueError("JSON data exceeds node limit")
            for key, child in item.items():
                if type(key) is not str:
                    raise ValueError("JSON object keys must be strings")
                text += len(key)
                pending.append((child, depth + 1))
        else:
            raise ValueError("value must contain only JSON data")
        if text > MAX_TEXT:
            raise ValueError("JSON data exceeds text limit")
    return json.loads(json.dumps(value, ensure_ascii=True, allow_nan=False))


def _encoding(value: Any) -> str:
    # Match ImmuneMemory's equality semantics; object key order is irrelevant,
    # while booleans, integers, floats and their JSON encodings remain distinct.
    return json.dumps(value, sort_keys=True, allow_nan=False)


@dataclass(frozen=True)
class Case:
    case_id: str
    input: Any
    expected: Any
    observed: Any
    evidence: str


@dataclass(frozen=True)
class Comparison:
    total: int
    matched: int
    mismatched_ids: tuple[str, ...]
    newly_recorded: int


def compare(cases: list[Case], memory: ImmuneMemory) -> Comparison:
    """Compare at most MAX_CASES observations and persist each mismatch.

    Values (including error envelopes) and evidence are supplied by the caller.
    A matching batch is not evidence of general equivalence or safe execution.
    Invalid input is rejected before writes; storage failures can leave a partial
    batch, so retry with the same case IDs and evidence after reconciliation.
    """
    if type(cases) is not list or len(cases) > MAX_CASES:
        raise ValueError("cases must be a list within the case limit")
    if not isinstance(memory, ImmuneMemory):
        raise ValueError("memory must be an ImmuneMemory")
    checked = []
    ids = set()
    for case in cases:
        if type(case) is not Case:
            raise ValueError("each case must be a Case")
        for value in (case.case_id, case.evidence):
            if type(value) is not str or not value.strip() or len(value) > MAX_TEXT:
                raise ValueError("case ID and evidence must be bounded nonempty strings")
        if case.case_id in ids:
            raise ValueError("case IDs must be unique within a batch")
        ids.add(case.case_id)
        checked.append((case.case_id, _snapshot(case.input), _snapshot(case.expected),
                        _snapshot(case.observed), case.evidence))
    mismatches = []
    newly_recorded = 0
    for case_id, input_value, expected, observed, evidence in checked:
        if _encoding(expected) != _encoding(observed):
            newly_recorded += memory.remember(case_id, input_value, expected, observed, evidence=evidence)
            mismatches.append(case_id)
    return Comparison(len(checked), len(checked) - len(mismatches), tuple(mismatches), newly_recorded)
