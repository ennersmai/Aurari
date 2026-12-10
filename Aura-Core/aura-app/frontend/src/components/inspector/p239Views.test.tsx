import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, it, expect, vi } from 'vitest';

vi.mock('framer-motion', async () => {
  const R = await import('react');
  const strip = (tag: string) => (props: any) => {
    const { initial, animate, transition, ...rest } = props;
    return R.createElement(tag, rest);
  };
  return { useReducedMotion: () => true, motion: { section: strip('section'), div: strip('div') } };
});

import { CreativityView, lensSeries, deadIdeas } from './CreativityView';
import { StriatumView, dailySeries } from './StriatumView';
import { ConfidenceView } from './ConfidenceView';
import { LibraryView, cardSize, timelinePoints } from './LibraryView';
import type {
  ConfidenceView as ConfidenceData, CreativityView as CreativityData, LibraryView as LibraryData,
  StriatumView as StriatumData,
} from '../../services/inspectorService';

const idea = (id: string, extra: object = {}) => ({ id, text: `text ${id}`, model: 'm1', lens: 'inversion', survived: null,
  duplicate_of: null, overlaps_seed: null, ...extra });
const creativity: CreativityData = {
  runs: [{
    id: 'creative_run:r1', question: 'name my cafe', created_at: '2026-12-09T10:00:00+00:00', finalized_at: '2026-12-09T10:05:00+00:00',
    final_count: 1, novelty: 1,
    seeds: [idea('creative_idea:s1', { model: null, lens: null })],
    candidates: [idea('creative_idea:c1', { survived: true }), idea('creative_idea:c2', { survived: false, model: 'm2', lens: 'analogy' })],
    finals: [{ ...idea('creative_idea:f1', { model: null, lens: null }), sources: [{ id: 'creative_idea:c1', role: 'candidate', model: 'm1', lens: 'inversion' }] }],
  }],
  novelty: [{ run: 'creative_run:r1', at: null, novelty: 1 }, { run: 'creative_run:r0', at: null, novelty: 0.5 }],
  lens_yield: [{ model: 'm1', lens: 'inversion', offered: 4, survived: 1, rate: 0.25 }],
  yield_by_day: [{ day: '2026-12-08', lens: 'inversion', offered: 2, survived: 1 }, { day: '2026-12-09', lens: 'inversion', offered: 2, survived: 0 }],
};

describe('creativity view', () => {
  it('shows the final as a bright node with labelled branches, dim dead candidates, lens yield and novelty', () => {
    const html = renderToStaticMarkup(<CreativityView data={creativity} />);
    expect(html).toContain('data-final="creative_idea:f1"');
    expect(html).toMatch(/data-branch="creative_idea:c1"[^>]*>m1 \/ inversion/);
    expect(html).toContain('data-dead="creative_idea:c2"');
    expect(html).not.toContain('data-dead="creative_idea:c1"');
    expect(html).toContain('m1 / inversion: 1 of 4 survived (25%)');
    expect(html).toContain('data-lens-trend="inversion"');
    expect(html).toContain('100%, 50%');
    expect(deadIdeas(creativity.runs[0]).map((d) => d.id)).toEqual(['creative_idea:c2']);
    expect(lensSeries(creativity.yield_by_day).get('inversion')).toEqual([0.5, 0]);
  });
  it('empty data shows an empty state', () => {
    const html = renderToStaticMarkup(<CreativityView data={{ runs: [], novelty: [], lens_yield: [], yield_by_day: [] }} />);
    expect(html).toContain('data-testid="creativity-empty"');
  });
});

const side = (hit: number | null, waste: number | null) => ({ turns: 2, called: 2, hit_rate: hit, miss_rate: hit == null ? null : 1 - hit,
  waste_per_turn: waste, tokens_per_turn: 100 });
const striatum: StriatumData = {
  mode: 'shadow', words_shown: false,
  turns: [{
    turn_id: 'aa11bb22', started_at: '2026-12-10T09:00:00+00:00', mode: 'shadow', source: 'selector', fallback: null, levels_from: 'striatum',
    features: { count: 9, top: [] },
    channels: [
      { name: 'web_search', p: 0.9, std: 0.05, level: 'full', called: true,
        top_features: [{ name: 'w:#1a2b', contribution: 0.8 }, { name: 'route:chat', contribution: -0.2 }] },
      { name: 'read_file', p: 0.3, std: 0.2, level: 'stub', called: false, top_features: [] },
      { name: 'shell', p: 0.01, std: 0.01, level: 'absent', called: false, top_features: [] },
    ],
  }],
  daily: [
    { day: '2026-12-09', turns: 2, striatum_offered: 0, fallbacks: {}, sides: { selector: side(0.5, 200), striatum: side(0.8, 150) } },
    { day: '2026-12-10', turns: 3, striatum_offered: 0, fallbacks: {}, sides: { selector: side(0.6, 180), striatum: side(1, 90) } },
  ],
};

