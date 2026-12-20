"""Pure population bookkeeping; supplied evidence is not independently verified."""
import json

from selection import Candidate, Objective, select


def _copy(value):
    try:
        return json.loads(json.dumps(value, allow_nan=False))
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("state must be JSON serializable with finite numbers") from exc


def _record(record):
    if not isinstance(record, dict) or set(record) != {
        'identifier', 'measurements', 'correctness', 'quality', 'lineage'
    }:
        raise ValueError('candidate record has invalid fields')
    record = _copy(record)
    if (not isinstance(record['identifier'], str) or not record['identifier'].strip()
            or any(not isinstance(record[k], dict) for k in
                   ('measurements', 'correctness', 'quality'))
            or not isinstance(record['lineage'], list)
            or any(not isinstance(x, str) or not x.strip() for x in record['lineage'])
            or len(set(record['lineage'])) != len(record['lineage'])):
        raise ValueError('invalid candidate record')
    return record


def _candidate(record):
    return Candidate(record['identifier'], record['measurements'],
                     record['correctness'], record['quality'])


class Island:
    """An immutable-by-interface snapshot with a reserved baseline slot.

    Records are dictionaries with identifier, measurements, correctness, quality,
    and lineage (a list of opaque parent references). Operations return new states.
    """

    def __init__(self, *, name, capacity, baseline, objectives,
                 correctness_required, quality_required):
        if not isinstance(name, str) or not name.strip():
            raise ValueError('name must be nonempty')
        baseline = _record(baseline)
        # select validates the full configuration, even for an ineligible baseline.
        result = select([_candidate(baseline)], baseline=baseline['identifier'],
                        capacity=capacity, objectives=objectives,
                        correctness_required=correctness_required,
                        quality_required=quality_required)
        del result
        self._state = json.dumps({
            'name': name, 'capacity': capacity, 'baseline': baseline['identifier'],
            'objectives': [{'name': o.name, 'direction': o.direction} for o in objectives],
            'correctness_required': list(correctness_required),
            'quality_required': list(quality_required), 'members': [baseline],
        }, allow_nan=False, sort_keys=True)

    @property
    def snapshot(self):
        """Return a detached JSON-compatible copy of configuration and members."""
        return json.loads(self._state)

    def to_json(self):
        return self._state

    @classmethod
    def from_json(cls, text):
        def unique_object(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError('duplicate JSON key')
                result[key] = value
            return result
        try:
            state = json.loads(text, object_pairs_hook=unique_object,
                               parse_constant=lambda _: (_ for _ in ()).throw(ValueError('nonfinite number')))
            if not isinstance(state, dict) or set(state) != {
                'name', 'capacity', 'baseline', 'objectives', 'correctness_required',
                'quality_required', 'members'
            }:
                raise ValueError('invalid island fields')
            members = state['members']
            if not isinstance(members, list) or not members:
                raise ValueError('members must be nonempty')
            members = [_record(m) for m in members]
            bases = [m for m in members if m['identifier'] == state['baseline']]
            if len(bases) != 1:
                raise ValueError('exactly one baseline is required')
            if not isinstance(state['objectives'], list) or any(
                not isinstance(o, dict) or set(o) != {'name', 'direction'}
                for o in state['objectives']
            ):
                raise ValueError('invalid objectives')
            island = cls(name=state['name'], capacity=state['capacity'], baseline=bases[0],
                         objectives=[Objective(**o) for o in state['objectives']],
                         correctness_required=state['correctness_required'],
                         quality_required=state['quality_required'])
            result = island._select(members)
            if (len(members) > state['capacity'] or
                    set(result.selected) != {m['identifier'] for m in members}):
                raise ValueError('invalid or ineligible retained members')
            normalized = island.snapshot
            normalized['members'] = members
            island._state = json.dumps(normalized, allow_nan=False, sort_keys=True)
            return island
        except (TypeError, KeyError, json.JSONDecodeError) as exc:
            raise ValueError('invalid island JSON') from exc

    def _select(self, members):
        state = self.snapshot
        return select([_candidate(m) for m in members], baseline=state['baseline'],
                      capacity=state['capacity'],
                      objectives=[Objective(**o) for o in state['objectives']],
                      correctness_required=state['correctness_required'],
                      quality_required=state['quality_required'])

    def consider(self, records):
        """Return (new island, selection result) for a batch of new records.

        Duplicate identifiers, including identifiers already retained, are errors.
        Rejected or capacity-truncated records are not retained.
        """
        if not isinstance(records, (list, tuple)):
            raise ValueError('records must be a list or tuple')
        state = self.snapshot
        members = state['members'] + [_record(r) for r in records]
        result = self._select(members)
        by_id = {m['identifier']: m for m in members}
        state['members'] = [by_id[i] for i in result.selected]
        return self.from_json(json.dumps(state, allow_nan=False)), result


def migrate(source, destination, identifier, *, eligible):
    """Offer one retained source member to destination, with explicit attestation.

    Both islands' own gates are applied. Source and destination are never mutated;
    the returned pair is (new destination, destination selection result).
    """
    if not isinstance(source, Island) or not isinstance(destination, Island):
        raise ValueError('source and destination must be islands')
    if eligible is not True:
        raise ValueError('migration requires explicit eligibility attestation')
    state = source.snapshot
    matches = [m for m in state['members'] if m['identifier'] == identifier]
    if len(matches) != 1:
        raise ValueError('candidate is not retained in source')
    if identifier in source._select(state['members']).rejected:
        raise ValueError('candidate fails source eligibility')
    return destination.consider(matches)
