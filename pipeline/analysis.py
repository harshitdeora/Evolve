"""Parallel objective-specific selection using the same validated measurements."""

import math
from concurrent.futures import ThreadPoolExecutor

from islands.population import Island, migrate
from selection import Objective


def populations(rows):
    def record(i):
        row = rows[i]
        sample = row["samples"][-1]
        return {
            "identifier": row["strategy"],
            "measurements": {"latency": sample["us"], "memory": sample["peak"], "jitter": sample["mad"]},
            "correctness": {"reference": "pass"},
            "quality": {"measurements": "pass"},
            "lineage": row.get("parents", []),
        }

    valid = [i for i, row in enumerate(rows) if i and "failure" not in row]
    axes = ("latency", "memory", "jitter")

    def evolve(axis):
        island = Island(
            name=axis,
            capacity=2,
            baseline=record(0),
            objectives=[Objective(axis, "min")],
            correctness_required=["reference"],
            quality_required=["measurements"],
        )
        # Start each objective with a different mutation, then exchange eligible survivors.
        pool = [record(i) for i in valid if i < 4 and i == axes.index(axis) + 1]
        return island.consider(pool)[0]

    with ThreadPoolExecutor(max_workers=3) as workers:
        initial = dict(zip(axes, workers.map(evolve, axes), strict=True))

    result = []
    for axis, island in initial.items():
        transfers = []
        for origin, source in initial.items():
            members = source.snapshot["members"]
            if axis == origin or len(members) == 1:
                continue
            name = members[-1]["identifier"]
            island, selection = migrate(source, island, name, eligible=True)
            transfers.append(
                {"origin": origin, "strategy": name, "accepted": name in selection.selected}
            )
        retained = island.snapshot["members"][-1]
        island, _ = island.consider([record(i) for i in valid if i >= 4])
        best = min(island.snapshot["members"], key=lambda m: m["measurements"][axis])
        result.append(
            {
                "axis": axis,
                "retained": retained["identifier"],
                "best": best["identifier"],
                "value": best["measurements"][axis],
                "evaluated": len(valid) + 1,
                "transfers": transfers,
            }
        )
    return result


def predict(samples):
    """Fit a power curve on the first two loads and hold out the largest."""
    if len(samples) != 3:
        return None
    a, b, c = samples
    if not 0 < a["size"] < b["size"] < c["size"]:
        return None
    slope = math.log(b["us"] / a["us"]) / math.log(b["size"] / a["size"])
    if not 0 <= slope <= 4:
        return None
    estimate = b["us"] * (c["size"] / b["size"]) ** slope
    error = abs(estimate - c["us"]) / c["us"]
    return {
        "exponent": slope,
        "holdout": estimate,
        "error": error,
        "observed": c["us"],
        "nextSize": 2 * c["size"],
        "projection": c["us"] * 2**slope if error <= 0.25 else None,
    }
