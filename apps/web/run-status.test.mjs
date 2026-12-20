import test from 'node:test';
import assert from 'node:assert/strict';
import { parseRunStatus } from './app/run-status.mjs';

const fixture = () => ({status: 'created', created_at: '2026-12-19T12:30:00.123456+00:00',
  completed_stage_count: 2, event_count: 3});

test('projects known run metadata without arbitrary payloads', () => {
  assert.deepEqual(parseRunStatus({...fixture(), secret: 'private'}), {
    status: 'created', createdAt: fixture().created_at, stages: 2, events: 3,
  });
  assert.deepEqual(parseRunStatus({...fixture(), status: null, created_at: null}), {
    status: null, createdAt: null, stages: 2, events: 3,
  });
});

test('rejects malformed status, timestamp and counts', () => {
  for (const value of [null, [], {}, {...fixture(), status: 'private'},
    {...fixture(), created_at: 'secret'}, {...fixture(), created_at: '2026-15-01T00:00:00+00:00'},
    {...fixture(), created_at: '2026-02-31T00:00:00+00:00'},
    {...fixture(), completed_stage_count: -1}, {...fixture(), event_count: true},
    {...fixture(), event_count: Number.MAX_SAFE_INTEGER + 1}]) {
    assert.equal(parseRunStatus(value), null);
  }
});
