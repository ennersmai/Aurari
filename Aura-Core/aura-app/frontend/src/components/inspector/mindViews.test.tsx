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

import { EmotionView } from './EmotionView';
import { GoalsView } from './GoalsView';
import { DecisionsView } from './DecisionsView';
import { LearningView } from './LearningView';
import { activeDimensions, goalForest, goalProgress, nodeLevels } from './mindModel';
import {
  fetchDecisions, fetchEmotion, fetchGoals, fetchLearning, fetchTaskGraphs,
  type DecisionsView as DecisionsData, type EmotionView as EmotionData, type GoalRow,
  type LearningView as LearningData, type TaskGraphRow,
} from '../../services/inspectorService';

const emotion: EmotionData = {
  since: '2026-12-09T10:00:00+00:00', mood_enabled: true,
  states: [
    { timestamp: '2026-12-10T09:00:00+00:00', vector: { joy: 0.2, calm: 0.5, fear: 0 }, dominant: ['calm'], volatility: 0.1, mood: { valence: 0.4 } },
    { timestamp: '2026-12-10T10:00:00+00:00', vector: { joy: 0.7, calm: 0.5, fear: 0 }, dominant: ['joy'], volatility: 0.2, mood: { valence: -0.3 } },
  ],
  events: [
    { id: 'emotion_event:e1', at: '2026-12-10T09:30:00+00:00', kind: 'message', source: 'chat', ref: 'episode:abc', person_id: 'owner',
      venue: 'app', appraisal: { valence: 0.6, warmth: 0.8 }, impulses: { joy: 0.31 }, deviation_change: { joy: 0.3 },
      dominant_change: 'joy', size: 0.3, mood_bias: 0.05, capped: null, guest: false },
    { id: 'emotion_event:e2', at: '2026-12-10T09:50:00+00:00', kind: 'message', source: 'discord', ref: null, person_id: null,
      venue: 'discord', appraisal: {}, impulses: {}, deviation_change: {}, dominant_change: null, size: 0, mood_bias: null,
      capped: true, guest: true },
  ],
};

describe('emotion view', () => {
  it('draws a glowing line per moving dimension, the mood band and a marker per event', () => {
    const html = renderToStaticMarkup(<EmotionView data={emotion} />);
    expect(html).toContain('data-dim="joy"');
    expect(html).not.toContain('data-dim="fear"');
    expect((html.match(/data-mood-band/g) ?? []).length).toBe(2);
    expect(html).toContain('data-event="emotion_event:e1"');
    expect(html).toContain('data-event="emotion_event:e2"');
    expect(html).toContain('Click an event marker');
    expect(activeDimensions(emotion.states)[0]).toBe('joy');
  });

  it('a selected marker shows the cause record and the appraisal', () => {
    const html = renderToStaticMarkup(<EmotionView data={emotion} initialSelected="emotion_event:e1" />);
    expect(html).toContain('data-testid="event-cause"');
    expect(html).toContain('episode:abc');
    expect(html).toContain('warmth');
    expect(html).toMatch(/warmth<\/dt><dd[^>]*>0\.8<\/dd>/);
    expect(html).toContain('0.310');
    expect(html).toMatch(/data-event="emotion_event:e1" data-selected="true"/);
  });

  it('a guest event shows no reference and says it is withheld; empty data shows an empty state', () => {
    const guest = renderToStaticMarkup(<EmotionView data={emotion} initialSelected="emotion_event:e2" />);
    expect(guest).toContain('guest (details withheld)');
    expect(guest).toContain('none applied');
    const empty = renderToStaticMarkup(<EmotionView data={{ ...emotion, states: [], events: [] }} />);
    expect(empty).toContain('data-testid="emotion-empty"');
  });
});

const goal = (o: Partial<GoalRow> & { id: string; name: string }): GoalRow => ({
  description: 'd', status: 'active', stage: 'active', stage_changed: null, priority: 0.5, progress: 0.9, origin: 'mai_said',
  origin_link: null, parent_id: null, sub_goal_ids: [], outcome: null, owner: null, horizon: null, first_action: null,
  done_criteria: null, criteria: null, milestones: null, evidence: null, last_evidence_at: null, close_reason: null,
  abandon_reason: null, created: '2026-12-01T00:00:00+00:00', updated: '2026-12-02T00:00:00+00:00', completed: null,
  checklist: { stage: 'active', items: { outcome: true, owner: false }, missing: ['owner'], complete: false },
  criteria_met: 0, criteria_total: 0, milestones_done: 0, milestones_total: 0, ...o,
});
const goals: GoalRow[] = [
  goal({ id: 'root', name: 'Ship it', origin_link: { kind: 'mai_said', ref: 'episode:1' },
    criteria: [{ id: 'c1', name: 'tests green', kind: 'test_pass', status: 'met', evidence_ref: 'task:9' },
      { id: 'c2', name: 'docs', kind: 'file_exists', status: 'open' }],
    criteria_met: 1, criteria_total: 2, milestones: [{ name: 'draft', status: 'done', evidence_refs: ['task:9'] }],
    milestones_done: 1, milestones_total: 1 }),
  goal({ id: 'kid', name: 'Write docs', parent_id: 'root', stage: 'seed', progress: 0.9 }),
];
const node = (id: string, status: string, deps: string[] = [], report: string | null = null) => ({
  id: `task_node:${id}`, graph: 'task_graph:g1', node_id: id, kind: 'research', brief: `brief ${id}`, success_criteria: 's',
  depends_on: deps, budget_share: 0.5, status, report, artifacts: [], created_at: `2026-12-10T10:0${id.length}:00+00:00`,
  updated_at: '2026-12-10T10:05:00+00:00',
});
const graphs: TaskGraphRow[] = [{
  id: 'task_graph:g1', goal: 'research kibble', status: 'running', budget_usd: 1, budget_minutes: 30, spent_usd: 0.25,
  origin: 'autonomous', created_at: '2026-12-10T10:00:00+00:00', updated_at: '2026-12-10T10:05:00+00:00',
  nodes: [node('a', 'done'), node('b', 'running', ['a']), node('c', 'ready_to_merge', ['a'], 'PASS: tests ok'), node('d', 'failed', ['b', 'c'])],
}];

