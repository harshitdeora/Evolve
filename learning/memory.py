"""Durable learning records; no candidate execution or evidence verification.

Callers must supply independently verified outcomes and measured costs. Learning
records use insert-once storage to fence competing cooperative writers. The
store's separate upsert API or direct database writes can still overwrite them;
the database and its writers must be trusted.
"""
from __future__ import annotations

import hashlib
import json
import math
from typing import Any

from database.store import Store


def _text(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a nonempty string")
    return value


def _finite_number(value: Any) -> bool:
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _json(value: Any) -> Any:
    """Validate and detach a JSON value without coercing keys or non-finite numbers."""
    def check(item: Any) -> None:
        if item is None or type(item) in (str, bool, int):
            return
        if type(item) is float and math.isfinite(item):
            return
        if type(item) is list:
            for child in item:
                check(child)
            return
        if type(item) is dict and all(type(key) is str for key in item):
            for child in item.values():
                check(child)
            return
        raise ValueError("value must contain only finite JSON data with string keys")
    check(value)
    return json.loads(json.dumps(value, allow_nan=False))


def _fingerprint(kind: str, *parts: str) -> str:
    data = json.dumps([kind, *parts], ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def _scope(repository: str, target: str, baseline: str) -> tuple[str, str, str]:
    return (_text(repository, "repository"), _text(target, "target"),
            _text(baseline, "baseline"))


def _records(store: Store, repository: str, category: str, kind: str,
             target: str, baseline: str) -> list[dict[str, Any]]:
    result = []
    for record in store.recall(repository, category):
        # Other users of the four shared memory categories may have different schemas.
        if not isinstance(record, dict) or record.get("kind") != kind:
            continue
        if type(record.get("version")) is not int or record["version"] != 1:
            raise ValueError(f"unsupported {kind} record version")
        if record.get("target") == target and record.get("baseline") == baseline:
            result.append(record)
    return result


class StrategyLearning:
    """UCB1 over observed strategy outcomes within one repository/target/baseline.

    Cost is a non-negative measured scalar in a caller-selected, consistent unit.
    Reward is 1/(1+cost) for an independently verified improvement, and zero for
    every other completed outcome. Invalid or unverified variants never earn credit.
    Each observation has a durable caller-provided idempotency key.
    """
    def __init__(self, store: Store, repository: str, target: str, baseline: str,
                 *, exploration: float = math.sqrt(2)) -> None:
        self.repository, self.target, self.baseline = _scope(repository, target, baseline)
        if not _finite_number(exploration) or exploration < 0:
            raise ValueError("exploration must be finite and non-negative")
        self.store = store
        self.exploration = exploration

    def _observations(self) -> list[dict[str, Any]]:
        records = _records(self.store, self.repository, "strategy", "strategy_outcome", self.target, self.baseline)
        for r in records:
            self._validate(r)
        return records

    @staticmethod
    def _validate(r: dict[str, Any]) -> None:
        if set(r) != {"kind", "version", "target", "baseline", "event_id", "strategy", "verified", "improved", "cost"}:
            raise ValueError("invalid strategy record schema")
        for key in ("target", "baseline", "event_id", "strategy"):
            _text(r[key], key)
        if type(r["verified"]) is not bool or type(r["improved"]) is not bool:
            raise ValueError("outcomes must be booleans")
        if r["improved"] and not r["verified"]:
            raise ValueError("an unverified outcome cannot be an improvement")
        cost = r["cost"]
        if not _finite_number(cost) or cost < 0:
            raise ValueError("cost must be finite and non-negative")

    def record(self, event_id: str, strategy: str, *, verified: bool,
               improved: bool, cost: float) -> bool:
        record = {"kind": "strategy_outcome", "version": 1, "target": self.target,
                  "baseline": self.baseline, "event_id": event_id, "strategy": strategy,
                  "verified": verified, "improved": improved, "cost": cost}
        self._validate(record)
        for existing in self._observations():
            if existing["event_id"] == event_id:
                if existing != record:
                    raise ValueError("event ID already has different evidence")
                return False
        inserted, persisted = self.store.remember_once(
            self.repository, "strategy", _fingerprint("strategy", self.target, self.baseline, event_id), record)
        if persisted != record:
            raise ValueError("event ID already has different evidence")
        return inserted

    def select(self, strategies: list[str]) -> str:
        if not isinstance(strategies, (list, tuple)) or not strategies:
            raise ValueError("strategies must be a nonempty sequence")
        for strategy in strategies:
            _text(strategy, "strategy")
        if len(set(strategies)) != len(strategies):
            raise ValueError("strategies must be unique")
        stats = {strategy: [0, 0.0] for strategy in strategies}
        for record in self._observations():
            if record["strategy"] in stats:
                entry = stats[record["strategy"]]
                entry[0] += 1
                if record["verified"] and record["improved"]:
                    entry[1] += 1 / (1 + record["cost"])
        for strategy in strategies:
            if stats[strategy][0] == 0:
                return strategy
        total = sum(stats[strategy][0] for strategy in strategies)
        return max(strategies, key=lambda strategy: stats[strategy][1] / stats[strategy][0]
                   + self.exploration * math.sqrt(math.log(total) / stats[strategy][0]))


class ImmuneMemory:
    """Store and retrieve counterexamples as inert JSON, never execute them.

    Expected and observed values and the evidence reference come from the caller;
    retrieval is for replay by a separately isolated and trusted validation system.
    """
    def __init__(self, store: Store, repository: str, target: str, baseline: str) -> None:
        self.repository, self.target, self.baseline = _scope(repository, target, baseline)
        self.store = store

    @staticmethod
    def _validate(r: dict[str, Any]) -> None:
        if set(r) != {"kind", "version", "target", "baseline", "case_id", "input", "expected", "observed", "evidence"}:
            raise ValueError("invalid counterexample schema")
        for key in ("target", "baseline", "case_id", "evidence"):
            _text(r[key], key)
        for key in ("input", "expected", "observed"):
            _json(r[key])
        # Compare JSON encodings to preserve distinctions such as true versus 1.
        if json.dumps(r["expected"], sort_keys=True) == json.dumps(r["observed"], sort_keys=True):
            raise ValueError("counterexample must show different outcomes")

    def recall(self) -> list[dict[str, Any]]:
        records = _records(self.store, self.repository, "immune", "counterexample", self.target, self.baseline)
        for record in records:
            self._validate(record)
        return records

    def remember(self, case_id: str, input: Any, expected: Any, observed: Any, *, evidence: str) -> bool:
        record = {"kind": "counterexample", "version": 1, "target": self.target,
                  "baseline": self.baseline, "case_id": case_id, "input": _json(input),
                  "expected": _json(expected), "observed": _json(observed), "evidence": evidence}
        self._validate(record)
        for existing in self.recall():
            if existing["case_id"] == case_id:
                if json.dumps(existing, sort_keys=True) != json.dumps(record, sort_keys=True):
                    raise ValueError("case ID already has different evidence")
                return False
        inserted, persisted = self.store.remember_once(
            self.repository, "immune", _fingerprint("immune", self.target, self.baseline, case_id), record)
        if json.dumps(persisted, sort_keys=True) != json.dumps(record, sort_keys=True):
            raise ValueError("case ID already has different evidence")
        return inserted
