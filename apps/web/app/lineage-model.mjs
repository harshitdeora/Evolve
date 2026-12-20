/** @typedef {{ id: string, generation: number, parents: string[] }} Variant */

/** @param {unknown} value @returns {{ variants: Variant[], omitted: number } | null} */
export function parseLineage(value) {
  if (!value || typeof value !== 'object' || !('variants' in value) || !('omitted' in value)) return null;
  const { variants, omitted } = value;
  if (!Array.isArray(variants) || !Number.isSafeInteger(omitted) || omitted < 0) return null;
  const ids = new Set();
  for (const item of variants) {
    if (!item || typeof item !== 'object' || typeof item.id !== 'string' ||
        !Number.isSafeInteger(item.generation) || item.generation < 0 ||
        !Array.isArray(item.parents) || !item.parents.every(parent => typeof parent === 'string') || ids.has(item.id)) return null;
    ids.add(item.id);
  }
  return { variants, omitted };
}

/** Layout uses generation as a column; only recorded links between visible nodes are drawn.
 * @param {Variant[]} variants
 * @param {string} query
 * @param {string} generation
 */
export function buildGraph(variants, query, generation) {
  const needle = query.trim().toLocaleLowerCase();
  const visible = variants.filter(node => (!needle || node.id.toLocaleLowerCase().includes(needle)) &&
    (generation === 'all' || String(node.generation) === generation));
  const generations = [...new Set(visible.map(node => node.generation))].sort((a, b) => a - b);
  const counts = new Map();
  const nodes = visible.map(node => {
    const row = counts.get(node.generation) || 0;
    counts.set(node.generation, row + 1);
    return { ...node, x: 30 + generations.indexOf(node.generation) * 230, y: 30 + row * 90 };
  });
  const byId = new Map(nodes.map(node => [node.id, node]));
  const edges = nodes.flatMap(child => child.parents.flatMap(parentId => {
    const parent = byId.get(parentId);
    return parent ? [{ parent, child }] : [];
  }));
  return { nodes, edges, width: Math.max(260, generations.length * 230 + 30),
    height: Math.max(120, ...[...counts.values()].map(count => count * 90 + 30)) };
}
