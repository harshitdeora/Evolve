'use client';

import { parseVerificationSummary } from './verification-summary.mjs';

export function VerificationSummary({ data }: { data: unknown }) {
  const summary = parseVerificationSummary(data);
  if (!summary) return <p>Verification summary is unavailable or invalid.</p>;
  const rows = [
    ['Recorded equivalent', summary.outcomes.equivalent],
    ['Recorded counterexample', summary.outcomes.counterexample],
    ['Recorded unsupported', summary.outcomes.unsupported],
    ['Recorded timeout', summary.outcomes.timeout],
    ['Recorded unknown', summary.outcomes.unknown],
    ['Recorded unavailable', summary.outcomes.unavailable],
    ['Unrecognized records', summary.unrecognized],
  ];
  return <div>
    <p>Recorded, unauthenticated and unverified checkpoint data. These counts describe reported outcomes for bounded integer expressions only; they do not establish general equivalence or eligibility.</p>
    <p>Recorded checkpoints examined: {summary.recorded} (at most the first 100 canonical verification completion checkpoints). {summary.truncated ? 'Additional checkpoints were not examined.' : 'The summary was not reported as truncated.'}</p>
    <dl>{rows.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
    <p>Unrecognized includes malformed or oversized recorded payloads. A zero count is not evidence that verification occurred or succeeded.</p>
  </div>;
}
