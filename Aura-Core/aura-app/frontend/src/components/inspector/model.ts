import type { Accent } from '../ui';

/** Subsystem colour for a span, from its kind and name. */
export function spanAccent(name: string, kind: string): Accent {
  const n = name.toLowerCase();
  if (n.includes('appraisal') || n.includes('emotion')) return 'emotion';
  if (n.startsWith('recall') || n === 'post.episode' || n === 'context') return 'memory';
  if (kind === 'tool' || kind === 'presence' || n.includes('tool') || n === 'skills') return 'tools';
  if (n.startsWith('post.') && n !== 'post.l2') return 'learning';
  return 'decisions';
}

const BLOCK_ACCENT: Record<string, Accent> = {
  identity: 'decisions',
  emotion: 'emotion',
  memories: 'memory',
  tools: 'tools',
  history: 'learning',
  user_message: 'goals',
  tool_results: 'tools',
};
export function blockAccent(name: string): Accent {
  return BLOCK_ACCENT[name] ?? 'decisions';
}

export function fmtMs(ms: number | null | undefined): string {
  if (ms == null) return '-';
  return ms >= 1000 ? `${(ms / 1000).toFixed(2)} s` : `${Math.round(ms)} ms`;
}
export function fmtPct(x: number | null | undefined): string {
  return x == null ? '-' : `${(x * 100).toFixed(1)}%`;
}
export function fmtCost(c: number | null | undefined): string {
  return c == null ? '-' : `$${c.toFixed(c < 0.01 ? 5 : 3)}`;
}
