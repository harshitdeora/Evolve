// Only read-only endpoints documented by backend/README.md are used.
export const additionalViews = [
  { id: 'adversarial', label: 'Adversarial activity', icon: '⚑', description: 'Inspect adversarial testing activity', title: 'Adversarial activity unavailable', message: 'The current read-only API does not expose adversarial tests, findings, or activity. No activity can be assessed from this interface.' },
  { id: 'universes', label: 'Universes', icon: '◎', description: 'Explore parallel evolution universes', title: 'Universes unavailable', message: 'The current read-only API does not expose universes or their state. A lack of displayed universes does not mean none exist.' },
  { id: 'history', label: 'History', icon: '◴', description: 'Explore past activity', title: 'History unavailable', message: 'The current read-only API does not expose cross-run history or event details. Stored variant ancestry for a known run is available in the time machine, but is not a replay.' },
  { id: 'workloads', label: 'Workloads', icon: '▦', description: 'Review workload information', title: 'Workload details unavailable', message: 'The current read-only API does not expose workload definitions or individual jobs. The morning report can show persisted job counts for a known run; those counts do not establish successful verification.' },
  { id: 'pr-review', label: 'PR review', icon: '⑂', description: 'Review proposed changes', title: 'Pull request review unavailable', message: 'The current read-only API does not expose pull requests, diffs, or review evidence. Creating, reviewing, and merging pull requests are not available here.' },
  { id: 'repository', label: 'Repository connection', icon: '⌘', description: 'Connect a repository', title: 'Repository connection unavailable', message: 'The current read-only API does not expose repository connections or a connection operation. No repository connection status can be determined here.' },
];

export function strategyMemoryCount(data) {
  const count = data && typeof data === 'object' && !Array.isArray(data) ? data.strategy_memory_records : null;
  return Number.isSafeInteger(count) && count >= 0 ? count : null;
}

export function memorySummary(data) {
  if (!data || typeof data !== 'object' || Array.isArray(data) ||
      !data.categories || typeof data.categories !== 'object' || Array.isArray(data.categories)) return null;
  const result = {};
  for (const category of ['evolutionary', 'immune', 'strategy', 'checkpoint']) {
    const count = data.categories[category];
    if (!Number.isSafeInteger(count) || count < 0) return null;
    result[category] = count;
  }
  return result;
}

export function endpointForView(view) {
  if (view === 'command') return '';
  if (['laboratory', 'immune', 'pareto', 'time-machine'].includes(view)) return '/variants';
  if (view === 'report') return '/report';
  if (view === 'strategy') return '/strategy-memory';
  if (view === 'knowledge') return '/memory-summary';
  if (view === 'formal') return '/verification-summary';
  return null;
}
