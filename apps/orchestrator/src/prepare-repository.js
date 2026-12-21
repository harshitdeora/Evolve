// Prepare a committed Python file as inert data using the Omega workflow.
import { executable } from './executable.js';
import { execFileSync } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { mkdirSync } from 'node:fs';
import { isAbsolute, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { CheckpointStore } from './checkpoints.js';
import { loadOmega } from './index.js';
import { createEvolutionPreparationOrchestrator } from './prepare.js';

export function validatePath(path) {
  if (typeof path !== 'string' || path.length > 256 || !path.endsWith('.py') ||
      path.includes('\\') || path.includes(':') || path.includes('\0') ||
      path.split('/').some(part => !part || part === '.' || part === '..')) {
    throw new Error('Use a canonical repository-relative Python path');
  }
}

export function readSnapshot(repository, path) {
  if (typeof repository !== 'string' || !isAbsolute(repository)) throw new Error('Repository path must be absolute');
  validatePath(path);
  // No shell, filters, checkout, hooks, submodules or repository code execution.
  // Ignore user/system Git config and replacement refs. Local repository config
  // remains untrusted; these read-only plumbing commands do not use textconv.
  const env = { PATH: process.env.PATH, GIT_CONFIG_NOSYSTEM: '1',
    GIT_CONFIG_GLOBAL: '/dev/null', GIT_NO_REPLACE_OBJECTS: '1', GIT_TERMINAL_PROMPT: '0' };
  if (process.env.SystemRoot) env.SystemRoot = process.env.SystemRoot;
  const git = args => execFileSync(executable('git'), ['--literal-pathspecs', '-c', 'core.fsmonitor=false', '-C', repository, ...args],
    { env, timeout: 15000, maxBuffer: 100001, windowsHide: true, stdio: ['ignore', 'pipe', 'ignore'] });
  const commit = git(['rev-parse', '--verify', 'HEAD^{commit}']).toString('ascii').trim();
  if (!/^(?:[0-9a-f]{40}|[0-9a-f]{64})$/.test(commit)) throw new Error('Invalid Git commit');
  const entry = git(['ls-tree', '-z', commit, '--', path]);
  const tab = entry.indexOf(9);
  if (tab < 0 || entry.at(-1) !== 0 || entry.subarray(tab + 1, -1).toString('utf8') !== path ||
      !/^100(?:644|755) blob [0-9a-f]{40,64}$/.test(entry.subarray(0, tab).toString('ascii'))) {
    throw new Error('Selected path must be a committed regular file');
  }
  const bytes = git(['cat-file', 'blob', `${commit}:${path}`]);
  if (bytes.length > 100000) throw new Error('Source exceeds 100000 bytes');
  const source = new TextDecoder('utf-8', { fatal: true }).decode(bytes);
  return { commit, source };
}

export async function prepareRepository(repository, path, outputDirectory, python, domain) {
  if (!isAbsolute(outputDirectory) || !isAbsolute(python)) throw new Error('Absolute output and Python paths required');
  if (domain !== undefined && domain !== 'json') throw new Error('The only supported input domain is json');
  const { commit, source } = readSnapshot(repository, path);
  const runId = randomUUID();
  const directory = join(outputDirectory, runId);
  mkdirSync(directory, { recursive: false });
  const database = join(directory, 'pipeline.sqlite');
  const store = new CheckpointStore(join(directory, 'omega.sqlite'));
  try {
    const app = createEvolutionPreparationOrchestrator({ omega: await loadOmega(), store, python, database });
    const { result } = await app.start({ repository: resolve(repository), baselineCommit: commit,
      sources: { [path]: source }, ...(domain === undefined ? {} : { inputDomain: domain }) }, runId);
    if (result.status !== 'succeeded') throw new Error('Omega preparation failed');
    return { runId, database, baselineCommit: commit, ...result.output.content,
      verified: false, autonomous: false };
  } finally { store.close(); }
}

async function main() {
  if (process.argv.length < 6 || process.argv.length > 7) throw new Error('Usage: node src/prepare-repository.js <absolute-repository> <relative-python-file> <absolute-output-directory> <absolute-python-executable> [json]');
  const result = await prepareRepository(...process.argv.slice(2));
  console.log(JSON.stringify(result, null, 2));
}
if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main().catch(error => { console.error(error.message); process.exitCode = 1; });
}
