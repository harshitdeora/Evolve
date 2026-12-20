"""Nondominated selection; all evidence is supplied by the caller."""
from dataclasses import dataclass
import math
from collections.abc import Mapping, Sequence


@dataclass(frozen=True)
class Objective:
    name: str
    direction: str  # "min" or "max"


@dataclass(frozen=True)
class Candidate:
    identifier: str
    measurements: Mapping[str, float]
    correctness: Mapping[str, str]
    quality: Mapping[str, str]


@dataclass(frozen=True)
class SelectionResult:
    selected: tuple[str, ...]
    fronts: tuple[tuple[str, ...], ...]
    rejected: dict[str, tuple[str, ...]]
    baseline_eligible: bool


def _names(values, label):
    if (not isinstance(values, (list, tuple)) or not values
            or any(not isinstance(x, str) or not x.strip() for x in values)
            or len(set(values)) != len(values)):
        raise ValueError(f"{label} must be nonempty, unique names")
    return tuple(values)


def _number(value):
    if type(value) not in (int, float):
        return None
    try:
        result = float(value)
    except OverflowError:
        return None
    return result if math.isfinite(result) else None


def _dominates(a, b):
    return all(x <= y for x, y in zip(a, b)) and any(x < y for x, y in zip(a, b))


def _fronts(ids, points):
    remaining = list(ids)
    fronts = []
    while remaining:
        front = [i for i in remaining if not any(
            _dominates(points[j], points[i]) for j in remaining if j != i)]
        fronts.append(front)
        members = set(front)
        remaining = [i for i in remaining if i not in members]
    return fronts


def _crowding(front, points):
    """NSGA-II style normalized crowding, with tied extremes treated equally."""
    distances = {i: 0.0 for i in front}
    for axis in range(len(points[front[0]])):
        ordered = sorted(front, key=lambda i: (points[i][axis], i))
        lo, hi = points[ordered[0]][axis], points[ordered[-1]][axis]
        if lo == hi:
            continue
        # Scaling first avoids overflow for finite values near opposite float limits.
        scale = max(abs(lo), abs(hi))
        span = hi / scale - lo / scale
        for pos, item in enumerate(ordered):
            value = points[item][axis]
            if value == lo or value == hi:
                distances[item] = math.inf
            elif not math.isinf(distances[item]):
                distances[item] += (points[ordered[pos + 1]][axis] / scale
                                    - points[ordered[pos - 1]][axis] / scale) / span
    return distances


def select(candidates: Sequence[Candidate], *, baseline: str, capacity: int,
           objectives: Sequence[Objective], correctness_required: Sequence[str],
           quality_required: Sequence[str]) -> SelectionResult:
    """Select eligible candidates while always reserving a slot for the baseline.

    Only exact 'pass' statuses satisfy required checks. Measurements are finite
    numbers, and each objective is minimized or maximized as configured. The
    baseline remains selected even when its evidence fails; it is then excluded
    from the Pareto fronts, and must not be interpreted as eligible.
    """
    correctness_required = _names(correctness_required, "correctness_required")
    quality_required = _names(quality_required, "quality_required")
    if (not isinstance(objectives, (list, tuple)) or not objectives
            or any(not isinstance(o, Objective) or not isinstance(o.name, str)
                   or not o.name.strip() or o.direction not in ("min", "max")
                   for o in objectives)):
        raise ValueError("objectives must have names and min/max directions")
    _names([o.name for o in objectives], "objective names")
    if type(capacity) is not int or capacity < 1:
        raise ValueError("capacity must be a positive integer")
    if not isinstance(candidates, (list, tuple)) or any(
            not isinstance(c, Candidate) or not isinstance(c.identifier, str)
            or not c.identifier.strip() for c in candidates):
        raise ValueError("candidates must have nonempty identifiers")
    ids = [c.identifier for c in candidates]
    if len(ids) != len(set(ids)) or baseline not in ids:
        raise ValueError("candidate identifiers must be unique and include baseline")

    points = {}
    rejected = {}
    for candidate in candidates:
        reasons = []
        for label, required in (("correctness", correctness_required),
                                ("quality", quality_required)):
            evidence = getattr(candidate, label)
            for name in required:
                if not isinstance(evidence, Mapping) or evidence.get(name) != "pass":
                    reasons.append(f"{label}:{name}")
        values = []
        for objective in objectives:
            value = (_number(candidate.measurements.get(objective.name))
                     if isinstance(candidate.measurements, Mapping) else None)
            if value is None:
                reasons.append(f"measurement:{objective.name}")
            else:
                values.append(value if objective.direction == "min" else -value)
        if reasons:
            rejected[candidate.identifier] = tuple(reasons)
        else:
            points[candidate.identifier] = tuple(values)

    fronts = _fronts(sorted(points), points)
    chosen = [baseline]
    for front in fronts:
        available = [i for i in front if i != baseline]
        room = capacity - len(chosen)
        if room <= 0:
            break
        if len(available) > room:
            distance = _crowding(front, points)
            available.sort(key=lambda i: (-distance[i], i))
        chosen.extend(available[:room])
    return SelectionResult(tuple(chosen), tuple(tuple(f) for f in fronts),
                           rejected, baseline in points)
