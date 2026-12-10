/** Mind Inspector API client (P2-15b). Contract: api/routes/inspector.py, records from turn_trace.py. */
import { API_BASE_URL } from '@/config';

export interface TraceSpan {
  name: string;
  kind: string;
  parent: string | null;
  start_ms: number;
  duration_ms: number | null;
  model: string | null;
  tokens_in: number | null;
  tokens_out: number | null;
  tokens_estimated: boolean | null;
  cost_usd: number | null;
  attrs: Record<string, unknown>;
}

export interface TurnSummary {
  turn_id: string;
  started_at: string;
  finished_at: string | null;
  duration_ms: number | null;
  outcome: string | null;
  stream: boolean | null;
  venue: string | null;
  requester_role: string | null;
  route: string | null;
  tier: string | null;
  prompt_blocks: Record<string, number> | null;
  prompt_tokens: number | null;
  user_message_share: number | null;
  span_count: number;
  spans_dropped: number;
  total_cost_usd: number | null;
  cost_complete: boolean | null;
  tokens_cached: number | null;
  prompt_budget: Record<string, unknown> | null;
  context_budget: Record<string, unknown> | null;
  striatum: Record<string, unknown> | null;
}

export interface ConsultCall {
  tier: string | null;
  model: string | null;
  ok: boolean | null;
  latency_ms: number | null;
  tokens_in: number | null;
  tokens_out: number | null;
  cost_usd: number | null;
}

export interface TurnDetail extends TurnSummary {
  spans: TraceSpan[];
  consult: ConsultCall[];
}

export interface TurnPage {
  turns: TurnSummary[];
  count: number;
  limit: number;
  next_before: string | null;
}

async function getJson<T>(path: string): Promise<T> {
  const res = await fetch(`${API_BASE_URL}${path}`);
  if (!res.ok) throw new Error(`Inspector request failed (${res.status})`);
  return (await res.json()) as T;
}

export function fetchTurns(opts: { limit?: number; before?: string | null } = {}): Promise<TurnPage> {
  const q = new URLSearchParams();
  if (opts.limit) q.set('limit', String(opts.limit));
  if (opts.before) q.set('before', opts.before);
  const qs = q.toString();
  return getJson<TurnPage>(`/inspector/turns${qs ? `?${qs}` : ''}`);
}

export function fetchTurn(turnId: string): Promise<TurnDetail> {
  return getJson<TurnDetail>(`/inspector/turns/${encodeURIComponent(turnId)}`);
}

// ---- Memory constellation (P2-16). Contract: GET /inspector/graph, POST /inspector/facts/{id}/...

export type GraphNodeType = 'entity' | 'fact' | 'episode' | 'theme' | 'question';
export type GraphEdgeType =
  | 'about' | 'mentions' | 'derived_from' | 'supersedes' | 'contradicts' | 'co_used' | 'member_of' | 'answers';

export interface GraphNode {
  id: string;
  type: GraphNodeType;
  label: string;
  content?: string;
  reply?: string;
  entity_type?: string | null;
  kind?: string;
  provenance?: string;
  visibility?: string;
  venue?: string;
  confidence?: number;
  salience?: number;
  pinned?: boolean;
  use_count?: number;
  fact_count?: number | null;
  status?: string;
  last_used_at?: string | null;
  valid_from?: string | null;
  valid_to?: string | null;
  recorded_at?: string | null;
  created_at?: string | null;
}

export interface GraphEdge {
  source: string;
  target: string;
  type: GraphEdgeType;
  weight?: number;
}

export interface MemoryGraph {
  nodes: GraphNode[];
  edges: GraphEdge[];
  focus: string[];
  depth: number;
  cap: number;
  truncated: boolean;
}

export function fetchGraph(opts: { focus?: string; depth?: number; types?: string[] } = {}): Promise<MemoryGraph> {
  const q = new URLSearchParams();
  if (opts.focus) q.set('focus', opts.focus);
  if (opts.depth) q.set('depth', String(opts.depth));
  if (opts.types && opts.types.length) q.set('types', opts.types.join(','));
  const qs = q.toString();
  return getJson<MemoryGraph>(`/inspector/graph${qs ? `?${qs}` : ''}`);
}

async function postJson<T>(path: string, body: unknown): Promise<T> {
  const res = await fetch(`${API_BASE_URL}${path}`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  });
  if (!res.ok) throw new Error(`Inspector request failed (${res.status})`);
  return (await res.json()) as T;
}

const factPath = (id: string, action: string) => `/inspector/facts/${encodeURIComponent(id.replace(/^fact:/, ''))}/${action}`;

