import test from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, mkdtempSync, rmSync } from 'node:fs';
import { join } from 'node:path';
import { execFileSync } from 'node:child_process';
import { DatabaseSync } from 'node:sqlite';
import { CheckpointStore } from '../src/checkpoints.js';
import { loadOmega } from '../src/index.js';
import { createEvolutionPreparationOrchestrator, validateEvolutionPreparation } from '../src/prepare.js';

const input = { repository: 'test', baselineCommit: 'abc', sources: { 'a.py': 'def f():\n    return 0 + 4\n' } };

test('evolution preparation accepts only bounded inert snapshot input', () => {
  validateEvolutionPreparation(input);
  validateEvolutionPreparation({ ...input, inputDomain: 'json' });
  for (const invalid of [
    null, {}, { ...input, repository: '' }, { ...input, baselineCommit: '' },
    { ...input, issues: [] }, { ...input, maxPairs: 1 }, { ...input, inputDomain: 'anything' },
    ...[{}, { '../a.py': '' }, { 'C:/a.py': '' }, { 'a.py': 'x'.repeat(100001) },
      { 'a.py': '\ud800' }, { 'a.py': 42 }].map(sources => ({ ...input, sources }))
  ]) assert.throws(() => validateEvolutionPreparation(invalid));
});

test('real Omega carries an explicit JSON-domain assertion into preparation', async t => {
  const omega = await loadOmega();
  const python = execFileSync('python', ['-c', 'import sys; print(sys.executable)'], { encoding: 'utf8' }).trim();
  const dir = mkdtempSync(join(process.cwd(), '.test-json-prepare-'));
  const store = new CheckpointStore(join(dir, 'omega.sqlite'));
  t.after(() => { store.close(); rmSync(dir, { recursive: true, force: true, maxRetries: 3, retryDelay: 100 }); });
  const app = createEvolutionPreparationOrchestrator({ omega, store, python, database: join(dir, 'pipeline.sqlite') });
  const source = 'def unique(values):\n    result = []\n    for value in values:\n        if value not in result:\n            result.append(value)\n    return result\n';
  const result = (await app.start({ ...input, sources: { 'a.py': source }, inputDomain: 'json' }, 'json-run')).result;
  assert.equal(result.status, 'succeeded');
  assert.equal(result.output.content.candidates, 1);
});

test('real Omega evolution preparation reconciles SQLite on validation checkpoint resume', async t => {
  const omega = await loadOmega();
  const python = execFileSync('python', ['-c', 'import sys; print(sys.executable)'], { encoding: 'utf8' }).trim();
  const dir = mkdtempSync(join(process.cwd(), '.test-evolution-prepare-'));
  t.after(() => rmSync(dir, { recursive: true, force: true, maxRetries: 3, retryDelay: 100 }));
  const marker = join(dir, 'executed');
  const snapshot = { ...input, sources: { 'a.py': `open(${JSON.stringify(marker)}, 'w').write('executed')\ndef f():\n    return (0 + 4, 0 + 5)\n` } };
  const database = join(dir, 'pipeline.sqlite');
  let store = new CheckpointStore(join(dir, 'checkpoints.sqlite'));
  let app = createEvolutionPreparationOrchestrator({ omega, store, python, database });
  const result = (await app.start(snapshot, 'run')).result;
  assert.equal(result.status, 'succeeded', JSON.stringify(result.output));
  const output = result.output.content;
  assert.equal(output.mode, 'static-evolution-preparation');
  for (const field of ['baselines', 'candidates', 'attempts', 'children']) {
    assert.ok(Number.isInteger(output[field]) && output[field] >= 0, field);
  }
  assert.ok(output.baselines > 0);
  assert.ok(output.candidates > 0);
  assert.ok(output.attempts > 0, 'exercise crossover attempts');
  assert.ok(output.children > 0, 'exercise actual child preparation');
  assert.match(output.snapshotHash, /^[0-9a-f]{64}$/);
  assert.equal(existsSync(marker), false, 'snapshot code must not execute');

  const checkpoint = result.checkpoints.find(c => c.completedNodeIds.includes('validate'));
  assert.ok(checkpoint, 'checkpoint immediately after validation');
  const db = new DatabaseSync(database);
  const readEvidence = () => Object.fromEntries(['runs', 'stages', 'events', 'variants', 'variant_parents'].map(table => [
    table, db.prepare(`SELECT * FROM ${table} ORDER BY rowid`).all().map(row => ({ ...row }))
  ]));
  const before = readEvidence();
  assert.equal(before.variants.filter(row => row.generation === 0).length, output.baselines);
  assert.equal(before.variants.filter(row => row.generation === 1).length, output.candidates);
  assert.equal(before.variants.filter(row => row.generation === 2).length, output.children);
  assert.equal(before.stages.filter(row => /^pipeline\.evolution\.pair\.\d+$/.test(row.stage_key)).length, output.attempts);
  assert.ok(before.stages.some(row => row.stage_key === 'pipeline.evolution.complete'));
  store.close();
  store = new CheckpointStore(join(dir, 'resume.sqlite'));
  store.create('run', { runId: 'run', input: snapshot });
  await store.put('run', checkpoint);
  store.close();
  store = new CheckpointStore(join(dir, 'resume.sqlite'));
  app = createEvolutionPreparationOrchestrator({ omega, store, python, database });
  const resumed = (await app.resume('run')).result;
  assert.equal(resumed.status, 'succeeded', JSON.stringify(resumed.output));
  assert.deepEqual(resumed.output.content, output);
  assert.deepEqual(readEvidence(), before, 'replay must not duplicate or alter evidence');
  assert.equal(store.latest('run').phase, 'finished');
  assert.equal(existsSync(marker), false, 'resume must not execute source or candidates');
  store.close();

  store = new CheckpointStore(join(dir, 'conflict.sqlite'));
  app = createEvolutionPreparationOrchestrator({ omega, store, python, database });
  const conflict = (await app.start({ ...snapshot, sources: { 'a.py': 'def f():\n    return 0 + 9\n' } }, 'run')).result;
  assert.equal(conflict.status, 'failed');
  assert.doesNotMatch(JSON.stringify(conflict.output), /Traceback|return 0 \+ 9/);
  assert.deepEqual(readEvidence(), before, 'conflicting snapshot must not alter evidence');
  assert.equal(existsSync(marker), false);
  db.close();
  store.close();
});
