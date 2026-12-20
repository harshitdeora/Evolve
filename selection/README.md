# Eligibility-gated Pareto selection

`select` consumes caller-supplied objective measurements and check statuses; it does not execute code, measure performance, verify evidence, or independently attest correctness or quality. Callers must obtain and authenticate comparable evidence, choose meaningful objectives and thresholds, and provide explicit nonempty lists of mandatory correctness and quality check names. Only the exact status `pass` satisfies a required check; absent, failed, unknown and inconclusive statuses reject a candidate. Each configured measurement must be a finite numeric value (booleans are not numbers here). Extra checks and measurements are ignored; require every relevant check explicitly. A pass is a caller assertion, not a proof. Measurements should already reflect whatever distribution, workload, units and noise criteria the caller requires.

All eligible candidates are nondominated-sorted using the specified `min`/`max` directions, with strict improvement in at least one objective required for dominance. Fronts are reported in rank order, with identifiers sorted within each front. Selection reserves one capacity slot for the original baseline, even if it is dominated or ineligible; an ineligible baseline is reported in `rejected`, excluded from fronts, and flagged by `baseline_eligible=False`. Retention is not approval for deployment. Other slots are filled in front order. If a front must be truncated, normalized NSGA-II-style crowding favors objective extremes and spread; tied extremes receive equal infinite distance, and identifier order breaks ties. The eligible baseline participates in ranking and crowding even though its slot is reserved. Capacity may exceed the population; rejected non-baseline candidates are never selected.

```python
from selection import Candidate, Objective, select

result = select([
    Candidate('base', {'latency': 10, 'memory': 5}, {'tests': 'pass'}, {'gate': 'pass'}),
    Candidate('variant', {'latency': 8, 'memory': 6}, {'tests': 'pass'}, {'gate': 'pass'}),
], baseline='base', capacity=2,
   objectives=[Objective('latency', 'min'), Objective('memory', 'min')],
   correctness_required=['tests'], quality_required=['gate'])
assert result.selected == ('base', 'variant')
```

This standalone component is not yet wired into the experiment pipeline and does not compare distributions, guarantee independent validation, or authorize a merge.
