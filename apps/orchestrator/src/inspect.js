import { createOrchestrator } from './index.js';

// This is a bounded data contract, not authentication or verification of evidence.
export function validateEvidence(input) {
  const plain = (value) => value && (Object.getPrototypeOf(value) === Object.prototype || Object.getPrototypeOf(value) === null);
  if (!plain(input) ||
      Object.keys(input).length !== 1 || !Array.isArray(input.evidence) ||
      input.evidence.length < 1 || input.evidence.length > 100) {
    throw new Error('Expected an object containing 1 to 100 evidence items');
  }
  const ids = new Set();
  for (const item of input.evidence) {
    if (!plain(item) ||
        Object.keys(item).length !== 3 || typeof item.id !== 'string' ||
        !/^[A-Za-z0-9_-]{1,64}$/.test(item.id) || ids.has(item.id) ||
        typeof item.claim !== 'string' || !item.claim.trim() || item.claim.length > 500 ||
        typeof item.observed !== 'boolean') {
      throw new Error('Invalid evidence item: require unique id, nonempty claim and boolean observed');
    }
    ids.add(item.id);
  }
}

// Tools are deterministic and have no filesystem, network, process or model access.
export function createInspectWorkflow(omega) {
  const schema = { type: 'object', additionalProperties: true };
  const scout = omega.tool({ name: 'evolve_scout', description: 'Inspect caller-provided evidence only', inputSchema: schema,
    execute({ evidence }) {
      validateEvidence({ evidence });
      return { evidence: evidence.map(({ id, claim, observed }) => ({ id, claim, observed })) };
    } });
  const judge = omega.tool({ name: 'evolve_judge', description: 'Summarize supplied observation flags, without verifying them', inputSchema: schema,
    execute({ content }) {
      validateEvidence(content);
      const total = content.evidence.length;
      const observed = content.evidence.filter((item) => item.observed).length;
      return { evidence: content.evidence, total, observed, allObserved: observed === total };
    } });
  const reporter = omega.tool({ name: 'evolve_reporter', description: 'Report the supplied observation summary', inputSchema: schema,
    execute({ content }) {
      validateEvidence({ evidence: content.evidence });
      const total = content.evidence.length;
      const observed = content.evidence.filter((item) => item.observed).length;
      if (content.total !== total || content.observed !== observed || content.allObserved !== (observed === total)) {
        throw new Error('Inconsistent judge summary');
      }
      return { evidence: content.evidence, total, observed, allObserved: content.allObserved,
        limitation: 'Caller-provided observations are not independently verified; this is not an optimization result.' };
    } });
  return omega.defineWorkflow({ id: 'evolve-inspect-v1', name: 'EVOLVE inspect-only evidence workflow', version: '1',
    steps: [omega.inputStep(), omega.toolStep('scout', scout), omega.toolStep('judge', judge),
      omega.toolStep('reporter', reporter), omega.outputStep('final')] });
}

export function createInspectOrchestrator({ omega, store } = {}) {
  if (!omega || !store) throw new Error('Omega SDK and durable checkpoint store are required');
  const app = createOrchestrator({ omega, store, workflow: createInspectWorkflow(omega) });
  return {
    status: app.status,
    start(input, runId) { validateEvidence(input); return app.start(input, runId); },
    resume: app.resume
  };
}
