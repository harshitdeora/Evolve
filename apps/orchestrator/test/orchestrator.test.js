import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, rmSync } from 'node:fs';
import { join } from 'node:path';
import { CheckpointStore } from '../src/checkpoints.js';
import { createOrchestrator, loadOmega } from '../src/index.js';

function fixture(t) {
  const dir = mkdtempSync(join(process.cwd(), '.test-'));
  t.after(() => rmSync(dir, { recursive: true, force: true, maxRetries: 3, retryDelay: 100 }));
  return join(dir, 'checkpoints.sqlite');
}

test('unconfigured never starts or resumes', async () => {
  const app = createOrchestrator();
  assert.deepEqual(app.status(), { configured: false });
  await assert.rejects(app.start({}), /unconfigured/);
  await assert.rejects(app.resume('x'), /unconfigured/);
});

test('checkpoint store persists input and checkpoints and rejects duplicate runs', async (t) => {
  const path = fixture(t);
  let db = new CheckpointStore(path);
  db.create('run', { value: 1 });
  assert.throws(() => db.create('run', {}));
  await db.put('run', { id: 'a', phase: 'failed' });
  db.close();
  db = new CheckpointStore(path);
  assert.deepEqual(db.input('run'), { value: 1 });
  assert.equal(db.latest('run').id, 'a');
  assert.throws(() => db.input('missing'), /Unknown run/);
  db.close();
});

test('adapter passes original input, tools and checkpoints to Omega', async (t) => {
  const store = new CheckpointStore(fixture(t));
  const workflow = { workflow: { id: 'graph' }, tools: ['tool'], agents: ['agent'] };
  let resumeArgs;
  const omega = {
    createOmega(options) {
      return { runtime: options, async runWorkflow(definition, input, { onEvent }) {
        assert.equal(definition, workflow);
        await onEvent({ kind: 'workflow.checkpointed', checkpoint: { id: 'c1', phase: 'failed' } });
        return { status: 'failed' };
      } };
    },
    AgentWorkflowRunner: class {
      constructor(options) { assert.deepEqual(options.runtime, { tools: ['tool'], agents: ['agent'] }); }
      async resume(...args) { resumeArgs = args; return { status: 'succeeded' }; }
    }
  };
  const app = createOrchestrator({ workflow, store, omega });
  assert.equal((await app.start({ x: 2 }, 'r')).result.status, 'failed');
  await app.resume('r');
  assert.deepEqual(resumeArgs, [workflow.workflow, { input: { x: 2 } }, { checkpoint: { id: 'c1', phase: 'failed' } }]);
  await store.put('r', { id: 'c2', phase: 'finished' });
  await assert.rejects(app.resume('r'), /finished/);
  store.close();
});

test('real Omega runs a workflow, persists checkpoints and resumes a failed tool', async (t) => {
  let omega;
  try { omega = await loadOmega(); }
  catch (error) {
    if (error.code === 'ERR_MODULE_NOT_FOUND' && error.message.includes('@future-agi/omega-core')) return t.skip('Omega SDK not installed');
    throw error;
  }
  let calls = 0;
  const task = omega.tool({ name: 'work', description: 'Test a retry', inputSchema: {}, execute: () => {
    calls++;
    if (calls === 1) throw new Error('temporary failure');
    return { ok: true };
  } });
  const workflow = omega.defineWorkflow({ name: 'Recovery test', steps: [omega.inputStep(), omega.toolStep('work', task), omega.outputStep('final')] });
  const path = fixture(t);
  let store = new CheckpointStore(path);
  let app = createOrchestrator({ workflow, store, omega });
  assert.equal((await app.start({}, 'real')).result.status, 'failed');
  assert.equal(store.latest('real').phase, 'failed');
  store.close();
  store = new CheckpointStore(path);
  app = createOrchestrator({ workflow, store, omega });
  const resumed = (await app.resume('real')).result;
  const finalPhase = store.latest('real').phase;
  store.close();
  assert.equal(resumed.status, 'succeeded', JSON.stringify(resumed.output));
  assert.equal(calls, 2);
  assert.equal(finalPhase, 'finished');
});
