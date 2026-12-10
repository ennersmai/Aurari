/** Pure helpers for the four mind views (P2-17). Nothing here invents data the backend did not send. */
import type { EmotionState, GoalRow, TaskNodeRow } from '../../services/inspectorService';

export const ms = (iso?: string | null): number | null => {
  if (!iso) return null;
  const t = Date.parse(iso);
  return Number.isNaN(t) ? null : t;
};

/** Dimensions ordered by how far they moved (max - min) over the window; all-zero ones are dropped. */
export function activeDimensions(states: EmotionState[], max = 5): string[] {
  const range = new Map<string, [number, number]>();
  for (const s of states) {
    for (const [k, v] of Object.entries(s.vector ?? {})) {
      if (typeof v !== 'number') continue;
      const r = range.get(k);
      range.set(k, r ? [Math.min(r[0], v), Math.max(r[1], v)] : [v, v]);
    }
  }
  return [...range.entries()]
    .map(([k, [lo, hi]]) => [k, hi - lo, hi] as const)
    .sort((a, b) => b[1] - a[1] || b[2] - a[2])
    .filter(([, spread, hi]) => spread > 0 || hi > 0)
    .slice(0, max)
    .map(([k]) => k);
}

export interface GoalNode { goal: GoalRow; children: GoalNode[] }

/** Goal forest: a goal whose parent is not in the list is a root. */
export function goalForest(goals: GoalRow[]): GoalNode[] {
  const byId = new Map(goals.map((g) => [g.id, { goal: g, children: [] as GoalNode[] }]));
  const roots: GoalNode[] = [];
  for (const node of byId.values()) {
    const parent = node.goal.parent_id ? byId.get(node.goal.parent_id) : undefined;
    if (parent && parent !== node) parent.children.push(node);
    else roots.push(node);
  }
  return roots;
}

/** Progress from evidence: met criteria, else done milestones, else the stored number (flagged as such). */
export function goalProgress(g: GoalRow): { fraction: number; basis: 'criteria' | 'milestones' | 'stored'; label: string } {
  if (g.criteria_total > 0) {
    return { fraction: g.criteria_met / g.criteria_total, basis: 'criteria', label: `${g.criteria_met}/${g.criteria_total} criteria met` };
  }
  if (g.milestones_total > 0) {
    return { fraction: g.milestones_done / g.milestones_total, basis: 'milestones', label: `${g.milestones_done}/${g.milestones_total} milestones done` };
  }
  return { fraction: g.progress, basis: 'stored', label: 'no evidence recorded yet' };
}

/** Column index of every node: 0 without dependencies, else one past its deepest dependency. */
export function nodeLevels(nodes: TaskNodeRow[]): Map<string, number> {
  const byId = new Map(nodes.map((n) => [n.node_id, n]));
  const memo = new Map<string, number>();
  const visit = (id: string, seen: Set<string>): number => {
    if (memo.has(id)) return memo.get(id)!;
    const node = byId.get(id);
    if (!node || seen.has(id)) return 0;
    seen.add(id);
    const level = node.depends_on.length ? 1 + Math.max(...node.depends_on.map((d) => visit(d, seen))) : 0;
    memo.set(id, level);
    return level;
  };
  nodes.forEach((n) => visit(n.node_id, new Set()));
  return memo;
}

/** Node statuses that carry a gate result (review verdict or a stop) in the report. */
export const GATE_STATUSES = new Set(['ready_to_merge', 'failed', 'interrupted', 'skipped']);
export const isLive = (status: string): boolean => status === 'running' || status === 'planned';

export const fmtTime = (iso?: string | null): string => {
  const t = ms(iso);
  return t === null ? '-' : new Date(t).toISOString().replace('T', ' ').slice(0, 16);
};
export const pct = (x: number): string => `${Math.round(x * 100)}%`;
export const usd = (x: number | null | undefined): string => (x == null ? '-' : `$${x.toFixed(x < 0.01 ? 4 : 2)}`);
