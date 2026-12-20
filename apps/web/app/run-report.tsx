'use client';

import { parseRunReport } from './run-report.mjs';

export function RunReport({ data }: { data: unknown }) {
  const report = parseRunReport(data);
  if (!report) return <p>Run report is unavailable or invalid.</p>;
  const { counts, jobs, evidence } = report;
  const rows: [string, number][] = [
    ['Completed stages', counts.completed_stages], ['Events', counts.events], ['Recorded variants', counts.variants],
    ['Pending jobs', jobs.pending], ['Leased jobs', jobs.leased], ['Finished jobs', jobs.finished],
    ['Failed jobs', jobs.failed], ['Cancelled jobs', jobs.cancelled], ['Unknown job statuses', jobs.unknown],
    ['Sampled matches', evidence.sampled.sampled_match], ['Baseline mismatches', evidence.sampled.baseline_mismatch],
    ['Candidate mismatches', evidence.sampled.candidate_mismatch], ['Recorded bounded-expression equivalents', evidence.verified.equivalent],
    ['Recorded counterexamples', evidence.verified.counterexample], ['Unsupported expression checks', evidence.verified.unsupported],
    ['Timed-out expression checks', evidence.verified.timeout], ['Unknown expression checks', evidence.verified.unknown],
    ['Unavailable expression checks', evidence.verified.unavailable], ['Benchmark records', evidence.benchmarkRecords],
    ['Baseline measured container calls', evidence.baselineCalls], ['Candidate measured container calls', evidence.candidateCalls],
    ['Malformed evidence records', evidence.malformed], ['Stage records examined', evidence.scanned],
  ];
  return <div>
    <p>These are recorded, unauthenticated and unverified data. Sampled matches and bounded-expression outcomes do not establish general correctness, eligibility or an improvement. Benchmark counts exclude warmups and include complete container calls, not isolated function timings.</p>
    {evidence.truncated && <p>Evidence scanning was truncated; additional records were not examined.</p>}
    <dl>{rows.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
    <p>Job counts are a current snapshot; finished does not imply successful validation. No verified benchmark or equivalence result is available here.</p>
  </div>;
}
