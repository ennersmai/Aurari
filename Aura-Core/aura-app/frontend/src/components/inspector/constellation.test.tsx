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

import { ConstellationView, NodePanel, layoutGraph } from './Constellation';
import { visibleGraph, isSuperseded, NODE_TYPES } from './constellationModel';
import { fetchGraph, type MemoryGraph, type GraphNode } from '../../services/inspectorService';

const NOW = Date.parse('2026-12-10T12:00:00Z');
const gn = (o: Partial<GraphNode> & { id: string; type: GraphNode['type'] }): GraphNode => ({ label: o.id, ...o });
const graph: MemoryGraph = {
  focus: ['entity:pixel'], depth: 2, cap: 400, truncated: false,
  nodes: [
    gn({ id: 'entity:pixel', type: 'entity', label: 'Pixel', entity_type: 'other', recorded_at: '2026-01-01T00:00:00Z' }),
    gn({ id: 'fact:f1', type: 'fact', label: 'Pixel eats kibble', content: 'Pixel eats kibble', provenance: 'observed',
      visibility: 'owner', confidence: 0.9, salience: 0.8, pinned: true, use_count: 3,
      last_used_at: '2026-12-09T12:00:00Z', recorded_at: '2026-06-01T00:00:00Z' }),
    gn({ id: 'fact:old', type: 'fact', label: 'Pixel eats fish', content: 'Pixel eats fish', visibility: 'owner',
      valid_to: '2026-06-01T00:00:00Z', recorded_at: '2026-02-01T00:00:00Z' }),
    gn({ id: 'fact:bad', type: 'fact', label: 'Pixel hates kibble', recorded_at: '2026-07-01T00:00:00Z' }),
    gn({ id: 'episode:e1', type: 'episode', label: 'ep', content: 'Pixel eats kibble', recorded_at: '2026-06-01T00:00:00Z' }),
    gn({ id: 'theme:t1', type: 'theme', label: 'Pets', recorded_at: '2026-08-01T00:00:00Z' }),
  ],
  edges: [
    { source: 'fact:f1', target: 'entity:pixel', type: 'about' },
    { source: 'fact:old', target: 'entity:pixel', type: 'about' },
    { source: 'fact:f1', target: 'fact:old', type: 'supersedes' },
    { source: 'fact:bad', target: 'fact:f1', type: 'contradicts' },
    { source: 'fact:f1', target: 'episode:e1', type: 'derived_from' },
    { source: 'fact:f1', target: 'theme:t1', type: 'member_of' },
  ],
};

describe('constellation render', () => {
  afterEach(() => vi.unstubAllGlobals());
  const all = { types: new Set(NODE_TYPES), asOf: null };

  it('draws entities, facts, episodes, theme halo, and styles superseded, contradiction and recent', () => {
    const v = visibleGraph(graph, all);
    const html = renderToStaticMarkup(
      <ConstellationView nodes={v.nodes} edges={v.edges} asOf={null} now={NOW} selectedId="fact:f1" />);
    expect((html.match(/data-node=/g) ?? []).length).toBe(6);
    expect(html).toMatch(/data-node="entity:pixel" data-type="entity"/);
    expect(html).toMatch(/data-node="fact:old"[^>]*data-superseded="true"/);
    expect(html).not.toMatch(/data-node="fact:bad"[^>]*data-superseded/);
    expect(html).toMatch(/data-node="fact:f1"[^>]*data-recent="true"/);
    expect(html).toMatch(/data-node="fact:f1"[^>]*data-selected="true"/);
    expect(html).toMatch(/data-edge="contradicts"[^>]*stroke="#ff4d5e"/);
    expect(html).toMatch(/data-edge="supersedes"[^>]*stroke-dasharray="3 3"/);
    expect(html).toContain('data-halo="theme:t1"');
    expect(html).toContain('stroke-dasharray="2 2"');
    expect(html).toContain('>Pixel<');
  });

  it('type filter and as-of date remove nodes and their edges', () => {
    const noEpisode = visibleGraph(graph, { types: new Set(['entity', 'fact'] as const), asOf: null });
    expect(noEpisode.nodes.map((n) => n.id)).not.toContain('episode:e1');
    expect(noEpisode.edges.find((e) => e.type === 'derived_from')).toBeUndefined();
    const early = visibleGraph(graph, { types: new Set(NODE_TYPES), asOf: Date.parse('2026-03-01T00:00:00Z') });
    expect(early.nodes.map((n) => n.id).sort()).toEqual(['entity:pixel', 'fact:old']);
    expect(isSuperseded(graph.nodes[2], Date.parse('2026-03-01T00:00:00Z'))).toBe(false);
    expect(isSuperseded(graph.nodes[2], null)).toBe(true);
  });

  it('layout keeps every node inside the canvas and sizes entities by degree', () => {
    const v = visibleGraph(graph, all);
    const placed = layoutGraph(v.nodes, v.edges);
    expect(placed.size).toBe(6);
    for (const p of placed.values()) { expect(p.x).toBeGreaterThan(0); expect(p.y).toBeLessThan(560); }
    expect(placed.get('entity:pixel')!.r).toBeGreaterThan(placed.get('fact:old')!.r);
  });

  it('panel shows content, provenance, visibility, history and the three actions', () => {
    const html = renderToStaticMarkup(<NodePanel node={graph.nodes[1]} graph={graph} />);
    expect(html).toContain('Pixel eats kibble');
    expect(html).toContain('observed');
    expect(html).toContain('owner');
    expect(html).toContain('Replaced: Pixel eats fish');
    expect(html).toContain('Contradicts: Pixel hates kibble');
    expect(html).toContain('>Unpin<');
    expect(html).toContain('>Correct<');
    expect(html).toContain('>Forget<');
  });

  it('forget asks to confirm, correct shows an editor, entities have no fact actions', () => {
    const f = renderToStaticMarkup(<NodePanel node={graph.nodes[1]} graph={graph} mode="confirm-forget" />);
    expect(f).toContain('data-confirm');
    expect(f).toContain('Yes, forget it');
    expect(f).not.toContain('data-actions');
    const c = renderToStaticMarkup(<NodePanel node={graph.nodes[1]} graph={graph} mode="correct" draft="Pixel eats salmon" />);
    expect(c).toContain('Pixel eats salmon');
    expect(c).toContain('Save correction');
    const e = renderToStaticMarkup(<NodePanel node={graph.nodes[0]} graph={graph} />);
    expect(e).not.toContain('data-actions');
  });

  it('fetchGraph sends focus, depth and types', async () => {
    const f = vi.fn(async () => ({ ok: true, json: async () => graph }));
    vi.stubGlobal('fetch', f);
    await fetchGraph({ focus: 'Pixel', depth: 3, types: ['entity', 'fact'] });
    expect((f.mock.calls[0] as unknown[])[0]).toMatch(/\/inspector\/graph\?focus=Pixel&depth=3&types=entity%2Cfact$/);
  });
});
