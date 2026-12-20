import test from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { readSnapshot, validatePath } from '../src/prepare-repository.js';

test('reads the committed snapshot, not uncommitted changes', t => {
  const repo = mkdtempSync(join(tmpdir(), 'evolve-git-'));
  t.after(() => rmSync(repo, { recursive: true, force: true }));
  const git = (...args) => execFileSync('git', ['-C', repo, ...args], { stdio: 'ignore' });
  git('init');
  writeFileSync(join(repo, 'example.py'), 'def f(x):\n    return x\n');
  git('add', 'example.py');
  git('-c', 'user.name=Test', '-c', 'user.email=test@example.com', 'commit', '-m', 'baseline');
  writeFileSync(join(repo, 'example.py'), 'uncommitted');
  const result = readSnapshot(repo, 'example.py');
  assert.match(result.commit, /^[a-f0-9]{40,64}$/);
  assert.equal(result.source, 'def f(x):\n    return x\n');
  assert.throws(() => readSnapshot(repo, 'missing.py'));
  const blob = execFileSync('git', ['-C', repo, 'hash-object', '-w', '--stdin'],
    { input: 'example.py', encoding: 'utf8' }).trim();
  git('update-index', '--add', '--cacheinfo', `120000,${blob},link.py`);
  git('-c', 'user.name=Test', '-c', 'user.email=test@example.com', 'commit', '-m', 'symlink');
  assert.throws(() => readSnapshot(repo, 'link.py'), /regular file/);
});

test('rejects path traversal and non-Python inputs', () => {
  for (const path of ['../x.py', '/x.py', 'a\\b.py', 'a//b.py', 'a:thing.py', 'a.txt']) {
    assert.throws(() => validatePath(path));
  }
  assert.doesNotThrow(() => validatePath('src/example.py'));
});
