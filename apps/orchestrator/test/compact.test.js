import test from 'node:test';
import assert from 'node:assert/strict';
import { compact } from '../src/compact.js';
import { publicTree } from '../src/public-tree.js';

test('Source optimization keeps literals, regular expressions, comments and return newlines', () => {
  const source =
    '// keep this\nfunction sample() {\n  return\n  { value: " a   b " };\n}\nconst mask = /a  b/;\n';
  const edits = compact(source, 'src/app.js');
  assert.equal(edits[0], source);
  assert.ok(edits[4].length < source.length);
  for (const edit of edits) {
    for (const literal of ['// keep this', '" a   b "', '/a  b/', 'return\n'])
      assert.ok(edit.includes(literal));
  }
});
test('JSON number spelling, key order, and duplicate tokens survive compaction', () => {
  const json = '{"n": 1e3, "n": -0, "s":  "  x  "}\n';
  assert.equal(compact(json, 'data.json')[4], '{"n":1e3,"n":-0,"s":"  x  "}\n');
});
test('Reject malformed and unsupported sources', () => {
  assert.throws(() => compact('bad (\n', 'src/app.ts'));
  assert.throws(() => compact('{}\n', 'a.txt'));
  assert.throws(() => compact('{"x":,}\n', 'a.json'));
});
test('Public Git rejects unsafe paths before transport', async () => {
  for (const name of ['../x', 'foo/..', 'owner/repo/extra', 'https://example.com', 'user/a?b']) {
    await assert.rejects(publicTree(name), /Invalid repository/);
  }
});
test('JSX and TSX keep significant spaces and missing final newline', () => {
  const jsx = 'const view = (<div>  a  <span> x </span>  b  </div>);  const n = { count:  1 };';
  for (const path of ['app.jsx', 'app.tsx']) {
    const edits = compact(jsx, path);
    assert.ok(edits[4].length < jsx.length);
    for (const edit of edits) {
      assert.ok(edit.includes('<div>  a  <span> x </span>  b  </div>'));
      assert.ok(edit.endsWith(';'));
    }
  }
});
