import React from 'react';
import fs from 'node:fs';
import path from 'node:path';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, it, expect, vi, afterEach } from 'vitest';
import { SettingsProvider } from '@/contexts/SettingsContext';
import type { Goal, Insight, Memory } from '@/types/aura';
import type { TierInfo, TierProfile, TiersResponse } from '@/types/inference';
import type { SystemStateResponse } from '@/services/auraApiService';
import {
  SECTIONS, dashApi, formatAgo, formatUptime, moodSentence, normalizeEmotion, parseSection,
  type DiscordStatus, type LocalAiStatus, type MemoryIntrospection,
} from './lib';
import { OverviewSection } from './OverviewSection';
import { TiersSection, TierCards, tierSummary } from './TiersSection';
import { MindSection } from './MindSection';
import { ConnectionsSection } from './ConnectionsSection';
import { SystemSection } from './SystemSection';
import { DashboardShell } from './DashboardPage';
import MissionControlAlias from '@/pages/mission-control';
import DashboardRoute from '@/pages/dashboard';

// ---------------------------------------------------------------- fixtures

function profile(over: Partial<TierProfile> = {}): TierProfile {
  return {
    name: 'core', l3_reasoning: 'think', l3_stakes_threshold: 0.6, l2_post_analysis: 'on', turn_budget_seconds: 120,
    turn_budget_usd: 0.2, tools_offered_max: 6, context_budget_tokens: 10000, history_floor_exchanges: 4,
    allow_delegate: false, allow_task_graph: false, task_graph_max_nodes: 0, task_budget_usd: 0, task_budget_minutes: 0,
    consult_swift_per_turn: 0, consult_sage_per_turn: 0, afterthought: 'off', afterthought_min_stakes: 0.8,
    full_tools_max: 3, stub_tools_max: 3, autonomy_max_level: 1, ...over,
  };
}
function tier(index: number, name: string, over: Partial<TierProfile> = {}): TierInfo {
  return {
    index, name, profile: profile({ name, ...over }), overrides: {},
    models: { l1: `vendor/${name}-l1`, l2: `vendor/${name}-l2`, l3: `vendor/${name}-l3`, l4: `vendor/${name}-l4`, l5: `vendor/${name}-l5` },
  };
}
const tiers: TiersResponse = {
  active_index: 1,
  tiers: [tier(0, 'lean', { tools_offered_max: 3, turn_budget_usd: 0.03 }), tier(1, 'core'),
    tier(2, 'titan', { tools_offered_max: 10, turn_budget_usd: 1, allow_task_graph: true, allow_delegate: true })],
};
const state: SystemStateResponse = {
  state: 'ACTIVE', state_updated_at: '2026-12-10T08:00:00Z', last_user_interaction: '2026-12-10T10:00:00Z',
  last_active_user_id: 'default', session_started_at: '2026-12-10T08:48:00Z', idle_after_minutes: 10,
  dream_after_minutes: 30, wake_word: 'aura', auto_wake_on_query: true, dreaming_task_running: false,
};
const NOW = Date.parse('2026-12-10T12:00:00Z');
const restEmotion = {
  success: true,
  data: {
    vector: { joy: 0.5, love: 0.2, trust: 0.4, interest: 0.5, fear: 0.05, sadness: 0.05, anger: 0, disgust: 0, surprise: 0.2, awe: 0.1 },
    dominant: ['interest', 0.5], description: 'curious and warm',
  },
};
const mood = normalizeEmotion(restEmotion)!;
const goal: Goal = {
  goal_id: 'g1', name: 'Learn Rust', description: 'Read the book', goal_type: 'learning_gap', status: 'active',
  priority: 0.8, progress: 0.4, emotional_alignment: {}, origin: 'user', created: '', updated: '',
};
const insight: Insight = { insight_id: 'i1', content: 'Mai likes short answers', type: 'PREFERENCE', confidence: 0.9, domain: 'style', user_id: 'default', application_count: 3, success_count: 2 };
const memory = { memory_id: 'm1', content: 'Talked about the Dashboard layout', timestamp: '', emotional_signature: {}, importance: 0.5, learned_from: false } as unknown as Memory;
const introspect: MemoryIntrospection = {
  total_memories: 1284, core_memories: 41, ephemeral_pending_pruning: 12, semantic_abstractions: 5, memory_health_score: 0.82,
  last_dream_cycle: '2026-12-10T06:00:00Z', insights_count: 57, knowledge_graph_edges: 100, dominant_domains: ['code'],
};
const localAi: LocalAiStatus = {
  ollama_available: true, ollama_url: 'http://127.0.0.1:11434',
  ollama_models: [{ name: 'llama3.2', size: 2 * 1073741824 }], qwen3_tts_available: false, fishaudio_available: false,
};
const discord: DiscordStatus = { status: 'connected', bot_user: 'AuraBot', connected_guilds: [{}, {}], config: { enabled: true } };
const noop = () => {};
const withSettings = (el: React.ReactElement) => renderToStaticMarkup(<SettingsProvider>{el}</SettingsProvider>);

