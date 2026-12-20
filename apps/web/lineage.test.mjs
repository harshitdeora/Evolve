import test from 'node:test';
import assert from 'node:assert/strict';
import { parseLineage, buildGraph } from './app/lineage-model.mjs';

const variants = [
  { id: 'root', generation: 0, parents: [] },
  { id: 'child', generation: 1, parents: ['root', 'missing'] },
  { id: 'merge', generation: 2, parents: ['root', 'child'] },
];

test('validates the response and rejects ambiguous or malformed records', () => {
  assert.deepEqual(parseLineage({ variants, omitted: 2 }), { variants, omitted: 2 });
  assert.equal(parseLineage({ variants: [], omitted: -1 }), null);
  assert.equal(parseLineage({ variants: [variants[0], variants[0]], omitted: 0 }), null);
  assert.equal(parseLineage({ variants: [{ id: 'x', generation: 0, parents: [4] }], omitted: 0 }), null);
  assert.deepEqual(parseLineage({ variants: [], omitted: 0 }), { variants: [], omitted: 0 });
});

test('draws only recorded connections with both endpoints returned and visible', () => {
  const all = buildGraph(variants, '', 'all');
  assert.deepEqual(all.edges.map(edge => [edge.parent.id, edge.child.id]), [['root', 'child'], ['root', 'merge'], ['child', 'merge']]);
  assert.equal(buildGraph(variants, 'CHILD', 'all').edges.length, 0);
  assert.deepEqual(buildGraph(variants, '', '1').nodes.map(node => node.id), ['child']);
  assert.equal(buildGraph(variants, 'absent', 'all').nodes.length, 0);
});

test('places generations in ordered columns and same-generation nodes in separate rows', () => {
  const graph = buildGraph([variants[1], variants[0], { id: 'sibling', generation: 1, parents: ['root'] }], '', 'all');
  const root = graph.nodes.find(node => node.id === 'root');
  const child = graph.nodes.find(node => node.id === 'child');
  const sibling = graph.nodes.find(node => node.id === 'sibling');
  assert.ok(root.x < child.x);
  assert.equal(child.x, sibling.x);
  assert.notEqual(child.y, sibling.y);
});
