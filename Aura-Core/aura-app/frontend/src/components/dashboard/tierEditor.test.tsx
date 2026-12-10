import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, it, expect, vi, afterEach } from 'vitest';
import type { TierInfo, TierProfile, TiersResponse } from '@/types/inference';
import { dashApi, tierEditorActions, type CostReport, type LastTurn } from './lib';
import { TierEditor, EffectiveConfig, CostCard, KnobRow } from './TierEditor';
import { TiersSection } from './TiersSection';
import { KNOB_GROUPS } from './knobs';

// ---------------------------------------------------------------- a fake /system/tiers backend (same merge rules as routes/tiers.py)

function baseProfile(over: Partial<TierProfile> = {}): TierProfile {
  return {
    name: 'core', l3_reasoning: 'think', l3_stakes_threshold: 0.7, l2_post_analysis: 'on', turn_budget_seconds: 120,
    turn_budget_usd: 0.2, tools_offered_max: 6, context_budget_tokens: 10000, history_floor_exchanges: 4,
    allow_delegate: false, allow_task_graph: false, task_graph_max_nodes: 0, task_budget_usd: 0, task_budget_minutes: 0,
    consult_swift_per_turn: 3, consult_sage_per_turn: 1, afterthought: 'off', afterthought_min_stakes: 0.8,
    full_tools_max: 4, stub_tools_max: 12, autonomy_max_level: 2, ...over,
  };
}

function fakeBackend() {
  const defaults = [baseProfile({ name: 'lean', tools_offered_max: 3 }), baseProfile(), baseProfile({ name: 'titan', tools_offered_max: 10 })];
  const overrides: Array<Record<string, unknown>> = [{}, {}, {}];
  const snapshot = (): TiersResponse => ({
    active_index: 1,
    tiers: defaults.map((d, i): TierInfo => ({
      index: i, name: d.name, defaults: d, overrides: { ...overrides[i] } as Partial<TierProfile>,
      profile: { ...d, ...overrides[i] } as TierProfile,
      models: { l1: 'v/a', l2: 'v/b', l3: 'v/c', l4: 'v/d', l5: 'v/e' },
    })),
  });
  const calls: Array<{ url: string; method: string; body: unknown }> = [];
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? 'GET';
    const body = init?.body ? JSON.parse(init.body as string) : undefined;
    calls.push({ url, method, body });
    const m = /\/system\/tiers\/(\d)(\/reset)?$/.exec(url);
    if (m && method === 'POST') {
      if (m[2]) overrides[Number(m[1])] = {};
      else overrides[Number(m[1])] = { ...overrides[Number(m[1])], ...body };
    }
    return { ok: true, status: 200, json: async () => snapshot() };
  });
  return { fetchMock, calls, snapshot };
}

/** Find every element with the given type in an unrendered element tree (TierEditor has no hooks of its own). */
function findAll(node: React.ReactNode, type: unknown, out: React.ReactElement<any>[] = []): React.ReactElement<any>[] {
  if (Array.isArray(node)) { node.forEach((n) => findAll(n, type, out)); return out; }
  if (!React.isValidElement(node)) return out;
  const el = node as React.ReactElement<any>;
  if (el.type === type) out.push(el);
  findAll(el.props?.children, type, out);
  return out;
}

afterEach(() => vi.unstubAllGlobals());