// ---------------------------------------------------------------- lib

describe('lib helpers', () => {
  it('parseSection falls back to overview', () => {
    expect(parseSection('tiers')).toBe('tiers');
    expect(parseSection(['mind'])).toBe('mind');
    expect(parseSection('nope')).toBe('overview');
    expect(parseSection(undefined)).toBe('overview');
    expect(SECTIONS).toHaveLength(5);
  });
  it('normalizeEmotion reads the REST shape and computes valence like the WebSocket', () => {
    expect(mood.dominant).toBe('interest');
    expect(mood.valence).toBeCloseTo((0.5 + 0.2 + 0.4 + 0.5 - 0.1) / 4, 5);
    expect(mood.arousal).toBeCloseTo((0.2 + 0.05 + 0 + 0.5) / 4, 5);
  });
  it('normalizeEmotion reads the flat WebSocket shape', () => {
    const m = normalizeEmotion({ joy: 0.1, dominant: 'joy', valence: -0.5, arousal: 0.9, current_state: 'x' })!;
    expect(m.valence).toBe(-0.5);
    expect(m.dominant).toBe('joy');
    expect(normalizeEmotion({})).toBeNull();
  });
  it('moodSentence, uptime and ago', () => {
    expect(moodSentence(null)).toContain('No emotion');
    expect(moodSentence({ ...mood, valence: 0.6, arousal: 0.1 })).toBe('Interest, warm and quiet.');
    expect(formatUptime('2026-12-10T08:48:00Z', NOW)).toBe('3h 12m');
    expect(formatUptime(undefined)).toBe('unknown');
    expect(formatAgo('2026-12-10T06:00:00Z', NOW)).toBe('6 h ago');
    expect(formatAgo(null)).toBe('never');
  });
});

// ---------------------------------------------------------------- sections

describe('Overview section', () => {
  const render = (over: Partial<React.ComponentProps<typeof OverviewSection>> = {}) => renderToStaticMarkup(
    <OverviewSection health={{ healthy: true, database: true }} tiers={tiers} state={state} mood={mood}
      moodHistory={[{ x: 'a', valence: 0.1 }, { x: 'b', valence: 0.3 }]} introspect={introspect} goals={[goal]}
      onActivateTier={noop} now={NOW} {...over} />);
  it('shows state, uptime, mood sentence, tier shortcut, counts and greyed tiles', () => {
    const html = render();
    expect(html).toContain('online');
    expect(html).toContain('db ok');
    expect(html).toContain('ACTIVE');
    expect(html).toContain('up 3h 12m');
    expect(html).toContain('Interest, warm and quiet.');
    expect(html).toContain('data-tier-shortcut="2"');
    expect(html).toMatch(/data-tier-shortcut="1"[^>]*aria-pressed="true"/);
    expect(html).toContain('L3 core-l3');
    expect(html).toContain('1,284');
    expect(html).toContain('Learn Rust');
    expect(html).toContain('data-chart="glow-line"');
    expect((html.match(/data-not-available="true"/g) ?? []).length).toBe(3);
    expect(html).toContain('Last error');
  });
  it('renders without data', () => {
    const html = render({ health: null, tiers: null, state: null, mood: null, moodHistory: [], introspect: null, goals: null });
    expect(html).toContain('No emotion data yet.');
    expect(html).toContain('Collecting valence');
    expect(html).toContain('disabled=""');
  });
});

