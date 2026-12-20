'use client';

import { parseRunStatus } from './run-status.mjs';

export function RunStatus({ data }: { data: unknown }) {
  const run = parseRunStatus(data);
  if (!run) return <p>Run status is unavailable or invalid.</p>;
  return <div>
    <p>These are persisted run metadata and activity counts, not evidence of successful validation or a running autonomous process.</p>
    <dl>
      <div><dt>Recorded status</dt><dd>{run.status ?? 'Unknown'}</dd></div>
      <div><dt>Created (UTC)</dt><dd>{run.createdAt ?? 'Unavailable'}</dd></div>
      <div><dt>Completed stage records</dt><dd>{run.stages}</dd></div>
      <div><dt>Event records</dt><dd>{run.events}</dd></div>
    </dl>
  </div>;
}
