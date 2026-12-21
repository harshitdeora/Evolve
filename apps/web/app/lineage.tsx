'use client';

import { useState } from 'react';
import { buildGraph, parseLineage } from './lineage-model.mjs';

type Evidence = {
  strategy: string;
  failure?: unknown;
  diff: string;
  tests: number;
  samples: { us: number; peak: number }[];
  proof?: { status: string };
};
export function Lineage({
  data,
  evidence,
  selectedWinner,
}: {
  data: unknown;
  evidence?: Evidence[];
  selectedWinner?: string;
}) {
  const [query, setQuery] = useState('');
  const [generation, setGeneration] = useState('all');
  const [selected, setSelected] = useState<string | null>(null);
  const [zoom, setZoom] = useState(1);
  const lineage = parseLineage(data);
  if (!lineage) return <p>Lineage response did not match the expected API contract.</p>;
  if (!lineage.variants.length)
    return <p>No stored variants are available for this run. Omitted records: {lineage.omitted}.</p>;

  const graph = buildGraph(lineage.variants, query, generation);
  const generations = [...new Set(lineage.variants.map((node) => node.generation))].sort((a, b) => a - b);
  const inspected = graph.nodes.find((node) => node.id === selected);
  const evidenceRow = evidence?.find((e) => e.strategy === inspected?.id);
  const knownIds = new Set(lineage.variants.map((node) => node.id));
  return (
    <div className="lineage">
      {!evidence && (
        <>
          <p>
            Stored ancestry only. This view does not establish correctness, benchmark results, or eligibility.
            It is not a historical replay.
          </p>
          <p>
            The API omitted {lineage.omitted} records. Parent references absent from this response are listed
            in details but cannot be drawn. Filters hide nodes and their connections.
          </p>
        </>
      )}
      <div className="lineage-controls">
        <label>
          Find variant{' '}
          <input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Filter by ID"
          />
        </label>
        <label>
          Generation{' '}
          <select value={generation} onChange={(event) => setGeneration(event.target.value)}>
            <option value="all">All generations</option>
            {generations.map((value) => (
              <option key={value} value={value}>
                G{value}
              </option>
            ))}
          </select>
        </label>
        <div className="zoom-controls" aria-label="Graph zoom">
          <button
            type="button"
            onClick={() => setZoom((value) => Math.max(0.5, value - 0.25))}
            disabled={zoom <= 0.5}
          >
            −
          </button>
          <span>{Math.round(zoom * 100)}%</span>
          <button
            type="button"
            onClick={() => setZoom((value) => Math.min(2, value + 0.25))}
            disabled={zoom >= 2}
          >
            +
          </button>
          <button type="button" onClick={() => setZoom(1)}>
            Reset
          </button>
        </div>
      </div>
      <p>
        {graph.nodes.length} of {lineage.variants.length} returned variants shown. Arrows point from parent to
        child. Scroll the graph to explore; select a variant below to inspect it.
      </p>
      {graph.nodes.length ? (
        <div
          className="lineage-viewport"
          role="region"
          aria-label="Lineage graph, scroll to explore"
          tabIndex={0}
        >
          <svg
            width={graph.width * zoom}
            height={graph.height * zoom}
            viewBox={`0 0 ${graph.width} ${graph.height}`}
            aria-hidden="true"
          >
            <defs>
              <marker
                id="lineage-arrow"
                viewBox="0 0 10 10"
                refX="9"
                refY="5"
                markerWidth="6"
                markerHeight="6"
                orient="auto-start-reverse"
              >
                <path d="M 0 0 L 10 5 L 0 10 z" fill="#83af94" />
              </marker>
            </defs>
            {graph.edges.map(({ parent, child }, index) => (
              <path
                key={`${parent.id}-${child.id}-${index}`}
                d={`M ${parent.x + 180} ${parent.y + 25} L ${child.x} ${child.y + 25}`}
                className="lineage-edge"
                markerEnd="url(#lineage-arrow)"
              />
            ))}
            {graph.nodes.map((node) => (
              <g
                key={node.id}
                onClick={() => setSelected(node.id)}
                className="lineage-node"
                data-verdict={
                  node.id === selectedWinner
                    ? 'winner'
                    : evidence?.find((e) => e.strategy === node.id)?.failure
                      ? 'failed'
                      : evidence && node.generation
                        ? 'passed'
                        : ''
                }
                data-selected={selected === node.id}
                data-variant={node.generation > 0}
              >
                <rect x={node.x} y={node.y} width="180" height="50" rx="4" />
                <circle cx={node.x + 11} cy={node.y + 16} r="4" />
                <text x={node.x + 22} y={node.y + 19}>
                  G{node.generation}
                </text>
                <text x={node.x + 10} y={node.y + 38}>
                  {node.id.length > 22 ? `${node.id.slice(0, 22)}…` : node.id}
                </text>
              </g>
            ))}
          </svg>
        </div>
      ) : (
        <p>No variants match these filters.</p>
      )}
      <label className="lineage-select">
        Inspect variant{' '}
        <select value={inspected?.id ?? ''} onChange={(event) => setSelected(event.target.value || null)}>
          <option value="">Select a visible variant</option>
          {graph.nodes.map((node) => (
            <option key={node.id} value={node.id}>
              {node.id}
            </option>
          ))}
        </select>
      </label>
      {inspected && (
        <div className="lineage-details">
          <h3>Variant details</h3>
          <p>
            <strong>ID:</strong> {inspected.id}
          </p>
          <p>
            <strong>Generation:</strong> {inspected.generation}
          </p>
          <p>
            <strong>Recorded parents:</strong>{' '}
            {inspected.parents.length
              ? inspected.parents.map((id, index) => (
                  <span key={`${id}-${index}`}>
                    {index > 0 && ', '}
                    {id}
                    {!knownIds.has(id) && ' (not in response)'}
                  </span>
                ))
              : 'None'}
          </p>
        </div>
      )}
      {evidenceRow && (
        <div>
          <p>
            {evidenceRow.failure ? 'Rejected · reference mismatch' : evidenceRow.tests + ' checks passed'} ·
            Solver {evidenceRow.proof?.status || 'unsupported'} · Sonar candidate gate unverified
          </p>
          {evidenceRow.samples.map((s, i) => (
            <p key={i}>
              {s.us.toFixed(2)} µs · {s.peak} B
            </p>
          ))}
          <pre>{evidenceRow.diff || JSON.stringify(evidenceRow.failure)}</pre>
        </div>
      )}
    </div>
  );
}