describe('Tiers section', () => {
  it('shows three tier cards with models and summary, the editor slot and the real InferenceCockpit', () => {
    const html = renderToStaticMarkup(<TiersSection tiers={tiers} onActivate={noop} />);
    for (const i of [0, 1, 2]) expect(html).toContain(`data-tier-card="${i}"`);
    expect(html).toMatch(/data-tier-card="1"[^>]*aria-pressed="true"/);
    expect(html).toContain('lean-l1');
    expect(html).toContain('titan-l5');
    expect(html).toContain('tools 10');
    expect(html).toContain('tasks + delegate');
    expect(html).toContain('data-slot="tier-editor"');
    expect(html).toContain('P2-14b');
    expect(html).toContain('INFERENCE_COCKPIT');
    // open by default, stack and routing hidden (tier cards and Connections own those)
    expect(html).toContain('SAMPLING');
    expect(html).toContain('COGNITIVE_LAYERS');
    expect(html).not.toContain('MODEL_STACK');
    expect(html).toContain('data-not-available="true"');
  });
  it('lets the P2-14b editor replace the placeholder', () => {
    const html = renderToStaticMarkup(<TiersSection tiers={tiers} onActivate={noop} editor={<div id="real-editor">EDITOR</div>} />);
    expect(html).toContain('real-editor');
    expect(html).not.toContain('arrive with card P2-14b');
  });
  it('tierSummary and loading state', () => {
    expect(tierSummary(tiers.tiers[0])).toEqual(['tools 3', '$0.03 / turn', 'no tasks']);
    expect(renderToStaticMarkup(<TierCards tiers={null} onActivate={noop} />)).toContain('Loading tiers');
  });
});

describe('Mind section', () => {
  const props = {
    mood, introspect, recent: [memory], goals: [goal], insights: [insight],
    cultureNodes: [{ code: 'default', name: 'Default node' }],
    culture: { active_node: 'default', node: { name: 'Default node', communication_style: 'x' }, last_decision: { detection_method: 'language', reason: 'r' } },
    dreamReport: { pruned: 3, abstracted: 2, reprocessed: 1, core_memories: 41, total_active: 100, timestamp: '' },
    dreaming: false, onGenerateGoal: noop, onDeleteGoal: noop, onDream: noop, onDeleteInsight: noop, onRouteCulture: noop, now: NOW,
  };
  it('renders one card per engine with key numbers and the real legacy panels', () => {
    const html = renderToStaticMarkup(<MindSection {...props} />);
    for (const t of ['Emotion', 'Memory', 'Goals', 'Dreaming', 'Learning', 'Culture', 'Striatum']) expect(html).toContain(t);
    expect(html).toContain('>interest<');
    expect(html).toContain('EMOTION_ENGINE_V2'); // the real EmotionRadar
    expect(html).toContain('1,284');
    expect(html).toContain('health 82');
    expect(html).toContain('Talked about the Dashboard layout');
    expect(html).toContain('Learn Rust');
    expect(html).toContain('data-action="generate-goal"');
    expect(html).toContain('6 h ago');
    expect(html).toContain('pruned 3');
    expect(html).toContain('Mai likes short answers');
    expect(html).toContain('chosen by language');
    expect(html).toContain('Default node');
    expect(html).toContain('/inspector?topic=memory');
    expect(html).toContain('data-not-available="true"');
    expect(html).toContain('Memory details');
    expect(html).toContain('Culture details');
  });
  it('renders empty', () => {
    const html = renderToStaticMarkup(<MindSection {...props} mood={null} introspect={null} recent={null} goals={null}
      insights={null} culture={null} dreamReport={null} dreaming cultureNodes={[]} />);
    expect(html).toContain('No emotion data yet.');
    expect(html).toContain('No memory data yet.');
    expect(html).toContain('Dreaming...');
    expect(html).toContain('no routing decision yet');
  });
});

