import { spawn } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { isAbsolute } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createOrchestrator } from './index.js';

const bridge = fileURLToPath(new URL('./prepare_bridge.py', import.meta.url));
const plain = (v) => v !== null && typeof v === 'object' && !Array.isArray(v) && (Object.getPrototypeOf(v) === Object.prototype || Object.getPrototypeOf(v) === null);
const id = (v) => typeof v === 'string' && /^[A-Za-z0-9_-]{1,64}$/.test(v);

export function validatePreparation(input) {
  if (!plain(input) || !['baselineCommit,repository,sources', 'baselineCommit,inputDomain,repository,sources'].includes(Object.keys(input).sort((a, b) => a.localeCompare(b, 'en')).join(',')) ||
      ('inputDomain' in input && input.inputDomain !== 'json') ||
      ![input.repository, input.baselineCommit].every(v => typeof v === 'string' && v.trim() && v.length <= 256) || !plain(input.sources)) throw new Error('Invalid preparation input');
  const entries = Object.entries(input.sources);
  if (entries.length < 1 || entries.length > 20) throw new Error('Invalid preparation sources');
  let total = 0;
  for (const [path, source] of entries) {
    if (path.length > 256 || !path.endsWith('.py') || path.includes('\\') || path.includes(':') || path.includes('\0') || path.split('/').some(p => !p || p === '.' || p === '..') || typeof source !== 'string' || /[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?<![\uD800-\uDBFF])[\uDC00-\uDFFF]/u.test(source)) throw new Error('Invalid preparation source');
    const bytes = Buffer.byteLength(source, 'utf8');
    total += bytes;
    if (bytes > 100000 || total > 500000) throw new Error('Preparation sources exceed limit');
  }
}

export const validateEvolutionPreparation = validatePreparation;

function invokeBridge(python, database, request) {
  return new Promise((resolve, reject) => {
    // No shell, inherited environment, cwd import, source paths, or input as CLI options.
    const env = {};
    if (process.env.SystemRoot) env.SystemRoot = process.env.SystemRoot;
    const child = spawn(python, ['-I', bridge], { env, windowsHide: true, stdio: ['pipe', 'pipe', 'ignore'] });
    let output = '', failed = false;
    const fail = () => { if (!failed) { failed = true; child.kill(); reject(new Error('Preparation bridge failed')); } };
    const timer = setTimeout(fail, 30000);
    child.on('error', fail);
    child.stdin.on('error', fail);
    child.stdout.on('data', chunk => { output += chunk; if (output.length > 4096) fail(); });
    child.on('close', code => {
      clearTimeout(timer);
      if (failed) return;
      if (code !== 0) return fail();
      try {
        const result = JSON.parse(output);
        const evolution = request.mode === 'static-evolution-preparation';
        const keys = evolution ? 'attempts,baselines,candidates,children,mode,snapshotHash' : 'baselines,candidates,snapshotHash';
        if (!plain(result) || Object.keys(result).sort((a, b) => a.localeCompare(b, 'en')).join(',') !== keys ||
            !Number.isInteger(result.baselines) || result.baselines < 0 || result.baselines > 5 ||
            !Number.isInteger(result.candidates) || result.candidates < 0 || result.candidates > 20 ||
            typeof result.snapshotHash !== 'string' || !/^[0-9a-f]{64}$/.test(result.snapshotHash) ||
            (evolution && (result.mode !== request.mode || !Number.isInteger(result.attempts) || result.attempts < 0 || result.attempts > 20 || !Number.isInteger(result.children) || result.children < 0 || result.children > result.attempts))) throw new Error();
        resolve(result);
      } catch { fail(); }
    });
    child.stdin.end(JSON.stringify({ ...request, database }));
  });
}

function createWorkflow({ omega, python, database }, evolution) {
  if (!omega || typeof python !== 'string' || !isAbsolute(python) || typeof database !== 'string' || !isAbsolute(database) || python.includes('\0') || database.includes('\0')) throw new Error('Absolute trusted Python and database paths are required');
  const schema = { type: 'object', additionalProperties: true };
  const validate = omega.tool({ name: evolution ? 'evolve_evolution_input' : 'evolve_prepare_input', description: 'Validate bounded inert snapshot input', inputSchema: schema,
    execute({ runId, input }) { if (!id(runId)) throw new Error('Invalid run id'); validatePreparation(input); return { runId, input }; } });
  const prepare = omega.tool({ name: evolution ? 'evolve_prepare_evolution' : 'evolve_prepare_snapshot', description: 'Persist static preparation without executing snapshot code', inputSchema: schema,
    async execute({ content }) { if (!plain(content) || !id(content.runId)) throw new Error('Invalid preparation request'); validatePreparation(content.input); return invokeBridge(python, database, { runId: content.runId, ...content.input, ...(evolution ? { mode: 'static-evolution-preparation' } : {}) }); } });
  return omega.defineWorkflow({ id: evolution ? 'evolve-static-evolution-v1' : 'evolve-prepare-v1', name: evolution ? 'EVOLVE static evolution preparation' : 'EVOLVE static preparation', version: '1', steps: [omega.inputStep(), omega.toolStep('validate', validate), omega.toolStep('prepare', prepare), omega.outputStep('final')] });
}

export function createPreparationWorkflow(options) { return createWorkflow(options, false); }
export function createEvolutionPreparationWorkflow(options) { return createWorkflow(options, true); }

function createPreparationApp({ omega, store, python, database } = {}, evolution) {
  if (!store) throw new Error('Durable checkpoint store is required');
  const workflow = createWorkflow({ omega, python, database }, evolution);
  const app = createOrchestrator({ omega, store, workflow });
  return { status: app.status, start(input, runId = randomUUID()) { validatePreparation(input); if (!id(runId)) throw new Error('Invalid run id'); return app.start({ runId, input }, runId); }, resume: app.resume };
}

export function createPreparationOrchestrator(options) { return createPreparationApp(options, false); }
export function createEvolutionPreparationOrchestrator(options) { return createPreparationApp(options, true); }
