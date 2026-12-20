"""Small deterministic workload with intentionally inefficient implementations."""


def ordered_unique(values):
    """Return first occurrences in input order, including unhashable values."""
    result = []
    for value in values:
        if value not in result:
            result.append(value)
    return result


def matching_ids(records, requested_ids):
    """Return IDs in record order, preserving duplicate matching records."""
    result = []
    for record in records:
        for requested in requested_ids:
            if record['id'] == requested:
                result.append(record['id'])
                break
    return result


def repeated_total(values, repetitions):
    """Repeatedly sum a sequence; nonpositive repetitions return zero."""
    result = 0
    for _ in range(repetitions):
        result += sum(values)
    return result
