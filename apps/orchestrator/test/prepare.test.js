import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, rmSync } from 'node:fs';
import { join } from 'node:path';
import { execFileSync } from 'node:child_process';
import { DatabaseSync } from 'node:sqlite';
import { CheckpointStore } from '../src/checkpoints.js';
import { loadOmega } from '../src/index.js';
import { createPreparationOrchestrator, validatePreparation } from '../src/prepare.js';

const input = { repository: 'test', baselineCommit: 'abc', sources: { 'a.py': 'raise RuntimeError("source must not execute")\ndef f():\n    return 0 + 4\n' } };

test('preparation input is bounded and paths are inert canonical paths', () => {
  validatePreparation(input);
  for (const sources of [{ '../a.py': '' }, { 'C:/a.py': '' }, { 'a.py': 'x'.repeat(100001) }, {}, { 'a.py': '\ud800' }]) {
    assert.throws(() => validatePreparation({ ...input, sources }));
  }
  assert.throws(() => validatePreparation({ ...input, extra: true }));
});

test('real Omega prepares SQLite records and resumes after preparation without duplication', async t => {
  const omega = await loadOmega();
  const python = execFileSync('python', ['-c', 'import sys; print(sys.executable)'], { encoding: 'utf8' }).trim();
  const dir = mkdtempSync(join(process.cwd(), '.test-prepare-'));
  t.after(() => rmSync(dir, { recursive: true, force: true, maxRetries: 3, retryDelay: 100 }));
  const dbPath = join(dir, 'pipeline.sqlite');
  let store = new CheckpointStore(join(dir, 'checkpoints.sqlite'));
  let app = createPreparationOrchestrator({ omega, store, python, database: dbPath });
  const result = (await app.start(input, 'run')).result;
  assert.equal(result.status, 'succeeded', JSON.stringify(result.output));
  assert.ok(result.output.content.baselines > 0);
  assert.ok(result.output.content.candidates > 0);
  const checkpoint = result.checkpoints.find(c => c.completedNodeIds.includes('validate') && !c.completedNodeIds.includes('prepare'));
  assert.ok(checkpoint);
  const db = new DatabaseSync(dbPath);
  const before = db.prepare('SELECT COUNT(*) AS n FROM variants').get().n;
  assert.ok(before > 0);
  store.close();
  store = new CheckpointStore(join(dir, 'resume.sqlite'));
  store.create('run', { runId: 'run', input });
  await store.put('run', checkpoint);
  store.close();
  store = new CheckpointStore(join(dir, 'resume.sqlite'));
  app = createPreparationOrchestrator({ omega, store, python, database: dbPath });
  const resumed = (await app.resume('run')).result;
  assert.equal(resumed.status, 'succeeded', JSON.stringify(resumed.output));
  assert.deepEqual(resumed.output.content, result.output.content);
  assert.equal(db.prepare('SELECT COUNT(*) AS n FROM variants').get().n, before);
  assert.equal(store.latest('run').phase, 'finished');
  db.close(); store.close();
  // Reusing a pipeline run with different source must fail closed, without
  // leaking Python errors or source text through Omega's result.
  store = new CheckpointStore(join(dir, 'conflict.sqlite'));
  app = createPreparationOrchestrator({ omega, store, python, database: dbPath });
  const conflict = (await app.start({ ...input, sources: { 'a.py': 'def f():\n return 0 + 9\n' } }, 'run')).result;
  assert.equal(conflict.status, 'failed');
  assert.doesNotMatch(JSON.stringify(conflict.output), /Traceback|return 0 \+ 9/);
  store.close();
});