export const pinFact = (id: string, pinned: boolean) => postJson(factPath(id, 'pin'), { pinned });
export const correctFact = (id: string, content: string) => postJson<{ id: string }>(factPath(id, 'correct'), { content });
export const forgetFact = (id: string) => postJson(factPath(id, 'forget'), {});

// ---- Mind views (P2-17). Contract: GET /inspector/{emotion,goals,task-graphs,decisions,learning}

export interface EmotionState {
  timestamp: string;
  vector: Record<string, number>;
  dominant: string[];
  volatility: number | null;
  mood: Record<string, number> | null;
}

export interface EmotionEvent {
  id: string;
  at: string;
  kind: string;
  source: string;
  ref: string | null;
  person_id: string | null;
  venue: string | null;
  appraisal: Record<string, unknown>;
  impulses: Record<string, number>;
  deviation_change: Record<string, number>;
  dominant_change: string | null;
  size: number;
  mood_bias: number | null;
  capped: boolean | null;
  guest: boolean;
}

export interface EmotionView {
  since: string;
  states: EmotionState[];
  events: EmotionEvent[];
  mood_enabled: boolean;
}

export interface GoalCriterion {
  id: string;
  name: string;
  kind: string;
  status: 'open' | 'met';
  met_at?: string | null;
  evidence_ref?: string | null;
}

export interface GoalMilestone {
  name: string;
  status: 'open' | 'done';
  evidence_refs?: string[];
}

export interface GoalRow {
  id: string;
  name: string;
  description: string;
  status: string;
  stage: string;
  stage_changed: string | null;
  priority: number;
  progress: number;
  origin: string;
  origin_link: { kind?: string; ref?: string } | null;
  parent_id: string | null;
  sub_goal_ids: string[];
  outcome: string | null;
  owner: string | null;
  horizon: string | null;
  first_action: string | null;
  done_criteria: string[] | null;
  criteria: GoalCriterion[] | null;
  milestones: GoalMilestone[] | null;
  evidence: Array<Record<string, unknown>> | null;
  last_evidence_at: string | null;
  close_reason: string | null;
  abandon_reason: string | null;
  created: string;
  updated: string;
  completed: string | null;
  checklist: { stage: string; items: Record<string, boolean>; missing: string[]; complete: boolean };
  criteria_met: number;
  criteria_total: number;
  milestones_done: number;
  milestones_total: number;
}

export interface TaskNodeRow {
  id: string;
  graph: string;
  node_id: string;
  kind: string;
  brief: string;
  success_criteria: string;
  depends_on: string[];
  budget_share: number;
  status: string;
  report: string | null;
  artifacts: string[];
  created_at: string;
  updated_at: string;
}

export interface TaskGraphRow {
  id: string;
  goal: string;
  status: string;
  budget_usd: number;
  budget_minutes: number;
  spent_usd: number;
  origin: string | null;
  created_at: string;
  updated_at: string;
  nodes: TaskNodeRow[];
}

export interface TurnDecision {
  turn_id: string;
  started_at: string;
  venue: string | null;
  requester_role: string | null;
  route: string | null;
  tier: string | null;
  outcome: string | null;
  decisions: Array<{ span: string } & Record<string, string | number | boolean | null>>;
  tools_used: Array<{ tool: string | null; ok: boolean | null }>;
}

export interface AutonomyRow {
  id: string;
  source: string;
  action: string;
  why: string;
  allowed: boolean;
  cost: Record<string, unknown>;
  at: string;
}

export interface ApprovalRow {
  id: string;
  kind: string;
  action: string;
  risk: string;
  status: string;
  created_at: string;
  decided_at: string | null;
  decided_by: string | null;
}

export interface DecisionsView {
  turns: TurnDecision[];
  next_before: string | null;
  autonomy: AutonomyRow[];
  approvals: ApprovalRow[];
}

export interface SkillVersionRow {
  version: number;
  source: string;
  change_note: string | null;
  approved_at: string | null;
  rejected: boolean;
  attempts: number;
  successes: number;
  practice_attempts: number;
  practice_successes: number;
  created_at: string;
}

export interface SkillUseRow {
  version: number;
  turn_id: string | null;
  task_id: string | null;
  requester_role: string;
  outcome: 'positive' | 'negative' | 'unknown' | null;
  counted: boolean;
  practice: boolean;
  created_at: string;
}

