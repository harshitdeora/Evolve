# Bounded island population snapshots

This module is pure bookkeeping, not an execution environment or an isolated worker. Each `Island` has its own capacity, objectives, mandatory correctness and quality check names, baseline and retained records. `selection.select` reserves a baseline slot even when its evidence is ineligible; retention never means approval. Other members must pass all configured checks exactly as specified by the selection API and have finite objective measurements. Selection is deterministic for a given batch; bounded truncation loses discarded candidates, so sequential and batched offers need not produce identical populations.

A candidate record is a JSON-compatible dictionary with exactly `identifier`, `measurements`, `correctness`, `quality`, and `lineage`. Lineage is a list of distinct nonempty opaque reference strings; the component preserves references but does not validate ancestry or retain ancestor records. Identifiers must be unique within a population and its incoming batch. A duplicate is an error, not an update. `consider` returns a new snapshot and the selection result, including rejections. Input and returned snapshot dictionaries are detached. The baseline is never replaced by an offer.

```python
from islands import Island, migrate
from selection import Objective

base = dict(identifier='base', measurements={'latency': 10},
            correctness={'tests': 'pass'}, quality={'gate': 'pass'}, lineage=[])
variant = dict(identifier='v1', measurements={'latency': 5},
               correctness={'tests': 'pass'}, quality={'gate': 'pass'}, lineage=['base'])
a = Island(name='a', capacity=2, baseline=base, objectives=[Objective('latency', 'min')],
           correctness_required=['tests'], quality_required=['gate'])
a, result = a.consider([variant])
saved = a.to_json()
restored = Island.from_json(saved)
```

`migrate(source, destination, identifier, eligible=True)` requires the caller's explicit boolean attestation and checks source eligibility again, including for the retained baseline. The destination applies its own gates and Pareto selection, so migration can be rejected or truncated; inspect the returned result. Source is unchanged. A pre-existing destination identifier is an error. No attestation, check status, measurement, or lineage reference is authenticated here; callers must obtain independent evidence and ensure it is applicable to both islands. No candidate code is run, no Docker isolation or security guarantee is provided, and no deployment or merge is authorized.

Serialization is a JSON string with detached snapshots and validation on restore. It is not durable storage, a checkpoint protocol, a concurrency mechanism, an authenticated record, or a migration history. The caller must persist it atomically and coordinate concurrent writers; a restored snapshot does not prove the supplied evidence was genuine. This component is not wired to the evolution pipeline or real island workers.