describe('tier editor', () => {
  it('renders every 3.1 knob with a default tick and a per-knob reset', () => {
    const { snapshot } = fakeBackend();
    const tier = snapshot().tiers[1];
    const html = renderToStaticMarkup(
      <TierEditor tier={{ ...tier, profile: { ...tier.profile, tools_offered_max: 9 }, overrides: { tools_offered_max: 9 } }}
        selected={1} onSelect={() => {}} onSet={() => {}} onResetKnob={() => {}} onResetTier={() => {}} />);
    for (const group of KNOB_GROUPS) {
      expect(html).toContain(`data-knob-group="${group.title}"`);
      for (const k of group.knobs) {
        expect(html).toContain(`data-knob="${k.key}"`);
        expect(html).toContain(`data-knob-reset="${k.key}"`);
      }
    }
    expect(html).toContain('data-default-tick="tools_offered_max"');
    expect(html).toMatch(/data-knob="tools_offered_max" data-changed="true"/);
    expect(html).toMatch(/data-knob="full_tools_max" data-changed="false"/);
    expect(html).toContain('Reset tier (1)');
    // delegate and plan_task are Titan only (D3): disabled on Core
    expect(html).toMatch(/data-knob-input="allow_delegate"[^>]*disabled/);
  });

  it('editing a knob calls the API and the effective view shows the new value', async () => {
    const { fetchMock, calls, snapshot } = fakeBackend();
    vi.stubGlobal('fetch', fetchMock);
    let current: TiersResponse = snapshot();
    const onSnapshot = (t: TiersResponse) => { current = t; };
    const index = 1;
    const actions = () => tierEditorActions(index, current.tiers[index].defaults as unknown as Record<string, unknown>, onSnapshot);
    const editorProps = () => ({
      tier: current.tiers[index], selected: index, onSelect: () => {},
      onSet: actions().setKnob, onResetKnob: actions().resetKnob, onResetTier: actions().resetTier,
    });

    // find the knob row the real TierEditor builds and call its handler like the slider would
    const rows = findAll(TierEditor(editorProps()), KnobRow);
    const row = rows.find((r) => r.props.spec.key === 'tools_offered_max')!;
    expect(row).toBeTruthy();
    await row.props.onSet('tools_offered_max', 9);
    expect(calls[calls.length - 1]).toMatchObject({ method: 'POST', body: { tools_offered_max: 9 } });
    expect(calls[calls.length - 1].url).toMatch(/\/system\/tiers\/1$/);

    const effective = renderToStaticMarkup(<EffectiveConfig tiers={current} lastTurn={null} />);
    expect(effective).toMatch(/data-effective="tools"[\s\S]*?9 \(full 4, stub 12\)/);
    expect(effective).toMatch(/data-effective="overrides"[\s\S]*?1 knob\(s\): tools_offered_max/);
    const editor = renderToStaticMarkup(<TierEditor {...editorProps()} />);
    expect(editor).toMatch(/data-knob="tools_offered_max" data-changed="true"/);
  });

  it('per-knob reset posts the default value; reset tier uses the reset route', async () => {
    const { fetchMock, calls, snapshot } = fakeBackend();
    vi.stubGlobal('fetch', fetchMock);
    let current = snapshot();
    const onSnapshot = (t: TiersResponse) => { current = t; };
    const defaults = current.tiers[1].defaults as unknown as Record<string, unknown>;
    const actions = tierEditorActions(1, defaults, onSnapshot);

    await actions.setKnob('turn_budget_usd', 0.5);
    await actions.setKnob('tools_offered_max', 9);
    expect(current.tiers[1].profile.turn_budget_usd).toBe(0.5);

    const editor = TierEditor({ tier: current.tiers[1], selected: 1, onSelect: () => {}, onSet: actions.setKnob, onResetKnob: actions.resetKnob, onResetTier: actions.resetTier });
    const row = findAll(editor, KnobRow).find((r) => r.props.spec.key === 'turn_budget_usd')!;
    await row.props.onReset('turn_budget_usd');
    expect(calls[calls.length - 1]).toMatchObject({ method: 'POST', body: { turn_budget_usd: 0.2 } });
    expect(current.tiers[1].profile.turn_budget_usd).toBe(0.2);
    expect(current.tiers[1].profile.tools_offered_max).toBe(9);

    const resetButton = findAll(editor, 'button').find((b) => b.props['data-action'] === 'reset-tier')!;
    await resetButton.props.onClick();
    expect(calls[calls.length - 1].url).toMatch(/\/system\/tiers\/1\/reset$/);
    expect(current.tiers[1].overrides).toEqual({});
    expect(current.tiers[1].profile.tools_offered_max).toBe(6);
  });

  it('shows the error when the API rejects a value', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => ({ ok: false, status: 422, json: async () => ({}) })));
    const errors: string[] = [];
    await tierEditorActions(1, {}, () => {}, (e) => errors.push(e.message)).setKnob('tools_offered_max', 999);
    expect(errors[0]).toContain('HTTP 422');
    const { snapshot } = fakeBackend();
    const html = renderToStaticMarkup(
      <TierEditor tier={snapshot().tiers[1]} selected={1} onSelect={() => {}} onSet={() => {}} onResetKnob={() => {}} onResetTier={() => {}} error="HTTP 422" />);
    expect(html).toContain('data-field="tier-editor-error"');
  });
});

