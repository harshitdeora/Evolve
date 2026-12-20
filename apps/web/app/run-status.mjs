// Project only the fixed public fields from the read-only run endpoint.
export function parseRunStatus(data) {
  if (!data || typeof data !== 'object' || Array.isArray(data)) return null;
  if (data.status !== null && data.status !== 'created') return null;
  const timestamp = data.created_at;
  if (timestamp !== null && (typeof timestamp !== 'string' ||
      !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?\+00:00$/.test(timestamp) ||
      !Number.isFinite(Date.parse(timestamp)) ||
      new Date(timestamp).toISOString().slice(0, 19) !== timestamp.slice(0, 19))) return null;
  for (const key of ['completed_stage_count', 'event_count']) {
    if (!Number.isSafeInteger(data[key]) || data[key] < 0) return null;
  }
  return { status: data.status, createdAt: timestamp,
    stages: data.completed_stage_count, events: data.event_count };
}