describe('goals and tasks view', () => {
  it('shows the goal tree with evidence-based progress, not the stored number', () => {
    const html = renderToStaticMarkup(<GoalsView goals={goals} graphs={graphs} />);
    expect(html).toContain('data-goal="root"');
    expect(html).toContain('data-goal="kid"');
    expect(html).toContain('1/2 criteria met');
    expect(html).toContain('no evidence recorded yet');
    expect(html).toContain('width:50%');
    expect(goalForest(goals)).toHaveLength(1);
    expect(goalForest(goals)[0].children[0].goal.id).toBe('kid');
    expect(goalProgress(goals[1]).basis).toBe('stored');
  });

  it('a selected goal shows lineage, checklist, criteria evidence and milestones', () => {
    const html = renderToStaticMarkup(<GoalsView goals={goals} graphs={[]} initialSelected="root" />);
    expect(html).toContain('data-testid="goal-lineage"');
    expect(html).toContain('mai_said: episode:1');
    expect(html).toContain('Missing: owner');
    expect(html).toContain('data-criterion="c1" data-status="met"');
    expect(html).toContain('task:9');
    expect(html).toContain('data-milestone="done"');
    expect(html).toContain('data-testid="graphs-empty"');
  });

  it('a task graph lays nodes out by dependency, marks running nodes and gate results, shows cost and origin', () => {
    const html = renderToStaticMarkup(<GoalsView goals={[]} graphs={graphs} />);
    expect(html).toContain('data-testid="goals-empty"');
    expect(html).toContain('data-node="b" data-node-status="running"');
    expect(html).toContain('data-gate="ready_to_merge"');
    expect(html).toContain('data-gate="failed"');
    expect(html).toContain('data-edge="a&gt;b"');
    expect(html).toContain('data-testid="origin-autonomous"');
    expect(html).toContain('$0.25 of $1.00');
    expect(html).toContain('width:25%');
    const levels = nodeLevels(graphs[0].nodes);
    expect([levels.get('a'), levels.get('b'), levels.get('d')]).toEqual([0, 1, 2]);
  });
});

const decisions: DecisionsData = {
  next_before: null,
  turns: [{
    turn_id: 'aaaaaaaa11', started_at: '2026-12-10T10:00:00+00:00', venue: 'app', requester_role: 'owner', route: 'task',
    tier: 'core', outcome: 'reply',
    decisions: [{ span: 'l1', intent: 'task', route: 'task' }, { span: 'tool_selection', offered: 7, stubs: 3, striatum: 'select_tools' },
      { span: 'stub_upgrade', tool: 'web_fetch' }],
    tools_used: [{ tool: 'web_search', ok: true }, { tool: 'read_file', ok: false }],
  }],
  autonomy: [{ id: 'autonomy_trace:a1', source: 'curiosity', action: 'investigate', why: 'open question about kibble', allowed: false,
    cost: {}, at: '2026-12-10T09:00:00+00:00' }],
  approvals: [{ id: 'decision:d1', kind: 'permission', action: 'write', risk: 'high', status: 'pending',
    created_at: '2026-12-10T08:00:00+00:00', decided_at: null, decided_by: null }],
};

describe('decisions view', () => {
  it('per turn: route, tier, tools offered and used, presence events; plus autonomy and approvals', () => {
    const html = renderToStaticMarkup(<DecisionsView data={decisions} />);
    expect(html).toContain('route task');
    expect(html).toContain('tier core');
    expect(html).toContain('Offered 7 tools (+3 as stubs)');
    expect(html).toContain('ranked by select_tools');
    expect(html).toMatch(/data-tool="web_search" data-ok="true"/);
    expect(html).toMatch(/data-tool="read_file" data-ok="false"/);
    expect(html).toContain('read_file failed');
    expect(html).toContain('stub upgrade: web_fetch');
    expect(html).toContain('data-autonomy="autonomy_trace:a1" data-allowed="false"');
    expect(html).toContain('open question about kibble');
    expect(html).toContain('data-approval="decision:d1"');
    expect(html).toContain('are not recorded');
  });

  it('shows empty states without inventing rows', () => {
    const html = renderToStaticMarkup(<DecisionsView data={{ turns: [], next_before: null, autonomy: [], approvals: [] }} />);
    expect(html).toContain('data-testid="decisions-empty"');
    expect(html).toContain('data-testid="autonomy-empty"');
    expect(html).toContain('data-testid="approvals-empty"');
  });
});

