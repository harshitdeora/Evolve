"""Lossless artifact optimization. Repository bytes never become executable source."""

import base64
import gzip
import hashlib
import statistics

from sandbox import DockerRunner

# Gzip level and DEFLATE memory level. Last entry recombines the first two mutations.
CONFIGS = [
    ("Baseline", 6, 8),
    ("Fast encoding", 1, 8),
    ("Small buffer", 6, 5),
    ("Dense encoding", 9, 8),
    ("Fast small buffer", 1, 5),
]

PROBE = """
def probe(request):
    import base64, time, tracemalloc, zlib
    data = base64.b64decode(request['data'], validate=True)
    def encode(block):
        compressor = zlib.compressobj(request['level'], zlib.DEFLATED, 31, request['memory'])
        return compressor.compress(block) + compressor.flush()
    results = []
    for size in request['sizes']:
        block = data[:size]
        packed = encode(block)
        timings = []
        for _ in range(request['samples']):
            started = time.perf_counter_ns()
            result = encode(block)
            timings.append((time.perf_counter_ns()-started)/1000)
            if packed != result:
                raise ValueError('non-deterministic encoding')
        tracemalloc.start()
        result = encode(block)
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        results.append([timings, peak, len(packed)])
    return [results, base64.b64encode(packed).decode('ascii')]
"""


def representation(job, index):
    compact = job["kind"] == "compact"
    name, level, memory = CONFIGS[index]
    diff = ""
    if compact:
        updated = job["edits"][index]
        data = updated.encode()
        name, level, memory = job["strategies"][index], 6, 8
        # Single hunk avoids quadratic matching for repetitive generated files.
        if updated != job["source"]:

            def patch_lines(text):
                parts = text.split("\n")
                lines = [part + "\n" for part in parts[:-1]]
                if parts[-1]:
                    lines.append(parts[-1] + "\n\\ No newline at end of file\n")
                return lines

            old, new = patch_lines(job["source"]), patch_lines(updated)
            diff = (
                f"--- a/{job['path']}\n+++ b/{job['path']}\n@@ -1,{len(old)} +1,{len(new)} @@\n"
                + "".join("-" + line for line in old)
                + "".join("+" + line for line in new)
            )
    else:
        data = base64.b64decode(job["source"], validate=True)
    return data, name, level, memory, diff


def measure(job, index, image):
    compact = job["kind"] == "compact"
    data, name, level, memory, diff = representation(job, index)
    sizes = [len(data) // 4, len(data) // 2, len(data)]
    request = {
        "data": base64.b64encode(data).decode(),
        "level": level,
        "memory": memory,
        "sizes": sizes,
        "samples": job["samples"],
    }
    observations, encoded = (
        DockerRunner(image, "probe", 30, cpu=job.get("cpu", 1), ram=job.get("ram", 256))
        .run(PROBE, [request])[0]
        .output
    )
    payload = base64.b64decode(encoded, validate=True)
    if gzip.decompress(payload) != data:
        raise ValueError("Gzip round-trip mismatch")
    samples = []
    for n, (raw, peak, packed) in zip(sizes, observations, strict=True):
        median = statistics.median(raw)
        samples.append(
            {
                "size": n,
                "raw": raw,
                "us": median,
                "peak": peak,
                "packed": packed,
                "mad": statistics.median(abs(t - median) for t in raw),
            }
        )
    return {
        "strategy": name,
        "tests": 2 if compact else 1,
        "samples": samples,
        "sha256": hashlib.sha256(payload).hexdigest(),
        "diff": diff,
        "level": level,
        "buffer": memory,
        "encoded": encoded,
    }


def validate(job):
    expected = CONFIGS[: 5 if job["generations"] == 2 else 4]
    sizes = []
    for i, (row, (name, level, memory)) in enumerate(
        zip(job["rows"], expected, strict=True)
    ):
        data, name, level, memory, diff = representation(job, i)
        if row["diff"] != diff or row["tests"] != (
            2 if job["kind"] == "compact" else 1
        ):
            raise ValueError("Artifact patch or check count mismatch")
        sizes.append([len(data) // 4, len(data) // 2, len(data)])
        packed = base64.b64decode(row["encoded"], validate=True)
        if (
            row["strategy"] != name
            or row["level"] != level
            or row["buffer"] != memory
            or row["sha256"] != hashlib.sha256(packed).hexdigest()
            or row["samples"][-1]["packed"] != len(packed)
            or gzip.decompress(packed) != data
        ):
            raise ValueError("Invalid artifact evidence")
    return sizes
