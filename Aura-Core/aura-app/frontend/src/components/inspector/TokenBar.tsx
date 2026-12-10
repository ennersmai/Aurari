import React from 'react';
import { accentVar } from '../ui';
import { blockAccent, fmtPct } from './model';

export interface TokenBarProps {
  blocks: Record<string, number> | null;
  userMessageShare?: number | null;
  tokensCached?: number | null;
  contextBudget?: Record<string, unknown> | null;
}

const num = (v: unknown): string => (typeof v === 'number' ? v.toLocaleString() : '-');

const CONTEXT_FIELDS: Array<[string, string]> = [
  ['Memory budget', 'memory_budget'],
  ['History budget', 'history_budget'],
  ['Memory used', 'memory_tokens'],
  ['History used', 'history_tokens'],
  ['Summary', 'summary_tokens'],
  ['History kept', 'history_messages'],
  ['Left out', 'history_messages_left_out'],
  ['Dedup dropped', 'dedup_dropped'],
];

/** Stacked bar of prompt tokens per block, with the user-message share as the headline. */
export function TokenBar({ blocks, userMessageShare, tokensCached, contextBudget }: TokenBarProps) {
  const entries = Object.entries(blocks ?? {}).filter(([, v]) => v > 0);
  const total = entries.reduce((a, [, v]) => a + v, 0);
  const share = userMessageShare ?? (total && blocks ? (blocks.user_message ?? 0) / total : null);
  return (
    <div data-testid="token-bar">
      <div style={{ display: 'flex', alignItems: 'baseline', gap: 'var(--space-3)', marginBottom: 'var(--space-3)', flexWrap: 'wrap' }}>
        <span className="tabular-nums" data-testid="user-share"
          style={{ fontSize: 32, fontWeight: 600, color: 'var(--accent-goals)' }}>{fmtPct(share)}</span>
        <span style={{ color: 'var(--text-muted)', fontSize: 13 }}>
          of the prompt is the user message ({total.toLocaleString()} tokens total)
        </span>
      </div>
      {total === 0 ? (
        <p style={{ color: 'var(--text-muted)', fontSize: 13 }}>No prompt blocks recorded for this turn.</p>
      ) : (
        <>
          <div role="img" aria-label="Prompt tokens per block"
            style={{ display: 'flex', height: 18, borderRadius: 9, overflow: 'hidden', background: 'var(--glass-fill)' }}>
            {entries.map(([name, v]) => (
              <div key={name} data-block={name} title={`${name}: ${v} tokens`}
                style={{ width: `${(v / total) * 100}%`, background: accentVar(blockAccent(name)),
                  opacity: name === 'user_message' ? 1 : 0.7, minWidth: 2 }} />
            ))}
          </div>
          <ul style={{ listStyle: 'none', margin: 'var(--space-3) 0 0', padding: 0, display: 'grid',
            gridTemplateColumns: 'repeat(auto-fill, minmax(200px, 1fr))', gap: 'var(--space-2)', fontSize: 12 }}>
            {entries.map(([name, v]) => (
              <li key={name} style={{ display: 'flex', gap: 'var(--space-2)', alignItems: 'center', color: 'var(--text-muted)' }}>
                <span aria-hidden style={{ width: 8, height: 8, borderRadius: '50%', background: accentVar(blockAccent(name)) }} />
                <span style={{ flex: 1 }}>{name}</span>
                <span className="tabular-nums" style={{ color: 'var(--text-bright)' }}>{v.toLocaleString()}</span>
                <span className="tabular-nums">{fmtPct(v / total)}</span>
              </li>
            ))}
          </ul>
        </>
      )}
      {tokensCached != null && (
        <p data-testid="cached" className="tabular-nums" style={{ margin: 'var(--space-3) 0 0', fontSize: 13, color: 'var(--text-muted)' }}>
          Cached prompt tokens: <b style={{ color: 'var(--text-bright)' }}>{tokensCached.toLocaleString()}</b>
        </p>
      )}
      {contextBudget && (
        <dl data-testid="context-budget" className="tabular-nums"
          style={{ margin: 'var(--space-3) 0 0', display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(200px, 1fr))',
            gap: 'var(--space-2)', fontSize: 12, color: 'var(--text-muted)' }}>
          {CONTEXT_FIELDS.map(([label, key]) => (
            <div key={key} style={{ display: 'flex', justifyContent: 'space-between', gap: 'var(--space-2)' }}>
              <dt>{label}</dt>
              <dd style={{ margin: 0, color: 'var(--text-bright)' }}>{num(contextBudget[key])}</dd>
            </div>
          ))}
        </dl>
      )}
    </div>
  );
}
