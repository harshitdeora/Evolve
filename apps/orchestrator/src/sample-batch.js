import { spawn } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { isAbsolute } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createOrchestrator } from './index.js';
import { validatePreparation } from './prepare.js';

const bridge = fileURLToPath(new URL('./sample_batch_bridge.py', import.meta.url));
const hosts = new Set(['unix:///var/run/docker.sock', 'npipe:////./pipe/docker_engine', 'npipe:////./pipe/dockerDesktopLinuxEngine']);
const id = v => typeof v === 'string' && /^[A-Za-z0-9_-]{1,64}$/.test(v);
const plain = v => v !== null && typeof v === 'object' && !Array.isArray(v) && (Object.getPrototypeOf(v) === Object.prototype || Object.getPrototypeOf(v) === null);
const path = v => typeof v === 'string' && isAbsolute(v) && !v.includes('\0');
const text = v => typeof v === 'string' && v.trim().length > 0 && v.length <= 256 && !/[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?<![\uD800-\uDBFF])[\uDC00-\uDFFF]/u.test(v);

function jsonValue(v, depth = 0) {
  if (depth > 20) return false;
  if (v === null || typeof v === 'boolean') return true;
  if (typeof v === 'number') return Number.isFinite(v) && (!Number.isInteger(v) || Number.isSafeInteger(v));
  if (typeof v === 'string') return !/[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?<![\uD800-\uDBFF])[\uDC00-\uDFFF]/u.test(v);
  if (Array.isArray(v)) return v.length <= 1000 && v.every(x => jsonValue(x, depth + 1));
  return plain(v) && Object.keys(v).length <= 1000 && Object.entries(v).every(([k, x]) => jsonValue(k, depth + 1) && jsonValue(x, depth + 1));
}

export function validateSampleBatch(input) {
  if (!plain(input) || Object.keys(input).sort((a, b) => a.localeCompare(b, 'en')).join(',') !== 'baselineCommit,cases,function,maxCandidates,repository,sources') throw new Error('Invalid sampled batch input');
  validatePreparation({ repository: input.repository, baselineCommit: input.baselineCommit, sources: input.sources });
  if (Object.keys(input.sources).length !== 1 || !/^[A-Za-z_][A-Za-z0-9_]*$/.test(input.function) || typeof input.function !== 'string' || input.function.length > 128 || !Number.isInteger(input.maxCandidates) || input.maxCandidates < 1 || input.maxCandidates > 4 || !Array.isArray(input.cases) || input.cases.length < 1 || input.cases.length > 20) throw new Error('Invalid sampled batch input');
  const ids = new Set();
  for (const c of input.cases) {
    if (!plain(c) || Object.keys(c).sort((a, b) => a.localeCompare(b, 'en')).join(',') !== 'evidence,expected,id,input' || !text(c.id) || !text(c.evidence) || ids.has(c.id) || !jsonValue(c.input) || !jsonValue(c.expected)) throw new Error('Invalid references');
    ids.add(c.id);
  }
  if (Buffer.byteLength(JSON.stringify(input), 'utf8') > 200000) throw new Error('Sampled batch input exceeds limit');
}

function invokeBridge(options, runId, input) {
  return new Promise((resolve, reject) => {
    const env = {};
    if (process.env.SystemRoot) env.SystemRoot = process.env.SystemRoot;
    const child = spawn(options.python, ['-I', bridge], { env, windowsHide: true, stdio: ['pipe', 'pipe', 'ignore'] });
    let output = '', failed = false;
    const fail = () => { if (!failed) { failed = true; child.kill(); reject(new Error('Sample batch failed; reconcile before retry')); } };
    const timer = setTimeout(fail, 300000);
    child.on('error', fail); child.stdin.on('error', fail);
    child.stdout.on('data', chunk => { output += chunk; if (output.length > 4096) fail(); });
    child.on('close', code => {
      clearTimeout(timer);
      if (failed) return;
      if (code !== 0) return fail();
      try {
        const r = JSON.parse(output);
        if (!plain(r) || Object.keys(r).sort((a, b) => a.localeCompare(b, 'en')).join(',') !== 'candidates,eligible,sampled,statuses,trusted,verified' || !Number.isInteger(r.candidates) || r.candidates < 0 || r.candidates > 4 || !Array.isArray(r.statuses) || r.statuses.length !== r.candidates || !r.statuses.every(s => ['sampled_match', 'candidate_mismatch', 'baseline_mismatch'].includes(s)) || r.sampled !== (r.candidates > 0) || r.trusted !== false || r.verified !== false || r.eligible !== false) throw new Error();
        resolve(r);
      } catch { fail(); }
    });
    child.stdin.end(JSON.stringify({ runId, input, database: options.database, journal: options.database, python: options.python, image: options.image, dockerHost: options.dockerHost, dockerExecutable: options.dockerExecutable }));
  });
}

export function createSampleBatchOrchestrator(options = {}) {
  const { omega, store, python, database, dockerExecutable, dockerHost, image, enabled } = options;
  if (enabled !== true || !omega || !store || ![python, database, dockerExecutable].every(path) || !hosts.has(dockerHost) || typeof image !== 'string' || !/^[a-z0-9][a-z0-9._:/-]*@sha256:[0-9a-f]{64}$/.test(image)) throw new Error('Explicit opt-in and trusted local batch configuration required');
  const schema = { type: 'object', additionalProperties: true };
  const validate = omega.tool({ name: 'evolve_sample_input', description: 'Validate bounded inert snapshot and caller-supplied reference cases', inputSchema: schema,
    execute({ runId, input }) { if (!id(runId)) throw new Error('Invalid run id'); validateSampleBatch(input); return { runId, input }; } });
  const sample = omega.tool({ name: 'evolve_sample_batch', description: 'Run one bounded sampled batch using the fixed local Docker bridge', inputSchema: schema,
    async execute({ content }) { if (!plain(content) || !id(content.runId)) throw new Error('Invalid batch request'); validateSampleBatch(content.input); return invokeBridge({ python, database, dockerExecutable, dockerHost, image }, content.runId, content.input); } });
  const workflow = omega.defineWorkflow({ id: 'evolve-sampled-batch-v1', name: 'EVOLVE sampled batch', version: '1', steps: [omega.inputStep(), omega.toolStep('validate', validate), omega.toolStep('sample', sample), omega.outputStep('final')] });
  const app = createOrchestrator({ omega, store, workflow });
  return { status: () => ({ ...app.status(), executionAvailable: false, reason: 'recovery boundary not validated' }), start(input, runId = randomUUID()) { validateSampleBatch(input); if (!id(runId)) throw new Error('Invalid run id'); const detached = JSON.parse(JSON.stringify(input)); return app.start({ runId, input: detached }, runId); }, resume: app.resume };
}
