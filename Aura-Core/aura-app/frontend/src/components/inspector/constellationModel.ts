/** Pure helpers for the memory constellation (P2-16): filtering, sizing, glow, as-of time. */
import type { GraphEdge, GraphNode, GraphNodeType, MemoryGraph } from '../../services/inspectorService';

export const NODE_TYPES: GraphNodeType[] = ['entity', 'fact', 'episode', 'theme', 'question'];
export const RECENT_MS = 7 * 24 * 3600 * 1000;
/** Contradiction edges are red (plan 6.1 card text); the one place a colour is not a subsystem accent. */
export const CONTRADICTION = '#ff4d5e';

const ms = (iso?: string | null): number | null => {
  if (!iso) return null;
  const t = Date.parse(iso);
  return Number.isNaN(t) ? null : t;
};

export interface Filters {
  types: Set<GraphNodeType>;
  /** null means now: nothing is hidden by time. */
  asOf: number | null;
}

export function visibleGraph(graph: MemoryGraph, f: Filters): { nodes: GraphNode[]; edges: GraphEdge[] } {
  const nodes = graph.nodes.filter((n) => {
    if (!f.types.has(n.type)) return false;
    const born = ms(n.recorded_at ?? n.created_at);
    return f.asOf === null || born === null || born <= f.asOf;
  });
  const ids = new Set(nodes.map((n) => n.id));
  return { nodes, edges: graph.edges.filter((e) => ids.has(e.source) && ids.has(e.target)) };
}

/** A fact is superseded once its valid_to has passed (as of `asOf`, or now). */
export function isSuperseded(n: GraphNode, asOf: number | null): boolean {
  const end = ms(n.valid_to);
  return n.type === 'fact' && end !== null && end <= (asOf ?? Date.now());
}

export function isRecent(n: GraphNode, now: number): boolean {
  const t = ms(n.last_used_at);
  return t !== null && now - t <= RECENT_MS && now >= t;
}

export function degrees(nodes: GraphNode[], edges: GraphEdge[]): Map<string, number> {
  const d = new Map<string, number>(nodes.map((n) => [n.id, 0]));
  for (const e of edges) {
    d.set(e.source, (d.get(e.source) ?? 0) + 1);
    d.set(e.target, (d.get(e.target) ?? 0) + 1);
  }
  return d;
}

/** Entities scale with degree, facts with salience, everything else is a fixed small point. */
export function nodeRadius(n: GraphNode, degree: number): number {
  if (n.type === 'entity') return Math.min(22, 7 + 2.5 * Math.sqrt(degree));
  if (n.type === 'fact') return 2.5 + 4 * Math.max(0, Math.min(1, n.salience ?? 0));
  if (n.type === 'theme') return 4;
  return 3.2;
}

/** Earliest and latest recorded_at among the nodes, for the "as of" slider. */
export function timeRange(nodes: GraphNode[]): { min: number; max: number } | null {
  const ts = nodes.map((n) => ms(n.recorded_at ?? n.created_at)).filter((t): t is number => t !== null);
  if (ts.length < 2) return null;
  return { min: Math.min(...ts), max: Math.max(...ts) };
}

export const ACCENT_BY_TYPE: Record<GraphNodeType, string> = {
  entity: 'var(--accent-memory)',
  fact: 'var(--text-bright)',
  episode: 'var(--text-muted)',
  theme: 'var(--accent-tools)',
  question: 'var(--accent-goals)',
};

/** Fact history, from the graph alone: what it replaced, what replaced it, what it clashes with. */
export function factHistory(id: string, graph: MemoryGraph): { replaces: string[]; replacedBy: string[]; contradicts: string[]; sources: string[] } {
  const out = { replaces: [] as string[], replacedBy: [] as string[], contradicts: [] as string[], sources: [] as string[] };
  for (const e of graph.edges) {
    if (e.type === 'supersedes') {
      if (e.source === id) out.replaces.push(e.target);
      if (e.target === id) out.replacedBy.push(e.source);
    } else if (e.type === 'contradicts' && (e.source === id || e.target === id)) {
      out.contradicts.push(e.source === id ? e.target : e.source);
    } else if (e.type === 'derived_from' && e.source === id) {
      out.sources.push(e.target);
    }
  }
  return out;
}
