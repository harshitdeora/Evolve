import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, rmSync } from 'node:fs';
import { join } from 'node:path';
import { CheckpointStore } from '../src/checkpoints.js';
import { loadOmega } from '../src/index.js';
import { createInspectOrchestrator, validateEvidence } from '../src/inspect.js';

const input = { evidence: [
  { id: 'one', claim: 'Caller says this was observed', observed: true },
  { id: 'two', claim: 'Caller says this was not observed', observed: false }
] };

test('bounded evidence contract rejects malformed or ambiguous inputs', () => {
  validateEvidence(input);
  for (const value of [null, {}, { evidence: [] }, { ...input, extra: true },
    { evidence: [{ id: 'x', claim: '', observed: true }] },
    { evidence: [{ id: 'x', claim: 'c', observed: 'true' }] },
    { evidence: Array(101).fill({ id: 'x', claim: 'c', observed: true }) },
    { evidence: [{ id: 'x', claim: 'c', observed: true }, { id: 'x', claim: 'd', observed: false }] }]) {
    assert.throws(() => validateEvidence(value));
  }
});

test('real SDK runs scout, judge and reporter and resumes a persisted intermediate checkpoint', async (t) => {
  const omega = await loadOmega();
  const dir = mkdtempSync(join(process.cwd(), '.test-inspect-'));
  t.after(() => rmSync(dir, { recursive: true, force: true, maxRetries: 3, retryDelay: 100 }));
  let store = new CheckpointStore(join(dir, 'first.sqlite'));
  let app = createInspectOrchestrator({ omega, store });
  assert.throws(() => app.start({ evidence: [] }, 'invalid'));
  assert.throws(() => store.input('invalid'), /Unknown run/);
  const { result } = await app.start(input, 'run');
  assert.equal(result.status, 'succeeded', JSON.stringify(result.output));
  assert.deepEqual(result.steps.map((step) => step.nodeId), ['input', 'scout', 'judge', 'reporter', 'final']);
  assert.equal(result.output.content.total, 2);
  assert.equal(result.output.content.observed, 1);
  assert.equal(result.output.content.allObserved, false);
  assert.match(result.output.content.limitation, /not independently verified/);
  assert.equal(store.latest('run').phase, 'finished');
  const intermediate = result.checkpoints.find((checkpoint) => checkpoint.completedNodeIds.includes('scout') && !checkpoint.completedNodeIds.includes('judge'));
  assert.ok(intermediate);
  store.close();

  store = new CheckpointStore(join(dir, 'resume.sqlite'));
  store.create('resume', input);
  await store.put('resume', intermediate);
  store.close();
  store = new CheckpointStore(join(dir, 'resume.sqlite'));
  app = createInspectOrchestrator({ omega, store });
  const resumed = (await app.resume('resume')).result;
  assert.equal(resumed.status, 'succeeded', JSON.stringify(resumed.output));
  assert.deepEqual(resumed.output.content, result.output.content);
  assert.equal(store.latest('resume').phase, 'finished');
  store.close();
});
