import test from 'node:test';
import assert from 'node:assert/strict';
import { parseRunReport } from './app/run-report.mjs';

const fixture = () => ({
  counts: { completed_stages: 4, events: 5, variants: 2 },
  jobs: { total: 2, pending: 1, leased: 0, finished: 1, failed: 0, cancelled: 0, unknown: 0 },
  recorded_evidence: {
    sample_status_counts: { sampled_match: 1, baseline_mismatch: 0, candidate_mismatch: 0 },
    verification_status_counts: { equivalent: 1, counterexample: 0, unsupported: 0, timeout: 0, unknown: 0, unavailable: 0 },
    benchmark_records: 1, benchmark_baseline_container_calls: 5, benchmark_candidate_container_calls: 5,
    malformed_records: 0, scanned_records: 4, scan_truncated: false,
    interpretation: 'untrusted text not rendered',
  },
});

test('projects only fixed numeric fields and not arbitrary response text', () => {
  const data = fixture();
  data.secret = 'secret repository';
  data.recorded_evidence.sample_status_counts.private = 'secret source';
  const report = parseRunReport(data);
  assert.equal(report.evidence.sampled.sampled_match, 1);
  assert.equal(report.evidence.baselineCalls, 5);
  assert.doesNotMatch(JSON.stringify(report), /secret|untrusted text/);
});

test('accepts empty and truncated records with explicit bounds', () => {
  const data = fixture();
  data.recorded_evidence.scan_truncated = true;
  assert.equal(parseRunReport(data).evidence.truncated, true);
  data.recorded_evidence.sample_status_counts.sampled_match = 0;
  data.recorded_evidence.verification_status_counts.equivalent = 0;
  data.recorded_evidence.benchmark_records = 0;
  data.recorded_evidence.benchmark_baseline_container_calls = 0;
  data.recorded_evidence.benchmark_candidate_container_calls = 0;
  assert.equal(parseRunReport(data).evidence.benchmarkRecords, 0);
});

test('rejects malformed, inconsistent, oversized and missing data', () => {
  for (const data of [null, [], {}, { ...fixture(), counts: null }, { ...fixture(), jobs: { ...fixture().jobs, total: 99 } },
    { ...fixture(), recorded_evidence: { ...fixture().recorded_evidence, scanned_records: 10001 } },
    { ...fixture(), recorded_evidence: { ...fixture().recorded_evidence, scanned_records: 1 } },
    { ...fixture(), recorded_evidence: { ...fixture().recorded_evidence, benchmark_candidate_container_calls: 6 } },
    { ...fixture(), recorded_evidence: { ...fixture().recorded_evidence, benchmark_baseline_container_calls: -1 } },
    { ...fixture(), recorded_evidence: { ...fixture().recorded_evidence, scan_truncated: 'no' } },
    { ...fixture(), recorded_evidence: { ...fixture().recorded_evidence, verification_status_counts: {} } }]) {
    assert.equal(parseRunReport(data), null);
  }
});
