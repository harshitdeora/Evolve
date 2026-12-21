import ts from 'typescript';
export const compactNames = [
  'Baseline',
  'Trim indentation',
  'Tight punctuation',
  'Reduce gaps',
  'Combined spacing',
];

function parse(source, path) {
  const json = path.endsWith('.json');
  if (json) JSON.parse(source);
  const file = json
    ? ts.parseJsonText(path, source)
    : ts.createSourceFile(path, source, ts.ScriptTarget.Latest);
  if (file.parseDiagnostics.length) throw Error('Syntax is unsupported for compaction.');
  const tokens = [],
    fingerprint = [];
  let end = 0;
  function visit(node) {
    const children = node.getChildren(file);
    if (children.length) {
      fingerprint.push(node.kind, '(');
      for (const child of children) visit(child);
      fingerprint.push(')');
    } else {
      // JSX whitespace is part of a text node, including its leading spaces.
      const start = ts.isJsxText(node) ? node.pos : node.getStart(file);
      if (start < end) throw Error('Overlapping tokens.');
      const gap = source.slice(end, start);
      const text = source.slice(start, node.end);
      // Preserve comments and all line break positions relative to JS/TS tokens.
      const signature = /^\s*$/.test(gap) ? (json ? '' : gap.replace(/[ \t]/g, '')) : gap;
      fingerprint.push([node.kind, text, signature]);
      tokens.push({ gap, text });
      end = node.end;
    }
  }
  visit(file);
  if (end !== source.length) throw Error('Incomplete token stream.');
  return { tokens, signature: JSON.stringify(fingerprint) };
}

export function compact(source, path) {
  if (
    !/^[\w./-]+\.(?:[cm]?[jt]s|[jt]sx|json)$/.test(path) ||
    Buffer.byteLength(source) > 100000 ||
    source.includes('\0') ||
    /\r(?!\n)/.test(source)
  )
    throw Error(
      'Choose a JS, TS, JSX, TSX or JSON file up to 100 KB with a simple path and LF or CRLF lines.',
    );
  const { tokens, signature } = parse(source, path);
  return compactNames.map((_, index) => {
    let previous = '';
    const result = tokens
      .map(({ text, gap }) => {
        if (text && previous && /^[ \t\r\n]*$/.test(gap)) {
          if (index === 1 || index === 4) gap = gap.replace(/([\r\n])[ \t]+/g, '$1');
          if (index === 2 || index === 4) {
            if (path.endsWith('.json')) gap = '';
            else if (/[({[,;:]$/.test(previous) || /^[)}\],;:]/.test(text)) gap = gap.replace(/[ \t]/g, '');
          }
          if (index === 3) gap = gap.replace(/[ \t]+/g, ' ');
        }
        previous = text;
        return gap + text;
      })
      .join('');
    if (parse(result, path).signature !== signature)
      throw Error('Source compaction changed the syntax tree.');
    return result;
  });
}
