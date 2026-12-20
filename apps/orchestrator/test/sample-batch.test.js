import test from 'node:test';
import assert from 'node:assert/strict';
import { chmodSync, existsSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { execFileSync, spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { CheckpointStore } from '../src/checkpoints.js';
import { loadOmega } from '../src/index.js';
import { createSampleBatchOrchestrator } from '../src/sample-batch.js';

const image = `python@sha256:${'a'.repeat(64)}`;
const dockerHost = process.platform === 'win32'
  ? 'npipe:////./pipe/dockerDesktopLinuxEngine' : 'unix:///var/run/docker.sock';
const bridge = fileURLToPath(new URL('../src/sample_batch_bridge.py', import.meta.url));
const sampleModule = new URL('../src/sample-batch.js', import.meta.url).href;
const checkpointModule = new URL('../src/checkpoints.js', import.meta.url).href;
const indexModule = new URL('../src/index.js', import.meta.url).href;

function fixture(t) {
  const dir = mkdtempSync(join(process.cwd(), '.test-sample-batch-'));
  const resources = {};
  t.after(() => {
    resources.store?.close();
    rmSync(dir, { recursive: true, force: true, maxRetries: 3, retryDelay: 100 });
  });
  const python = execFileSync('python', ['-c', 'import sys; print(sys.executable)'], { encoding: 'utf8' }).trim();
  const marker = join(dir, 'source-executed');
  const calls = join(dir, 'docker-calls');
  // A missing executable is used on Windows: .cmd scripts are not executable by
  // Python's shell-free Popen. On POSIX the fake logs calls but never interprets
  // stdin or invokes Docker, Python, the container harness, or candidate code.
  const dockerExecutable = join(dir, process.platform === 'win32' ? 'missing-docker.exe' : 'fake-docker');
  if (process.platform !== 'win32') {
    writeFileSync(dockerExecutable, `#!/bin/sh\nprintf 'called\\n' >> '${calls.replaceAll("'", "'\\''")}'\nexit 1\n`);
    chmodSync(dockerExecutable, 0o700);
  }
  const input = {
    repository: 'repo', baselineCommit: 'commit',
    sources: { 'a.py': `open(${JSON.stringify(marker)}, 'w').write('executed')\ndef f(x):\n    return x + (10 + 20)\n` },
    cases: [{ id: 'one', input: 2, expected: 32, evidence: 'independent fixture' }],
    function: 'f', maxCandidates: 1
  };
  return { resources, dir, marker, calls, input, python, dockerExecutable,
    database: join(dir, 'pipeline.sqlite'),
    checkpoints: join(dir, 'checkpoints.sqlite'), dockerHost, image };
}

function options(f, omega, store) {
  return { omega, store, python: f.python, database: f.database,
    dockerExecutable: f.dockerExecutable, dockerHost: f.dockerHost, image: f.image, enabled: true };
}

test('disabled Python bridge rejects a well-formed batch before any execution', t => {
  const f = fixture(t);
  const request = { input: f.input, runId: 'run', database: f.database,
    dockerExecutable: f.dockerExecutable, dockerHost, image };
  const result = spawnSync(f.python, ['-I', bridge], {
    input: JSON.stringify(request), encoding: 'utf8', timeout: 15000, windowsHide: true
  });
  assert.ifError(result.error);
  assert.notEqual(result.status, 0);
  assert.equal(result.stdout, '');
  assert.doesNotMatch(result.stderr, /Traceback|source-executed|independent fixture/);
  assert.equal(existsSync(f.calls), false, 'disabled bridge must not contact Docker');
  assert.equal(existsSync(f.marker), false, 'source must never execute on the host');
  assert.equal(existsSync(f.database), false, 'disabled bridge must not write pipeline evidence');
});

test('sampled batch is explicit opt-in and rejects unsafe configuration', async t => {
  const f = fixture(t);
  const omega = await loadOmega();
  const store = new CheckpointStore(f.checkpoints);
  f.resources.store = store;
  const base = options(f, omega, store);
  for (const bad of [
    { enabled: false }, { enabled: undefined }, { dockerExecutable: 'docker' },
    { dockerHost: 'tcp://example.com:2375' }, { image: 'python:latest' },
    { database: 'relative.sqlite' }
  ]) {
    assert.throws(() => createSampleBatchOrchestrator({ ...base, ...bad }), JSON.stringify(bad));
  }
  assert.equal(existsSync(f.calls), false);
  assert.equal(existsSync(f.marker), false);
});

test('real Omega rejects malformed batch inputs before contacting Docker', async t => {
  const f = fixture(t);
  const omega = await loadOmega();
  const store = new CheckpointStore(f.checkpoints);
  f.resources.store = store;
  const app = createSampleBatchOrchestrator(options(f, omega, store));
  assert.deepEqual(app.status(), { configured: true, executionAvailable: false, reason: 'recovery boundary not validated' });
  const badInputs = [
    { ...f.input, maxCandidates: 0 }, { ...f.input, maxCandidates: 5 },
    { ...f.input, maxCandidates: true }, { ...f.input, function: 'x.y' },
    { ...f.input, sources: { '../a.py': 'def f(x): return x' } },
    { ...f.input, cases: [] },
    { ...f.input, cases: [f.input.cases[0], f.input.cases[0]] }
  ];
  for (const [i, input] of badInputs.entries()) {
    assert.throws(() => app.start(input, `invalid-${i}`), `invalid input ${i}`);
  }
  assert.equal(existsSync(f.calls), false);
  assert.equal(existsSync(f.marker), false);
});

test('real Omega fails closed across process restart while bridge is disabled', t => {
  const f = fixture(t);
  // Fresh processes ensure the second attempt cannot rely on in-memory state.
  // Both branches tolerate a rejected promise or an Omega failed result, but not success.
  const script = `
    import { CheckpointStore } from ${JSON.stringify(checkpointModule)};
    import { loadOmega } from ${JSON.stringify(indexModule)};
    import { createSampleBatchOrchestrator } from ${JSON.stringify(sampleModule)};
    const f = JSON.parse(process.argv[1]);
    const store = new CheckpointStore(f.checkpoints);
    const app = createSampleBatchOrchestrator({ omega: await loadOmega(), store,
      python: f.python, database: f.database,
      dockerExecutable: f.dockerExecutable, dockerHost: f.dockerHost, image: f.image, enabled: true });
    let state;
    try {
      const value = process.argv[2] === 'start' ? await app.start(f.input, 'run') : await app.resume('run');
      state = value?.result?.status;
    } catch { state = 'rejected'; }
    store.close();
    if (state !== 'failed' && state !== 'rejected') process.exitCode = 2;
    console.log(JSON.stringify({ state }));
  `;
  for (const phase of ['start', 'resume']) {
    const result = spawnSync(process.execPath, ['--input-type=module', '-e', script, JSON.stringify(f), phase],
      { encoding: 'utf8', timeout: 60000, windowsHide: true });
    assert.ifError(result.error);
    assert.equal(result.status, 0, `${phase}: ${result.stderr}\n${result.stdout}`);
    assert.match(result.stdout, /"state":"(?:failed|rejected)"/);
    assert.equal(existsSync(f.calls), false, `${phase} must not invoke Docker`);
    assert.equal(existsSync(f.marker), false, `${phase} must not execute source`);
    assert.equal(existsSync(f.database), false, `${phase} must not create pipeline evidence`);
  }
});