describe('striatum view', () => {
  it('marks full, stub and absent channels and keeps hashed words hashed', () => {
    const html = renderToStaticMarkup(<StriatumView data={striatum} />);
    expect(html).toMatch(/data-channel="web_search" data-level="full" data-called="true"/);
    expect(html).toContain('data-channel="read_file" data-level="stub"');
    expect(html).toContain('data-channel="shell" data-level="absent"');
    expect(html).toContain('Word features stay hashed');
    expect(html).toContain('data-metric="Hit rate"');
    expect(dailySeries(striatum.daily, 'hit_rate')).toEqual([0.8, 1]);
  });
  it('a selected channel lists its top features with signs', () => {
    const html = renderToStaticMarkup(<StriatumView data={striatum} initialChannel="web_search" />);
    expect(html).toMatch(/data-feature="w:#1a2b" data-sign="\+"[^>]*>\+0\.800 w:#1a2b/);
    expect(html).toMatch(/data-feature="route:chat" data-sign="-"[^>]*>-0\.200 route:chat/);
  });
  it('empty data shows an empty state', () => {
    const html = renderToStaticMarkup(<StriatumView data={{ mode: 'off', turns: [], daily: [], words_shown: false }} />);
    expect(html).toContain('data-testid="striatum-empty"');
    expect(html).toContain('data-testid="daily-empty"');
  });
});

const confidence: ConfidenceData = {
  skills: [{ name: 'git-flow', mean: 0.85, lower: 0.6, attempts: 10 }],
  insights: { count: 1, mean: 0.7, top: [{ id: 'i1', domain: 'work', type: 'habit', confidence: 0.7, applications: 3 }] },
  afterthought: { enabled: true, days: 30, runs: 4, outcomes: { 'posted correction': 1, not_material: 3 }, corrected: 1,
    correction_rate: 0.25, by_day: [{ day: '2026-12-09', runs: 2, corrected: 1 }, { day: '2026-12-10', runs: 2, corrected: 0 }] },
  calibration_recorded: false,
};

describe('confidence view', () => {
  it('shows the afterthought correction rate, engine confidence and says calibration is not recorded', () => {
    const html = renderToStaticMarkup(<ConfidenceView data={confidence} />);
    expect(html).toContain('1 of 4 reviews (25%)');
    expect(html).toContain('data-outcome="not_material"');
    expect(html).toContain('git-flow: 85% (floor 60%, 10 uses)');
    expect(html).toContain('data-testid="no-calibration"');
  });
  it('empty afterthought data says so', () => {
    const html = renderToStaticMarkup(<ConfidenceView data={{ ...confidence, skills: [], insights: { count: 0, mean: null, top: [] },
      afterthought: { ...confidence.afterthought, runs: 0, outcomes: {}, corrected: 0, correction_rate: null, by_day: [] } }} />);
    expect(html).toContain('data-testid="afterthought-empty"');
    expect(html).toContain('No skills.');
  });
});

const library: LibraryData = {
  count: 2,
  cards: [
    { id: 'concept_card:c1', title: 'Rust ownership', domains: ['rust'], confidence: 0.8, applied_count: 9,
      learned_at: '2026-11-01T10:00:00+00:00', review_by: '2026-12-01T10:00:00+00:00', last_applied_at: '2026-12-05T10:00:00+00:00', stale: true, days_overdue: 9 },
    { id: 'concept_card:c2', title: 'Tea', domains: ['rust'], confidence: null, applied_count: 0,
      learned_at: '2026-12-01T10:00:00+00:00', review_by: null, last_applied_at: null, stale: false, days_overdue: 0 },
  ],
  domains: [{ domain: 'rust', cards: ['concept_card:c1', 'concept_card:c2'] }],
};

describe('library view', () => {
  it('sizes cards by applied_count and rings stale ones', () => {
    const html = renderToStaticMarkup(<LibraryView data={library} />);
    expect(html).toMatch(/data-card="concept_card:c1" data-applied="9" data-stale="true"/);
    expect(html).toMatch(/data-card="concept_card:c2" data-applied="0" data-stale="false"/);
    expect(html).toContain('font-size:30px');
    expect(html).toContain('font-size:12px');
    expect(cardSize(9, 9)).toBe(30);
    expect(cardSize(0, 0)).toBe(12);
  });
  it('a selected card shows learned and applied dates', () => {
    const html = renderToStaticMarkup(<LibraryView data={library} initialSelected="concept_card:c1" />);
    expect(html).toContain('data-testid="card-timeline"');
    expect(html).toContain('review overdue by 9 days');
    expect(html).toMatch(/data-date="learned"[^>]*>learned: 2026-11-01 10:00/);
    expect(html).toMatch(/data-date="applied"[^>]*>last applied: 2026-12-05 10:00/);
    expect(timelinePoints(library.cards[0]).map((p) => p.key)).toEqual(['learned', 'applied', 'review']);
    const never = renderToStaticMarkup(<LibraryView data={library} initialSelected="concept_card:c2" />);
    expect(never).toContain('Not applied since it was learned.');
  });
  it('empty data shows an empty state', () => {
    expect(renderToStaticMarkup(<LibraryView data={{ cards: [], count: 0, domains: [] }} />)).toContain('data-testid="library-empty"');
  });
});
