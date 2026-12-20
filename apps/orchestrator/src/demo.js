// Run the checked-in fixture through the existing, non-executing Omega workflow.
import { execFileSync } from 'node:child_process';
import { createHash, randomUUID } from 'node:crypto';
import { mkdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { CheckpointStore } from './checkpoints.js';
import { loadOmega } from './index.js';
import { createEvolutionPreparationOrchestrator } from './prepare.js';

const root = fileURLToPath(new URL('../../../', import.meta.url));
const source = readFileSync(join(root, 'demo-repositories/catalog/static_example.py'), 'utf8');
const python = execFileSync('python', ['-c', 'import sys; print(sys.executable)'],
  { encoding: 'utf8', timeout: 10000, windowsHide: true }).trim();
const runId = randomUUID();
const directory = join(root, 'runs', `demo-${runId}`);
mkdirSync(directory, { recursive: false });
const database = join(directory, 'pipeline.sqlite');
const store = new CheckpointStore(join(directory, 'omega.sqlite'));
try {
  const app = createEvolutionPreparationOrchestrator({ omega: await loadOmega(), store, python, database });
  const { result } = await app.start({ repository: 'checked-in-catalog-fixture',
    baselineCommit: `sha256:${createHash('sha256').update(source).digest('hex')}`,
    sources: { 'static_example.py': source } }, runId);
  if (result.status !== 'succeeded') throw new Error('Omega preparation failed');
  console.log(JSON.stringify({ runId, database, ...result.output.content,
    verified: false, autonomous: false }, null, 2));
} finally {
  store.close();
}