describe('effective config and cost', () => {
  const lastTurn: LastTurn = {
    turn_id: 'abc12345', started_at: '2026-12-10T10:00:00Z', duration_ms: 8200, total_cost_usd: 0.0421, cost_complete: true, tier: 'core',
    context_budget: { memory_budget: 3000, history_budget: 7000, memory_tokens: 1200, history_tokens: 5100, summary_tokens: 300, floor_messages: 8, history_messages: 14, history_messages_left_out: 6 },
    prompt_budget: { tools_dropped: 2 },
  };
  it('shows the context split and the turn actuals of the last turn', () => {
    const { snapshot } = fakeBackend();
    const html = renderToStaticMarkup(<EffectiveConfig tiers={snapshot()} lastTurn={lastTurn} />);
    expect(html).toContain('8.2 s / 120 s');
    expect(html).toContain('$0.0421 / $0.20');
    expect(html).toContain('3000 / 1200 tok');
    expect(html).toContain('7000 / 5100 tok');
    expect(html).toContain('tools_dropped 2');
  });
  it('says not available without a trace', () => {
    const { snapshot } = fakeBackend();
    const html = renderToStaticMarkup(<EffectiveConfig tiers={snapshot()} lastTurn={null} />);
    expect(html).toContain('not available');
    expect(renderToStaticMarkup(<EffectiveConfig tiers={snapshot()} lastTurn={{ ...lastTurn, context_budget: null }} />)).toContain('context split: not available');
  });
  it('renders cost by tier and layer, and not available without data', () => {
    const bucket = { turns: 3, total_usd: 0.4, incomplete_turns: 1, by_tier: { core: 0.1, titan: 0.3 }, by_layer: { L3: 0.35, L1: 0.05 } };
    const cost: CostReport = { today: bucket, week: { ...bucket, total_usd: 1.5 }, since: 'x', today_from: 'y', truncated: false };
    const html = renderToStaticMarkup(<CostCard cost={cost} />);
    expect(html).toContain('data-cost-total="today"');
    expect(html).toContain('$0.4000');
    expect(html).toContain('$1.50');
    expect(html).toContain('data-cost-row="titan"');
    expect(html).toContain('data-cost-row="L3"');
    expect(html).toContain('1 with unknown cost');
    expect(renderToStaticMarkup(<CostCard cost={null} />)).toContain('not available');
  });
  it('cost and last turn read the inspector endpoints', async () => {
    const fetchMock = vi.fn(async (url: string) => ({ ok: true, status: 200, json: async () => (url.includes('/turns') ? { turns: [{ turn_id: 't1' }] } : { today: {}, week: {} }) }));
    vi.stubGlobal('fetch', fetchMock);
    expect((await dashApi.lastTurn())?.turn_id).toBe('t1');
    expect((fetchMock.mock.calls[0] as unknown as [string])[0]).toMatch(/\/inspector\/turns\?limit=1$/);
    await dashApi.cost(new Date(2026, 11, 10, 15, 0));
    const url = (fetchMock.mock.calls[1] as unknown as [string])[0];
    expect(url).toMatch(/\/inspector\/cost\?today=.*&since=/);
    fetchMock.mockImplementationOnce(async () => ({ ok: true, status: 200, json: async () => ({ turns: [] }) }));
    expect(await dashApi.lastTurn()).toBeNull();
  });
  it('TiersSection puts the editor and the cost card in their slots', () => {
    const { snapshot } = fakeBackend();
    const html = renderToStaticMarkup(<TiersSection tiers={snapshot()} onActivate={() => {}} editor={<div id="ed" />} cost={<CostCard cost={null} />} />);
    expect(html).toContain('id="ed"');
    expect(html).not.toContain('needs cost from traces');
  });
});
