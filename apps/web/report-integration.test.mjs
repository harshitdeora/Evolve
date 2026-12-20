import test from 'node:test';
import assert from 'node:assert/strict';
import { spawn, spawnSync } from 'node:child_process';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createInterface } from 'node:readline';
import { fileURLToPath } from 'node:url';
import { parseRunReport } from './app/run-report.mjs';
import { memorySummary } from './app/workspace-views.mjs';
import { parseRunStatus } from './app/run-status.mjs';

const root = fileURLToPath(new URL('../..', import.meta.url));
const python = process.env.PYTHON || 'python';

test('actual loopback backend report is accepted by the frontend projection', { timeout: 20000 }, async t => {
  const directory = mkdtempSync(join(tmpdir(), 'evolve-report-http-'));
  const database = join(directory, 'state.db');
  const setup = `
import sys
from database.store import Store

store = Store(sys.argv[1])
store.create_run('example', 'private-repository', 'private-commit')
store.complete_stage('example', 'private-stage', {'secret': 'private-payload'})
store.remember('private-repository', 'immune', 'private-fingerprint', {'secret': 'private-memory'})
store.close()
`;
  const created = spawnSync(python, ['-c', setup, database], { cwd: root, encoding: 'utf8', timeout: 10000 });
  assert.equal(created.status, 0, created.stderr);
  const server = spawn(python, ['-u', '-m', 'backend', '--database', database, '--port', '0', '--origin', 'http://localhost:3000'],
    { cwd: root, stdio: ['ignore', 'pipe', 'pipe'] });
  const closed = new Promise(resolve => server.once('close', resolve));
  t.after(async () => {
    if (server.exitCode === null && server.signalCode === null) server.kill();
    await closed;
    rmSync(directory, { recursive: true, force: true, maxRetries: 3, retryDelay: 100 });
  });
  const lines = createInterface({ input: server.stdout });
  const line = await new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error('backend startup timed out')), 10000);
    lines.once('line', value => { clearTimeout(timer); resolve(value); });
    server.once('error', error => { clearTimeout(timer); reject(error); });
    server.once('exit', () => { clearTimeout(timer); reject(new Error('backend exited before startup')); });
  });
  lines.close();
  const match = /^Read-only API listening on (http:\/\/127\.0\.0\.1:\d+)$/.exec(line);
  assert.ok(match, 'backend returned an unexpected startup message');
  const statusResponse = await fetch(`${match[1]}/runs/example`, { headers: { Origin: 'http://localhost:3000' } });
  assert.equal(statusResponse.status, 200);
  const runStatus = parseRunStatus(await statusResponse.json());
  assert.equal(runStatus.status, 'created');
  assert.equal(runStatus.stages, 1);
  const response = await fetch(`${match[1]}/runs/example/report`, { headers: { Origin: 'http://localhost:3000' } });
  assert.equal(response.status, 200);
  assert.equal(response.headers.get('access-control-allow-origin'), 'http://localhost:3000');
  const raw = await response.text();
  assert.doesNotMatch(raw, /private-/);
  const report = parseRunReport(JSON.parse(raw));
  assert.ok(report);
  assert.equal(report.counts.completed_stages, 1);
  assert.equal(report.evidence.scanned, 1);
  assert.equal(report.evidence.benchmarkRecords, 0);
  const memoryResponse = await fetch(`${match[1]}/runs/example/memory-summary`, { headers: { Origin: 'http://localhost:3000' } });
  assert.equal(memoryResponse.status, 200);
  const memoryRaw = await memoryResponse.text();
  assert.doesNotMatch(memoryRaw, /private-/);
  assert.deepEqual(memorySummary(JSON.parse(memoryRaw)), {evolutionary: 0, immune: 1, strategy: 0, checkpoint: 0});
});
