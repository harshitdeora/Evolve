// Project only bounded numeric fields; never render arbitrary database or API text.
export function parseRunReport(data) {
  const object = value => value !== null && typeof value === 'object' && !Array.isArray(value);
  const integer = (value, limit = Number.MAX_SAFE_INTEGER) => Number.isSafeInteger(value) && value >= 0 && value <= limit;
  if (!object(data) || !object(data.counts) || !object(data.jobs) || !object(data.recorded_evidence)) return null;
  const { completed_stages, events, variants } = data.counts;
  const { total, pending, leased, finished, failed, cancelled, unknown } = data.jobs;
  if (![completed_stages, events, variants, total, pending, leased, finished, failed, cancelled, unknown].every(v => integer(v))) return null;
  if (pending + leased + finished + failed + cancelled + unknown !== total) return null;
  const e = data.recorded_evidence;
  const samples = ['sampled_match', 'baseline_mismatch', 'candidate_mismatch'];
  const verification = ['equivalent', 'counterexample', 'unsupported', 'timeout', 'unknown', 'unavailable'];
  if (!object(e.sample_status_counts) || !object(e.verification_status_counts) || typeof e.scan_truncated !== 'boolean') return null;
  if (!integer(e.scanned_records, 10000) || !integer(e.malformed_records, 10000) || !integer(e.benchmark_records, 10000) ||
      !integer(e.benchmark_baseline_container_calls, 1000000) || !integer(e.benchmark_candidate_container_calls, 1000000)) return null;
  if (![...samples.map(k => e.sample_status_counts[k]), ...verification.map(k => e.verification_status_counts[k])].every(v => integer(v, 10000))) return null;
  const sampled = Object.fromEntries(samples.map(k => [k, e.sample_status_counts[k]]));
  const verified = Object.fromEntries(verification.map(k => [k, e.verification_status_counts[k]]));
  if ([...Object.values(sampled), ...Object.values(verified), e.benchmark_records, e.malformed_records].reduce((a, b) => a + b, 0) > e.scanned_records) return null;
  if (e.benchmark_baseline_container_calls !== e.benchmark_candidate_container_calls ||
      e.benchmark_baseline_container_calls < 5 * e.benchmark_records ||
      e.benchmark_baseline_container_calls > 100 * e.benchmark_records) return null;
  return { counts: { completed_stages, events, variants }, jobs: { total, pending, leased, finished, failed, cancelled, unknown },
    evidence: { sampled, verified, benchmarkRecords: e.benchmark_records, baselineCalls: e.benchmark_baseline_container_calls,
      candidateCalls: e.benchmark_candidate_container_calls, malformed: e.malformed_records,
      scanned: e.scanned_records, truncated: e.scan_truncated } };
}