describe('Connections section', () => {
  const props = {
    localAi, discord, opencodeUrl: 'http://127.0.0.1:4096', delegationCount: 1,
    voiceConfig: { temperature: 0.9, top_p: 1, top_k: 50 }, routing: { local_mode_enabled: true, sglang_enabled: false },
    onToggleLocal: noop, onToggleSglang: noop, onApplyVoice: noop,
  };
  it('shows health dots, local inference, voice config and the real provider and clone panels', () => {
    const html = renderToStaticMarkup(<ConnectionsSection {...props} />);
    expect(html).toContain('http://127.0.0.1:4096');
    expect(html).toContain('1 delegations');
    expect(html).toContain('AuraBot · 2 guilds · enabled');
    expect(html).toContain('llama3.2 2.0GB');
    expect(html).toMatch(/data-action="toggle-local"[^>]*aria-pressed="true"/);
    expect(html).toContain('data-field="voice-availability"');
    expect(html).toContain('Qwen3-TTS server not reachable');
    expect(html).toContain('The voice picker lives in /chat');
    expect(html).toContain('AI_PROVIDER_CONTROL');
    expect(html).not.toContain('LAYER_ROUTING');
    expect(html).toContain('Clone lab');
    expect((html.match(/data-not-available="true"/g) ?? []).length).toBe(2);
  });
  it('disables local toggles until the inference config has loaded', () => {
    const html = renderToStaticMarkup(<ConnectionsSection {...props} routing={null} localAi={null} discord={null} opencodeUrl={null} delegationCount={null} />);
    expect(html).toMatch(/data-action="toggle-local"[^>]*disabled/);
    expect(html).toContain('not running');
    expect(html).toContain('no data');
  });
});

describe('System section', () => {
  it('shows state actions, greyed flags, logs and the real preferences panel', () => {
    const html = withSettings(<SystemSection state={state} busy={false} message="Awake." onSleep={noop} onWake={noop} onRestart={noop} />);
    expect(html).toContain('ACTIVE');
    for (const a of ['sleep', 'wake', 'restart']) expect(html).toContain(`data-action="${a}"`);
    expect(html).not.toContain('restart-confirm'); // restart needs a confirm click first
    expect(html).toContain('Feature flags');
    expect(html).toContain('launcher only');
    expect(html).toContain('SYSTEM CONSOLE'); // the real SystemConsole
    expect(html).toContain('COMMAND_SETTINGS'); // the real SettingsPanel, open
    expect(html).toContain('Awake.');
  });
});

describe('Shell and routes', () => {
  it('renders the five tabs with the active one selected, inside .aura-page', () => {
    const html = renderToStaticMarkup(
      <DashboardShell section="mind" onSection={noop} health={{ healthy: false, database: true }}><p>body</p></DashboardShell>);
    expect(html).toContain('aura-page');
    for (const s of SECTIONS) expect(html).toContain(`data-tab="${s}"`);
    expect(html).toMatch(/aria-selected="true"[^>]*data-tab="mind"/);
    expect(html).toContain('offline');
    expect(html).toContain('max-width:1180px');
    expect(html).toContain('body');
  });
  it('keeps /mission-control as the same page as /dashboard', () => {
    expect(MissionControlAlias).toBe(DashboardRoute);
  });
});

// ---------------------------------------------------------------- real API wiring (stubbed fetch)

