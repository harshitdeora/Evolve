import { executable } from './executable.js';
import { execFile } from 'node:child_process';
import { promisify } from 'node:util';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

// Public transport with no checkout, credential helpers, user config or submodules.
export async function publicTree(repo, requested) {
  if (!/^[\w-]+\/[\w.-]+$/.test(repo) || ['.', '..'].includes(repo.split('/')[1]))
    throw Error('Invalid repository');
  const cwd = await mkdtemp(join(tmpdir(), 'evolve-tree-'));
  const url = 'https://github.com/' + repo + '.git';
  const git = async (...args) =>
    (
      await promisify(execFile)(
        executable('git'),
        [
          '-c',
          'credential.helper=',
          '-c',
          'http.followRedirects=false',
          '-c',
          'protocol.allow=never',
          '-c',
          'protocol.https.allow=always',
          ...args,
        ],
        {
          cwd,
          timeout: 20000,
          maxBuffer: 16000000,
          windowsHide: true,
          env: {
            PATH: process.env.PATH,
            SystemRoot: process.env.SystemRoot,
            HOME: cwd,
            GIT_CONFIG_GLOBAL: join(cwd, 'empty'),
            GIT_CONFIG_NOSYSTEM: '1',
            GIT_TERMINAL_PROMPT: '0',
            GIT_LFS_SKIP_SMUDGE: '1',
          },
        },
      )
    ).stdout;
  try {
    const refs = await git('ls-remote', '--symref', url, 'HEAD', 'refs/heads/*');
    const branch = requested || refs.match(/^ref: refs\/heads\/(.+?)\s+HEAD/m)?.[1];
    const heads = new Map(
      [...refs.matchAll(/^([a-f0-9]{40})\s+refs\/heads\/(.+)$/gm)].map((m) => [m[2].trim(), m[1]]),
    );
    const sha = heads.get(branch);
    if (!sha) throw Error('No branch');
    await git('init', '--bare', '--template=', '.');
    await git('fetch', '--depth=1', '--filter=blob:none', '--no-tags', '--no-recurse-submodules', url, sha);
    const tree = (await git('ls-tree', '-rz', sha)).split('\0').flatMap((line) => {
      const m = line.match(/^(100644|100755) blob ([a-f0-9]{40})\t(.+)$/);
      return m ? [{ mode: m[1], sha: m[2], path: m[3] }] : [];
    });
    const commit = (await git('log', '-1', '--format=%cI %s', sha)).trim().slice(0, 160);
    return { branch, sha, branches: [...heads.keys()], tree, commit };
  } catch {
    throw Error(
      'Could not read this public branch. Check the URL, Git installation and repository access. Private repositories need a configured token.',
    );
  } finally {
    await rm(cwd, { recursive: true, force: true, maxRetries: 3 });
  }
}

export async function publicBlob(info, file) {
  const path = file.path.split('/').map(encodeURIComponent).join('/');
  const res = await fetch('https://raw.githubusercontent.com/' + info.repo + '/' + info.sha + '/' + path, {
    redirect: 'error',
    signal: AbortSignal.timeout(15000),
  });
  if (!res.ok) throw Error('GitHub could not return this file.');
  const chunks = [];
  let length = 0;
  for await (const chunk of res.body) {
    length += chunk.length;
    if (length > 500000) throw Error('Choose a file up to 500 KB.');
    chunks.push(chunk);
  }
  return Buffer.concat(chunks);
}
