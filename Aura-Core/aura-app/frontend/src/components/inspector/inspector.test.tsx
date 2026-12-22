import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, it, expect, vi, afterEach } from 'vitest';

vi.mock('framer-motion', async () => {
  const R = await import('react');
  const strip = (tag: string) => (props: any) => {
    const { initial, animate, transition, ...rest } = props;
    return R.createElement(tag, rest);
  };
  return { useReducedMotion: () => true, motion: { section: strip('section'), div: strip('div') } };
});

import { TurnWaterfall } from './TurnWaterfall';
import { TokenBar } from './TokenBar';
import { TurnDetailView, TurnList } from './TurnViews';
import { fetchTurns, type TurnDetail } from '../../services/inspectorService';

const span = (over: { name: string; start_ms: number } & Record<string, unknown>) => ({
  parent: null, duration_ms: 10, model: null, tokens_in: null, tokens_out: null,
  tokens_estimated: null, cost_usd: null, attrs: {}, kind: 'stage', ...over,
});

const turn = {
  turn_id: 'abcdef0123456789', started_at: '2026-12-10T10:00:00+00:00', finished_at: null,
  duration_ms: 1000, outcome: 'ok', stream: false, venue: 'app', requester_role: 'owner',
  route: 'l3', tier: null,
  prompt_blocks: { identity: 300, memories: 200, history: 400, user_message: 100 },
  prompt_tokens: 1000, user_message_share: 0.1, span_count: 4, spans_dropped: 0,
  total_cost_usd: 0.0123, cost_complete: true, tokens_cached: 512, prompt_budget: null,
  context_budget: { memory_budget: 900, history_budget: 1200, history_messages: 6, history_messages_left_out: 2 },
  striatum: null, consult: [],
  spans: [
    span({ name: 'recall', start_ms: 0, duration_ms: 100 }),
    span({ name: 'appraisal', kind: 'llm', start_ms: 50, duration_ms: 300, model: 'm', tokens_in: 10, tokens_out: 5, cost_usd: 0.001 }),
    span({ name: 'tool', kind: 'tool', start_ms: 400, duration_ms: 200 }),
    span({ name: 'post.experience', kind: 'post', start_ms: 900, duration_ms: 100 }),
  ],
} as TurnDetail;

describe('inspector render', () => {
  it('waterfall draws a bar per span coloured by subsystem', () => {
    const html = renderToStaticMarkup(<TurnWaterfall spans={turn.spans} durationMs={turn.duration_ms} />);
    expect((html.match(/data-bar/g) ?? []).length).toBe(4);
    expect(html).toContain('data-span="recall"');
    expect(html).toMatch(/data-span="appraisal" data-accent="emotion"/);
    expect(html).toMatch(/data-span="tool" data-accent="tools"/);
    expect(html).toMatch(/data-span="post.experience" data-accent="learning"/);
    expect(html).toContain('left:40%');
  });

  it('token bar shows the user share headline, cached tokens and context budget', () => {
    const html = renderToStaticMarkup(
      <TokenBar blocks={turn.prompt_blocks} userMessageShare={0.1} tokensCached={512} contextBudget={turn.context_budget} />);
    expect(html).toContain('10.0%');
    expect(html).toContain('data-block="user_message"');
    expect(html).toContain('width:40%');
    expect(html).toContain('512');
    expect(html).toContain('Memory budget');
    expect(html).toContain('1,200');
  });

  it('token bar omits cached and budget when absent', () => {
    const html = renderToStaticMarkup(<TokenBar blocks={null} />);
    expect(html).not.toContain('data-testid="cached"');
    expect(html).not.toContain('context-budget');
    expect(html).toContain('No prompt blocks');
  });

  it('detail view and list render the fixture turn', () => {
    const html = renderToStaticMarkup(
      <><TurnList turns={[turn]} selected={turn.turn_id} onSelect={() => {}} /><TurnDetailView turn={turn} /></>);
    expect(html).toContain('data-turn="abcdef0123456789"');
    expect(html).toContain('Where the tokens went');
    expect(html).toContain('1.00 s total');
  });
});

describe('pagination', () => {
  afterEach(() => vi.unstubAllGlobals());
  it('sends limit and the before cursor', async () => {
    const f = vi.fn(async () => ({ ok: true, json: async () => ({ turns: [], count: 0, limit: 25, next_before: null }) }));
    vi.stubGlobal('fetch', f);
    await fetchTurns({ limit: 25 });
    await fetchTurns({ limit: 25, before: '2026-12-10T10:00:00+00:00' });
    const urls = f.mock.calls.map((c) => String((c as unknown[])[0]));
    expect(urls[0]).toMatch(/\/inspector\/turns\?limit=25$/);
    expect(urls[1]).toContain('before=2026-12-10T10%3A00%3A00%2B00%3A00');
  });
  it('throws on an error status', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => ({ ok: false, status: 503 })));
    await expect(fetchTurns()).rejects.toThrow('503');
  });
});
