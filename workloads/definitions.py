"""Versioned integer-array workloads; no code supplied by a workload is executed."""

from dataclasses import dataclass
import hashlib
import json

VERSION = "evolve-integers-v1"
DISTRIBUTIONS = ("uniform", "few_unique", "skewed", "sorted", "reverse")
SIZES = {"small": 32, "medium": 512, "large": 4096}
MAX_SIZE = 10_000
MAX_SEED = (1 << 64) - 1


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


@dataclass(frozen=True)
class Workload:
    """Generated definition and values. Fingerprint covers every payload field."""

    seed: int
    distribution: str
    values: tuple

    def __post_init__(self):
        if type(self.seed) is not int or not 0 <= self.seed <= MAX_SEED:
            raise ValueError("seed must be an unsigned 64-bit integer")
        if self.distribution not in DISTRIBUTIONS:
            raise ValueError("unknown distribution")
        if not isinstance(self.values, tuple) or not 1 <= len(self.values) <= MAX_SIZE:
            raise ValueError("values must be a nonempty bounded tuple")
        if any(type(v) is not int or not 0 <= v <= 999 for v in self.values):
            raise ValueError("values must be integers in [0, 999]")

    def payload(self):
        return {"version": VERSION, "seed": self.seed, "distribution": self.distribution,
                "size": len(self.values), "values": list(self.values)}

    @property
    def fingerprint(self):
        digest = hashlib.sha256(_canonical(self.payload()).encode("ascii")).hexdigest()
        return "sha256:" + digest

    def to_json(self):
        """Return canonical JSON with a fingerprint of the payload (not itself)."""
        return _canonical({**self.payload(), "fingerprint": self.fingerprint})


def generate(size, distribution, seed):
    """Generate a bounded integer workload with a versioned SHA-256 stream.

    Size is an integer, or one of the names in SIZES. Seed and counter are
    encoded as unsigned big-endian 64-bit integers. Modulo mapping is intentional.
    """
    if isinstance(size, str):
        if size not in SIZES:
            raise ValueError("unknown size")
        size = SIZES[size]
    if type(size) is not int or not 1 <= size <= MAX_SIZE:
        raise ValueError("size must be an integer in [1, 10000]")
    if not isinstance(distribution, str) or distribution not in DISTRIBUTIONS:
        raise ValueError("unknown distribution")
    if type(seed) is not int or not 0 <= seed <= MAX_SEED:
        raise ValueError("seed must be an unsigned 64-bit integer")
    prefix = b"evolve-integers-v1\0" + seed.to_bytes(8, "big")
    values = []
    for counter in range(size):
        digest = hashlib.sha256(prefix + counter.to_bytes(8, "big")).digest()
        number = int.from_bytes(digest[:8], "big")
        if distribution == "few_unique":
            value = number % 4
        elif distribution == "skewed":
            value = 0 if number % 10 < 9 else (number // 10) % 1000
        else:
            value = number % 1000
        values.append(value)
    if distribution in ("sorted", "reverse"):
        values.sort(reverse=distribution == "reverse")
    return Workload(seed, distribution, tuple(values))
