/**
 * Dashboard data layer (P2-14 step B). Every call the Dashboard makes goes through here or through
 * auraApi, so the shapes are in one place and the render tests can drive them with a stubbed fetch.
 */
import { API_BASE_URL } from '@/config';
import { auraApi } from '@/services/auraApiService';
import type { SystemStateResponse } from '@/services/auraApiService';
import type { Goal, Insight, Memory } from '@/types/aura';
import type { TiersResponse } from '@/types/inference';

export const SECTIONS = ['overview', 'tiers', 'mind', 'connections', 'system'] as const;
export type Section = (typeof SECTIONS)[number];

export function parseSection(value: unknown): Section {
  const v = Array.isArray(value) ? value[0] : value;
  return (SECTIONS as readonly string[]).includes(v as string) ? (v as Section) : 'overview';
}

async function getJson<T>(path: string): Promise<T> {
  const res = await fetch(`${API_BASE_URL}${path}`);
  if (!res.ok) throw new Error(`HTTP ${res.status} for ${path}`);
  return res.json() as Promise<T>;
}

async function sendJson<T>(path: string, method: string, body?: unknown): Promise<T> {
  const res = await fetch(`${API_BASE_URL}${path}`, {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!res.ok) throw new Error(`HTTP ${res.status} for ${path}`);
  return res.json() as Promise<T>;
}

// ---------------------------------------------------------------- emotion

export interface MoodSnapshot {
  dominant: string;
  description: string;
  valence: number;
  arousal: number;
  /** The flat 27D vector, name to intensity. */
  vector: Record<string, number>;
}

const POSITIVE = ['joy', 'love', 'trust', 'interest'];
const NEGATIVE = ['fear', 'sadness', 'anger', 'disgust'];
const AROUSING = ['surprise', 'fear', 'anger', 'joy'];

function sumOf(vector: Record<string, number>, keys: string[]): number {
  return keys.reduce((acc, k) => acc + (Number(vector[k]) || 0), 0);
}

/**
 * Normalise either payload shape: GET /emotion/current ({ data: { vector, dominant: [name, x], description } })
 * or a WebSocket emotion_update (flat vector fields plus dominant, valence, arousal). Valence and arousal use
 * the same formula as the backend WebSocket when they are missing.
 */
export function normalizeEmotion(raw: any): MoodSnapshot | null {
  if (!raw || typeof raw !== 'object') return null;
  const data = raw.data && typeof raw.data === 'object' ? raw.data : raw;
  const vector: Record<string, number> = {};
  const src = data.vector && typeof data.vector === 'object' ? data.vector : data;
  for (const [k, v] of Object.entries(src)) if (typeof v === 'number') vector[k] = v;
  if (Object.keys(vector).length === 0) return null;
  const dom = Array.isArray(data.dominant) ? data.dominant[0] : data.dominant;
  const valence = typeof data.valence === 'number' ? data.valence : (sumOf(vector, POSITIVE) - sumOf(vector, NEGATIVE)) / 4;
  const arousal = typeof data.arousal === 'number' ? data.arousal : sumOf(vector, AROUSING) / 4;
  return {
    dominant: typeof dom === 'string' && dom ? dom : 'neutral',
    description: String(data.description ?? data.current_state ?? ''),
    valence,
    arousal,
    vector,
  };
}

/** One sentence for the Overview, composed without an LLM. */
export function moodSentence(m: MoodSnapshot | null): string {
  if (!m) return 'No emotion data yet.';
  const tone = m.valence > 0.3 ? 'warm' : m.valence < -0.3 ? 'low' : 'even';
  const energy = m.arousal > 0.5 ? 'lively' : m.arousal > 0.2 ? 'calm' : 'quiet';
  const name = m.dominant.charAt(0).toUpperCase() + m.dominant.slice(1);
  return `${name}, ${tone} and ${energy}.`;
}

// ---------------------------------------------------------------- formatting

export function formatUptime(startedAt: string | undefined, now: number = Date.now()): string {
  if (!startedAt) return 'unknown';
  const t = Date.parse(startedAt);
  if (Number.isNaN(t)) return 'unknown';
  const mins = Math.max(0, Math.floor((now - t) / 60000));
  const d = Math.floor(mins / 1440);
  const h = Math.floor((mins % 1440) / 60);
  const m = mins % 60;
  if (d > 0) return `${d}d ${h}h`;
  if (h > 0) return `${h}h ${m}m`;
  return `${m}m`;
}

export function formatAgo(iso: string | null | undefined, now: number = Date.now()): string {
  if (!iso) return 'never';
  const t = Date.parse(iso);
  if (Number.isNaN(t)) return 'unknown';
  const mins = Math.max(0, Math.floor((now - t) / 60000));
  if (mins < 1) return 'just now';
  if (mins < 60) return `${mins} min ago`;
  const h = Math.floor(mins / 60);
  if (h < 48) return `${h} h ago`;
  return `${Math.floor(h / 24)} d ago`;
}

export const TIER_LABELS = ['Lean', 'Core', 'Titan'] as const;

// ---------------------------------------------------------------- types

export interface HealthState { healthy: boolean; database: boolean }

export interface MemoryIntrospection {
  total_memories: number;
  core_memories: number;
  ephemeral_pending_pruning: number;
  semantic_abstractions: number;
  memory_health_score: number;
  last_dream_cycle: string | null;
  insights_count: number;
  knowledge_graph_edges: number;
  dominant_domains: string[];
}

export interface DreamReport {
  pruned: number;
  abstracted: number;
  reprocessed: number;
  core_memories: number;
  total_active: number;
  timestamp: string;
}

export interface LocalAiStatus {
  ollama_available: boolean;
  ollama_url: string;
  ollama_models: Array<{ name: string; size?: number }>;
  qwen3_tts_available: boolean;
  fishaudio_available: boolean;
  tts_provider?: string;
}

export interface DiscordStatus {
  status: string;
  bot_user: string | null;
  connected_guilds: Array<Record<string, unknown>>;
  config: { enabled?: boolean } & Record<string, unknown>;
}

export interface VoiceGenConfig { temperature: number; top_p: number; top_k: number }

export interface CultureState {
  active_node: string | null;
  node: { name: string; communication_style: string } | null;
  last_decision: { detection_method: string; reason: string } | null;
}

export interface CultureNode { code: string; name: string }

export interface LastTurn {
  turn_id: string;
  started_at: string;
  duration_ms: number | null;
  total_cost_usd: number | null;
  cost_complete: boolean | null;
  tier: string | null;
  context_budget: Record<string, unknown> | null;
  prompt_budget: Record<string, unknown> | null;
}

export interface CostBucket {
  turns: number;
  total_usd: number;
  incomplete_turns: number;
  by_tier: Record<string, number>;
  by_layer: Record<string, number>;
}
export interface CostReport { today: CostBucket; week: CostBucket; since: string; today_from: string; truncated: boolean }

/**
 * Handlers of the tier editor. Per-knob reset posts the knob's default value: P2-04 can only drop a whole
 * tier's overrides, not one key (docs/ui/mission_control.md 2.2). Every call returns the new snapshot.
 */
export function tierEditorActions(index: number, defaults: Record<string, unknown> | undefined, onSnapshot: (t: TiersResponse) => void, onError: (e: Error) => void = () => {}) {
  const run = (p: Promise<TiersResponse>) => p.then(onSnapshot).catch((e) => onError(e instanceof Error ? e : new Error(String(e))));
  return {
    setKnob: (key: string, value: unknown) => run(dashApi.setTierKnobs(index, { [key]: value })),
    resetKnob: (key: string) => (defaults && key in defaults ? run(dashApi.setTierKnobs(index, { [key]: defaults[key] })) : Promise.resolve()),
    resetTier: () => run(dashApi.resetTier(index)),
  };
}

// ---------------------------------------------------------------- calls

export const dashApi = {
  health: (): Promise<HealthState> => auraApi.getSystemStatus(),
  tiers: (): Promise<TiersResponse> => getJson<TiersResponse>('/system/tiers'),
  /** P2-04: merge a partial profile into one tier's overrides; the response is the new snapshot. */
  setTierKnobs: (index: number, patch: Record<string, unknown>) => sendJson<TiersResponse>(`/system/tiers/${index}`, 'POST', patch),
  resetTier: (index: number) => sendJson<TiersResponse>(`/system/tiers/${index}/reset`, 'POST'),
  /** Newest stored turn trace (context and prompt budgets, cost, duration); null when traces are off or empty. */
  lastTurn: async (): Promise<LastTurn | null> => {
    const json = await getJson<{ turns?: LastTurn[] }>('/inspector/turns?limit=1');
    return json.turns && json.turns.length > 0 ? json.turns[0] : null;
  },
  /** Cost by tier and layer for today (local midnight) and the last seven local days. */
  cost: (now: Date = new Date()): Promise<CostReport> => {
    const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
    const week = new Date(today.getFullYear(), today.getMonth(), today.getDate() - 6);
    return getJson<CostReport>(`/inspector/cost?today=${encodeURIComponent(today.toISOString())}&since=${encodeURIComponent(week.toISOString())}`);
  },
  /** The same call the navbar tier selector makes. */
  activateTier: (index: number) => sendJson<{ success: boolean }>('/system/model-stack', 'POST', { stack_index: index }),
  systemState: (): Promise<SystemStateResponse> => auraApi.getSystemState(),
  sleep: () => auraApi.sleepSystem(),
  wake: () => auraApi.wakeSystem(),
  restart: () => auraApi.restartSystem(),
  emotion: async (): Promise<MoodSnapshot | null> => normalizeEmotion(await getJson('/emotion/current')),
  emotionSocket: (): WebSocket => auraApi.createEmotionWebSocket(),
  goals: (): Promise<Goal[]> => auraApi.getActiveGoals(),
  generateGoal: () => auraApi.generateGoal('user_requested'),
  deleteGoal: (id: string) => auraApi.deleteGoal(id),
  recentMemories: (limit: number, userId?: string): Promise<Memory[]> => auraApi.getRecentMemories(limit, userId),
  introspect: async (): Promise<MemoryIntrospection | null> => {
    const json = await getJson<any>('/memory/introspect/default');
    return json && json.success ? (json as MemoryIntrospection) : null;
  },
  dream: async (): Promise<DreamReport | null> => {
    const json = await sendJson<any>('/memory/dream', 'POST');
    return json && json.success && json.report ? (json.report as DreamReport) : null;
  },
  insights: async (limit = 50): Promise<Insight[]> => {
    const json = await getJson<any>(`/learning/insights?limit=${limit}`);
    return json && json.success && Array.isArray(json.insights) ? json.insights : [];
  },
  deleteInsight: (id: string) => sendJson<unknown>(`/learning/insights/${id}`, 'DELETE'),
  cultureNodes: async (): Promise<CultureNode[]> => (await getJson<any>('/cultural/nodes')).nodes || [],
  cultureActive: (): Promise<CultureState> => getJson<CultureState>('/cultural/active'),
  cultureRoute: (code: string) => sendJson<unknown>('/cultural/route', 'POST', { explicit_preference: code }),
  localAi: (): Promise<LocalAiStatus> => getJson<LocalAiStatus>('/local-ai/status'),
  opencodeUrl: async (): Promise<string | null> => (await getJson<{ url: string | null }>('/delegations/opencode-url')).url,
  delegationCount: async (): Promise<number> => (await getJson<{ count: number }>('/delegations')).count ?? 0,
  discord: (): Promise<DiscordStatus> => getJson<DiscordStatus>('/discord/status'),
  voiceConfig: async (): Promise<VoiceGenConfig | null> => {
    const json = await getJson<any>('/voice/config');
    return json && json.success && json.config ? (json.config as VoiceGenConfig) : null;
  },
  applyVoiceConfig: (cfg: VoiceGenConfig) => sendJson<unknown>('/voice/config', 'POST', cfg),
};
