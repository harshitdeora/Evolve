"""Summarize supplied durations; never run the workload being measured."""

from dataclasses import dataclass
import math
from statistics import median


@dataclass(frozen=True)
class Measurements:
    workload: str
    environment: str
    unit: str
    provenance: str
    warmups: tuple
    samples: tuple


@dataclass(frozen=True)
class Summary:
    count: int
    warmup_count: int
    median: float
    mad: float
    relative_mad: float
    relative_range: float
    minimum: float
    maximum: float


@dataclass(frozen=True)
class Comparison:
    status: str
    baseline: Summary
    candidate: Summary
    median_change_fraction: float


def _measurements(values, name, minimum):
    if not isinstance(values, (list, tuple)) or len(values) < minimum:
        raise ValueError(f"{name} must contain at least {minimum} measurements")
    result = []
    for value in values:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{name} must contain positive finite numbers")
        try:
            number = float(value)
        except OverflowError as exc:
            raise ValueError(f"{name} must contain positive finite numbers") from exc
        if not math.isfinite(number) or number <= 0:
            raise ValueError(f"{name} must contain positive finite numbers")
        result.append(number)
    return tuple(result)


def summarize(record):
    """Summarize externally recorded positive durations, excluding warmups.

    At least five measured observations are required. Warmups may be empty,
    but must be explicitly supplied. Identity and provenance are caller claims.
    """
    if not isinstance(record, Measurements):
        raise ValueError("record must be Measurements")
    for field in ("workload", "environment", "unit", "provenance"):
        value = getattr(record, field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field} must be a nonempty string")
    warmups = _measurements(record.warmups, "warmups", 0)
    samples = _measurements(record.samples, "samples", 5)
    center = median(samples)
    mad = median([abs(value - center) for value in samples])
    # Compute ratios before subtracting to avoid overflowing the duration range.
    relative_range = max(samples) / center - min(samples) / center
    relative_mad = mad / center
    if not all(math.isfinite(v) for v in (center, mad, relative_range, relative_mad)):
        raise ValueError("measurements exceed supported numeric range")
    return Summary(len(samples), len(warmups), center, mad, relative_mad,
                   relative_range, min(samples), max(samples))


def compare(baseline, candidate, *, max_relative_mad=0.05, max_relative_range=0.20):
    """Compare lower-is-better durations with conservative noise rejection.

    A result is decisive only when each distribution passes both variation
    limits and the observed ranges do not overlap. This is not a significance
    test or evidence of correctness.
    """
    for name, value in (("max_relative_mad", max_relative_mad),
                        ("max_relative_range", max_relative_range)):
        try:
            valid = (not isinstance(value, bool) and isinstance(value, (int, float))
                     and math.isfinite(value) and value >= 0)
        except OverflowError:
            valid = False
        if not valid:
            raise ValueError(f"{name} must be a nonnegative finite number")
    left, right = summarize(baseline), summarize(candidate)
    if (baseline.workload, baseline.environment, baseline.unit) != (
            candidate.workload, candidate.environment, candidate.unit):
        raise ValueError("workload, environment and unit must match exactly")
    change = right.median / left.median - 1
    if not math.isfinite(change):
        raise ValueError("median change exceeds supported numeric range")
    if any(s.relative_mad > max_relative_mad or s.relative_range > max_relative_range
           for s in (left, right)):
        status = "noisy"
    elif right.maximum < left.minimum:
        status = "improvement"
    elif right.minimum > left.maximum:
        status = "regression"
    else:
        status = "inconclusive"
    return Comparison(status, left, right, change)