export interface SkillRow {
  id: string;
  name: string;
  when_to_use: string;
  state: string;
  active_version: number | null;
  origin_speaker: string;
  created_at: string;
  last_used_at: string | null;
  learned_at: string;
  learned_from: string | null;
  attempts: number;
  successes: number;
  mastery: number;
  mastery_lower: number;
  versions: SkillVersionRow[];
  uses: SkillUseRow[];
  timeline: Array<{ day: string; positive: number; negative: number; success_rate: number }>;
  corrections: Array<{ version: number; outcome: string; new_version: number | null; corrected_at: string }>;
}

export interface LearningView {
  skills: SkillRow[];
  skills_enabled: boolean;
  confidence: {
    skills: Array<{ name: string; mean: number; lower: number; attempts: number }>;
    insights: {
      count: number;
      mean: number | null;
      top: Array<{ id: string; domain: string | null; type: string | null; confidence: number;
        applications: number | null; history: unknown[] }>;
    };
  };
}

export const fetchEmotion = (hours = 24): Promise<EmotionView> => getJson(`/inspector/emotion?hours=${hours}`);
export const fetchGoals = (): Promise<{ goals: GoalRow[]; count: number }> => getJson('/inspector/goals');
export const fetchTaskGraphs = (): Promise<{ graphs: TaskGraphRow[]; count: number }> => getJson('/inspector/task-graphs');
export const fetchDecisions = (): Promise<DecisionsView> => getJson('/inspector/decisions');
export const fetchLearning = (): Promise<LearningView> => getJson('/inspector/learning');

// P2-39: creativity, Striatum, confidence, library.
export interface CreativeIdea {
  id: string; text: string; model: string | null; lens: string | null; survived: boolean | null;
  duplicate_of: string | null; overlaps_seed: boolean | null;
}
export interface CreativeFinal extends CreativeIdea {
  sources: Array<{ id: string; role: string | null; model: string | null; lens: string | null }>;
}
export interface CreativeRun {
  id: string; question: string; created_at: string; finalized_at: string | null; final_count: number | null;
  novelty: number | null; finals: CreativeFinal[]; seeds: CreativeIdea[]; candidates: CreativeIdea[];
}
export interface CreativityView {
  runs: CreativeRun[];
  novelty: Array<{ run: string; at: string | null; novelty: number }>;
  lens_yield: Array<{ model: string; lens: string; offered: number; survived: number; rate: number | null }>;
  yield_by_day: Array<{ day: string; lens: string; offered: number; survived: number }>;
}

export interface StriatumChannel {
  name: string; p: number | null; std: number | null; level: 'full' | 'stub' | 'absent'; called: boolean;
  top_features: Array<{ name: string; contribution: number }>;
}
export interface StriatumTurn {
  turn_id: string; started_at: string; mode: string | null; source: string | null; fallback: string | null;
  levels_from: 'striatum' | 'selector'; channels: StriatumChannel[];
  features: { count: number | null; top: Array<{ name: string; score: number }> };
}
export interface StriatumSide {
  turns: number; called: number; hit_rate: number | null; miss_rate: number | null;
  waste_per_turn: number | null; tokens_per_turn: number | null;
}
export interface StriatumDay {
  day: string; turns: number; striatum_offered: number; fallbacks: Record<string, number>;
  sides: { selector: StriatumSide; striatum: StriatumSide };
}
export interface StriatumView { mode: string; turns: StriatumTurn[]; daily: StriatumDay[]; words_shown: boolean }

export interface ConfidenceView {
  skills: Array<{ name: string; mean: number; lower: number; attempts: number }>;
  insights: { count: number; mean: number | null; top: Array<{ id: string; domain: string | null; type: string | null;
    confidence: number; applications: number | null }> };
  afterthought: { enabled: boolean; days: number; runs: number; outcomes: Record<string, number>; corrected: number;
    correction_rate: number | null; by_day: Array<{ day: string; runs: number; corrected: number }> };
  calibration_recorded: boolean;
}

export interface LibraryCard {
  id: string; title: string; domains: string[]; confidence: number | null; applied_count: number;
  learned_at: string | null; review_by: string | null; last_applied_at: string | null; stale: boolean; days_overdue: number;
}
export interface LibraryView { cards: LibraryCard[]; count: number; domains: Array<{ domain: string; cards: string[] }> }

export const fetchCreativity = (): Promise<CreativityView> => getJson('/inspector/creativity');
export const fetchStriatum = (): Promise<StriatumView> => getJson('/inspector/striatum');
export const fetchConfidence = (): Promise<ConfidenceView> => getJson('/inspector/confidence');
export const fetchLibrary = (): Promise<LibraryView> => getJson('/inspector/library');
