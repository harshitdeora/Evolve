import test from 'node:test';
import assert from 'node:assert/strict';
import { parseVerificationSummary } from './app/verification-summary.mjs';

const sample = () => ({ recorded: 6, outcomes: { equivalent: 1, counterexample: 1, unsupported: 1, timeout: 1, unknown: 1, unavailable: 0 }, unrecognized: 1, truncated: true });

test('projects only the fixed summary fields, never arbitrary response text', () => {
  const data = sample();
  data.source = '/private/source';
  data.outcomes.reason = 'private reason';
  data.identifier = 'private identifier';
  assert.deepEqual(parseVerificationSummary(data), sample());
});

test('accepts empty and bounded summaries', () => {
  const empty = { recorded: 0, outcomes: { equivalent: 0, counterexample: 0, unsupported: 0, timeout: 0, unknown: 0, unavailable: 0 }, unrecognized: 0, truncated: false };
  assert.deepEqual(parseVerificationSummary(empty), empty);
  const full = { ...empty, recorded: 100, unrecognized: 100, truncated: true };
  assert.deepEqual(parseVerificationSummary(full), full);
});

test('rejects missing, malformed, inconsistent and unbounded fields', () => {
  for (const value of [null, [], {}, { ...sample(), outcomes: [] }, { ...sample(), recorded: '6' }, { ...sample(), unrecognized: -1 }, { ...sample(), recorded: 101 }, { ...sample(), recorded: 1.5 }, { ...sample(), truncated: 'false' }, { ...sample(), recorded: 5 }, { ...sample(), outcomes: { ...sample().outcomes, equivalent: 101 } }, { ...sample(), outcomes: { ...sample().outcomes, unknown: undefined } }]) {
    assert.equal(parseVerificationSummary(value), null);
  }
});