describe('dashApi calls', () => {
  afterEach(() => vi.unstubAllGlobals());
  function stub(body: unknown) {
    const fetchMock = vi.fn(async () => ({ ok: true, status: 200, json: async () => body }));
    vi.stubGlobal('fetch', fetchMock);
    return fetchMock;
  }
  const lastCall = (m: ReturnType<typeof stub>) => (m.mock.calls[m.mock.calls.length - 1] as unknown) as [string, RequestInit | undefined];

  it('activating a tier posts the same body the navbar sends', async () => {
    const m = stub({ success: true });
    await dashApi.activateTier(2);
    const [url, init] = lastCall(m);
    expect(url).toMatch(/\/system\/model-stack$/);
    expect(init?.method).toBe('POST');
    expect(JSON.parse(init!.body as string)).toEqual({ stack_index: 2 });
  });
  it('reads tiers, discord, opencode and delegations', async () => {
    let m = stub(tiers);
    expect((await dashApi.tiers()).active_index).toBe(1);
    expect(lastCall(m)[0]).toMatch(/\/system\/tiers$/);
    m = stub({ url: 'http://x' });
    expect(await dashApi.opencodeUrl()).toBe('http://x');
    expect(lastCall(m)[0]).toMatch(/\/delegations\/opencode-url$/);
    m = stub({ count: 4, delegations: [] });
    expect(await dashApi.delegationCount()).toBe(4);
    m = stub(discord);
    expect((await dashApi.discord()).bot_user).toBe('AuraBot');
    expect(lastCall(m)[0]).toMatch(/\/discord\/status$/);
  });
  it('dream, insights, culture and voice config use the old endpoints', async () => {
    let m = stub({ success: true, report: { pruned: 1 } });
    expect((await dashApi.dream())?.pruned).toBe(1);
    expect(lastCall(m)[0]).toMatch(/\/memory\/dream$/);
    expect(lastCall(m)[1]?.method).toBe('POST');
    m = stub({ success: true, insights: [insight] });
    expect(await dashApi.insights(50)).toHaveLength(1);
    expect(lastCall(m)[0]).toMatch(/\/learning\/insights\?limit=50$/);
    m = stub({});
    await dashApi.deleteInsight('i1');
    expect(lastCall(m)[0]).toMatch(/\/learning\/insights\/i1$/);
    expect(lastCall(m)[1]?.method).toBe('DELETE');
    m = stub({});
    await dashApi.cultureRoute('default');
    expect(JSON.parse(lastCall(m)[1]!.body as string)).toEqual({ explicit_preference: 'default' });
    m = stub({});
    await dashApi.applyVoiceConfig({ temperature: 1, top_p: 0.5, top_k: 10 });
    expect(lastCall(m)[0]).toMatch(/\/voice\/config$/);
    expect(JSON.parse(lastCall(m)[1]!.body as string)).toEqual({ temperature: 1, top_p: 0.5, top_k: 10 });
    m = stub({ success: true, config: { temperature: 0.9, top_p: 1, top_k: 50 } });
    expect((await dashApi.voiceConfig())?.top_k).toBe(50);
  });
  it('emotion() normalises GET /emotion/current', async () => {
    stub(restEmotion);
    expect((await dashApi.emotion())?.dominant).toBe('interest');
  });
});

// ---------------------------------------------------------------- old page APIs

const root = path.resolve(__dirname, '../../..');
const read = (p: string) => fs.readFileSync(path.resolve(root, p), 'utf8');
const dashboardDir = path.resolve(__dirname);
const dashboardSource = fs.readdirSync(dashboardDir)
  .filter((f) => /\.(ts|tsx)$/.test(f) && !f.endsWith('.test.tsx'))
  .map((f) => fs.readFileSync(path.join(dashboardDir, f), 'utf8')).join('\n');
// Legacy components the Dashboard still renders, and the hook the cockpit uses.
const reusedSource = [
  'src/components/inference/InferenceCockpit.tsx', 'src/hooks/useInferenceConfig.ts',
  'src/components/memory/MemoryIntrospectionPanel.tsx', 'src/components/cultural/CulturalPanel.tsx',
  'src/components/settings/AIProviderPanel.tsx', 'src/components/voice/VoiceClonePanel.tsx',
  'src/components/system/SystemConsole.tsx', 'src/components/settings/SettingsPanel.tsx',
].map(read).join('\n');
const callerSource = `${dashboardSource}\n${reusedSource}`;
const doc = fs.readFileSync(path.resolve(root, '../docs/ui/mission_control.md'), 'utf8');

