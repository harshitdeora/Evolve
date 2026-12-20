import test from 'node:test';
import assert from 'node:assert/strict';
import { additionalViews, endpointForView, memorySummary, strategyMemoryCount } from './app/workspace-views.mjs';

test('requested views clearly explain unavailable data and operations', () => {
  assert.deepEqual(additionalViews.map(view => view.id), ['adversarial', 'universes', 'history', 'workloads', 'pr-review', 'repository']);
  for (const view of additionalViews) {
    assert.match(view.title, /unavailable/i);
    assert.match(view.message, /API/i);
    assert.equal(endpointForView(view.id), null);
  }
});

test('strategy memory accepts only safe nonnegative counts', () => {
  assert.equal(strategyMemoryCount({strategy_memory_records: 0}), 0);
  assert.equal(strategyMemoryCount({strategy_memory_records: 7, payload: 'secret'}), 7);
  for (const data of [null, [], {}, {strategy_memory_records: -1}, {strategy_memory_records: 1.5}, {strategy_memory_records: '3'}, {strategy_memory_records: Number.MAX_SAFE_INTEGER + 1}]) {
    assert.equal(strategyMemoryCount(data), null);
  }
});

test('memory summary projects only four safe category counts', () => {
  const categories = {evolutionary: 1, immune: 2, strategy: 3, checkpoint: 0};
  assert.deepEqual(memorySummary({categories: {...categories, secret: 'hidden'}, secret: 'hidden'}), categories);
  for (const bad of [null, [], {}, {categories: []}, {categories: {...categories, immune: -1}},
    {categories: {...categories, checkpoint: true}}, {categories: {...categories, strategy: 1.5}},
    {categories: {...categories, evolutionary: Number.MAX_SAFE_INTEGER + 1}}]) {
    assert.equal(memorySummary(bad), null);
  }
});

test('only documented run read endpoints are mapped', () => {
  assert.equal(endpointForView('command'), '');
  for (const view of ['laboratory', 'immune', 'pareto', 'time-machine']) assert.equal(endpointForView(view), '/variants');
  assert.equal(endpointForView('report'), '/report');
  assert.equal(endpointForView('strategy'), '/strategy-memory');
  assert.equal(endpointForView('formal'), '/verification-summary');
  assert.equal(endpointForView('knowledge'), '/memory-summary');
  for (const view of ['configure', 'overview', 'unknown']) assert.equal(endpointForView(view), null);
});