const learning: LearningData = {
  skills_enabled: true,
  skills: [{
    id: 'skill_doc:s1', name: 'summarise', when_to_use: 'summaries', state: 'trusted', active_version: 2, origin_speaker: 'owner',
    created_at: '2026-12-01T00:00:00+00:00', last_used_at: '2026-12-09T00:00:00+00:00', learned_at: '2026-12-01T00:00:00+00:00',
    learned_from: 'taught', attempts: 6, successes: 5, mastery: 0.75, mastery_lower: 0.5,
    versions: [
      { version: 1, source: 'taught', change_note: null, approved_at: null, rejected: false, attempts: 4, successes: 3, practice_attempts: 0, practice_successes: 0, created_at: '2026-12-01T00:00:00+00:00' },
      { version: 2, source: 'corrected', change_note: 'shorter', approved_at: null, rejected: false, attempts: 2, successes: 2, practice_attempts: 0, practice_successes: 0, created_at: '2026-12-05T00:00:00+00:00' },
    ],
    uses: [
      { version: 2, turn_id: 'bbbbbbbbcccc', task_id: null, requester_role: 'owner', outcome: 'positive', counted: true, practice: false, created_at: '2026-12-09T00:00:00+00:00' },
      { version: 1, turn_id: 'dddddddd', task_id: null, requester_role: 'owner', outcome: 'negative', counted: true, practice: false, created_at: '2026-12-02T00:00:00+00:00' },
    ],
    timeline: [{ day: '2026-12-02', positive: 0, negative: 1, success_rate: 0 }, { day: '2026-12-09', positive: 1, negative: 0, success_rate: 0.5 }],
    corrections: [{ version: 1, outcome: 'corrected', new_version: 2, corrected_at: '2026-12-05T00:00:00+00:00' }],
  }],
  confidence: {
    skills: [{ name: 'summarise', mean: 0.75, lower: 0.5, attempts: 6 }],
    insights: { count: 2, mean: 0.7, top: [{ id: 'i1', domain: 'code', type: 'PATTERN', confidence: 0.8, applications: 3, history: [{}, {}] }] },
  },
};

describe('learning view', () => {
  it('lists skills and, when selected, shows versions, success rate trend, learned time and every use', () => {
    const html = renderToStaticMarkup(<LearningView data={learning} initialSelected="skill_doc:s1" />);
    expect(html).toContain('data-skill="summarise"');
    expect(html).toContain('data-testid="skill-detail"');
    expect(html).toContain('Learned 2026-12-01 00:00 (taught)');
    expect(html).toContain('83%');
    expect(html).toMatch(/data-version="2" data-active="true"/);
    expect(html).toMatch(/data-version="1" data-active="false"/);
    expect(html).toContain('Correction of v1');
    expect(html).toContain('turn bbbbbbbb');
    expect(html).toContain('data-outcome="negative"');
    expect(html).toContain('aria-label="trend"');
  });

  it('shows the confidence the engines track', () => {
    const html = renderToStaticMarkup(<LearningView data={learning} />);
    expect(html).toContain('data-mastery="summarise"');
    expect(html).toContain('floor 50%');
    expect(html).toContain('2 active, mean confidence 70%');
    expect(html).toContain('data-insight="i1"');
    expect(html).toContain('Select a skill');
  });

  it('empty data shows an empty state with the flag hint', () => {
    const html = renderToStaticMarkup(<LearningView data={{ ...learning, skills: [], skills_enabled: false,
      confidence: { skills: [], insights: { count: 0, mean: null, top: [] } } }} />);
    expect(html).toContain('data-testid="skills-empty"');
    expect(html).toContain('AURA_SKILLS_V2_ENABLED');
    expect(html).toContain('No insights recorded');
  });
});

describe('mind view clients', () => {
  afterEach(() => vi.unstubAllGlobals());
  it('call the inspector endpoints', async () => {
    const f = vi.fn(async () => ({ ok: true, json: async () => ({}) }));
    vi.stubGlobal('fetch', f);
    await fetchEmotion(6); await fetchGoals(); await fetchTaskGraphs(); await fetchDecisions(); await fetchLearning();
    const urls = f.mock.calls.map((c) => String((c as unknown[])[0]));
    expect(urls[0]).toMatch(/\/inspector\/emotion\?hours=6$/);
    expect(urls[1]).toMatch(/\/inspector\/goals$/);
    expect(urls[2]).toMatch(/\/inspector\/task-graphs$/);
    expect(urls[3]).toMatch(/\/inspector\/decisions$/);
    expect(urls[4]).toMatch(/\/inspector\/learning$/);
  });
});