/** Every API the old page called (docs/ui/mission_control.md section 1), with the code that still calls it. */
const STILL_CALLED: Array<{ api: string; needles: string[] }> = [
  { api: 'GET `/health`', needles: ['auraApi.getSystemStatus'] },
  { api: 'GET `/emotion/current`', needles: ["'/emotion/current'"] },
  { api: 'WebSocket `/ws/emotion`', needles: ['auraApi.createEmotionWebSocket'] },
  { api: 'GET `/goal/active`', needles: ['auraApi.getActiveGoals'] },
  { api: 'POST `/goal/generate`', needles: ['auraApi.generateGoal'] },
  { api: 'DELETE `/goal/{goal_id}`', needles: ['auraApi.deleteGoal'] },
  { api: 'GET `/memory/recent`', needles: ['auraApi.getRecentMemories'] },
  { api: 'GET `/memory/introspect/default`', needles: ['/memory/introspect/default'] },
  { api: 'POST `/memory/dream`', needles: ["'/memory/dream'"] },
  { api: 'GET `/learning/insights`', needles: ['/learning/insights?limit='] },
  { api: 'DELETE `/learning/insights/{insight_id}`', needles: ['/learning/insights/${id}'] },
  { api: 'GET `/cultural/nodes`', needles: ["'/cultural/nodes'"] },
  { api: 'GET `/cultural/active`', needles: ["'/cultural/active'"] },
  { api: 'POST `/cultural/route`', needles: ["'/cultural/route'"] },
  { api: 'GET `/system/inference-config`', needles: ['/system/inference-config'] },
  { api: 'POST `/system/inference-config`', needles: ['method: "POST"', '/system/inference-config'] },
  { api: 'GET `/system/model-stack`', needles: ['/system/model-stack'] },
  { api: 'GET `/local-ai/status`', needles: ['/local-ai/status'] },
  { api: 'POST `/local-ai/ollama/pull`', needles: ['/local-ai/ollama/pull'] },
  { api: 'POST `/voice/config`', needles: ["'/voice/config', 'POST'"] },
  { api: 'POST `/voice/clone`', needles: ['/voice/clone'] },
  { api: 'EventSource `http://localhost:9876/logs/stream` (launcher)', needles: ['http://localhost:9876/logs/stream'] },
];
const REMOVED = ['/chat/stream', '/chat/message', '/voice/stream', '/local-ai/layer/config'];

describe('old Mission Control APIs', () => {
  it.each(STILL_CALLED)('still called: $api', ({ api, needles }) => {
    for (const n of needles) expect(callerSource, `${api} needs ${n}`).toContain(n);
    expect(doc).toContain(api.split(' ')[1]);
  });
  it('the doc lists every old call in its "still called" table', () => {
    const section = doc.slice(doc.indexOf('Called by the old page and still called'), doc.indexOf('Listed as removed'));
    const rows = section.split('\n').filter((l) => /^\| (GET|POST|DELETE|WebSocket|EventSource)/.test(l));
    expect(rows.length).toBe(STILL_CALLED.length);
    for (const row of rows) {
      const api = row.split('|')[1].trim();
      expect(STILL_CALLED.map((s) => s.api), row).toContain(api);
    }
  });
  it.each(REMOVED)('removed and listed in the doc: %s', (api) => {
    const removed = doc.slice(doc.indexOf('Listed as removed'), doc.indexOf('New calls'));
    expect(removed).toContain(api);
    expect(callerSource).not.toContain(api);
  });
  it('the old page chat is gone from the route files', () => {
    const route = read('src/pages/mission-control.tsx') + read('src/pages/dashboard.tsx');
    for (const api of REMOVED) expect(route).not.toContain(api);
  });
  it('the per-layer model switch is removed from the provider panel', () => {
    const panel = read('src/components/settings/AIProviderPanel.tsx');
    expect(panel).not.toContain('handleSwitchLayer');
  });
});
