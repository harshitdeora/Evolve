// Project only fixed, bounded numeric fields; never return arbitrary backend text.
export function parseVerificationSummary(data) {
  const object = value => value !== null && typeof value === 'object' && !Array.isArray(value);
  const count = value => Number.isSafeInteger(value) && value >= 0 && value <= 100;
  if (!object(data) || !object(data.outcomes) || !count(data.recorded) ||
      !count(data.unrecognized) || typeof data.truncated !== 'boolean') return null;
  const { equivalent, counterexample, unsupported, timeout, unknown, unavailable } = data.outcomes;
  if (![equivalent, counterexample, unsupported, timeout, unknown, unavailable].every(count)) return null;
  if (equivalent + counterexample + unsupported + timeout + unknown + unavailable + data.unrecognized !== data.recorded) return null;
  return { recorded: data.recorded, outcomes: { equivalent, counterexample, unsupported, timeout, unknown, unavailable }, unrecognized: data.unrecognized, truncated: data.truncated };
}
