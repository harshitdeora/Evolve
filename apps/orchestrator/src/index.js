import { randomUUID } from 'node:crypto';

// Configuration must supply a real defineWorkflow result and durable checkpoint store.
// No execution is attempted when the EVOLVE workflow and its safe tools are absent.
export function createOrchestrator({ workflow, store, omega } = {}) {
  const configured = Boolean(workflow?.workflow && Array.isArray(workflow.tools) && store && omega);
  function requireConfiguration() {
    if (!configured) throw new Error('Orchestrator unconfigured: provide an Omega workflow, its tools, a durable checkpoint store, and the Omega SDK');
  }
  function onEvent(runId) {
    return async (event) => {
      if (event.kind === 'workflow.checkpointed') {
        if (!event.checkpoint) throw new Error('Omega checkpoint event has no checkpoint');
        await store.put(runId, event.checkpoint);
      }
    };
  }
  return {
    status: () => ({ configured }),
    async start(input, runId = randomUUID()) {
      requireConfiguration();
      if (typeof runId !== 'string' || !runId.trim()) throw new Error('runId is required');
      store.create(runId, input);
      const app = omega.createOmega();
      const result = await app.runWorkflow(workflow, input, { onEvent: onEvent(runId) });
      return { runId, result };
    },
    async resume(runId) {
      requireConfiguration();
      const input = store.input(runId);
      const checkpoint = store.latest(runId);
      if (!checkpoint) throw new Error(`No checkpoint available for run: ${runId}`);
      if (checkpoint.phase === 'finished') throw new Error('A finished run cannot be resumed');
      const app = omega.createOmega({ tools: workflow.tools, agents: workflow.agents ?? [] });
      const runner = new omega.AgentWorkflowRunner({ runtime: app.runtime, onEvent: onEvent(runId) });
      const result = await runner.resume(workflow.workflow, { input }, { checkpoint });
      return { runId, result };
    }
  };
}

// Explicit dynamic loading keeps inspection of an unconfigured installation possible.
export async function loadOmega() {
  return import('@future-agi/omega-core');
}
