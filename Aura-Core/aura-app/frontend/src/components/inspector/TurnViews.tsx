import React from 'react';
import { GlassCard } from '../ui';
import type { TurnDetail, TurnSummary } from '../../services/inspectorService';
import { TurnWaterfall } from './TurnWaterfall';
import { TokenBar } from './TokenBar';
import { fmtCost, fmtMs } from './model';

export function TurnList({ turns, selected, onSelect }: {
  turns: TurnSummary[];
  selected: string | null;
  onSelect: (id: string) => void;
}) {
  return (
    <ul style={{ listStyle: 'none', margin: 0, padding: 0, display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
      {turns.map((t) => {
        const on = t.turn_id === selected;
        return (
          <li key={t.turn_id}>
            <button type="button" data-turn={t.turn_id} aria-current={on} onClick={() => onSelect(t.turn_id)}
              style={{ width: '100%', textAlign: 'left', padding: 'var(--space-3)', borderRadius: 'var(--space-3)',
                cursor: 'pointer', color: 'var(--text-bright)', font: 'inherit', fontSize: 13,
                background: on ? 'var(--glass-fill)' : 'transparent',
                border: `1px solid ${on ? 'var(--accent-decisions)' : 'var(--glass-stroke)'}` }}>
              <div className="tabular-nums">{t.started_at}</div>
              <div className="tabular-nums" style={{ color: 'var(--text-muted)', fontSize: 12 }}>
                {fmtMs(t.duration_ms)} - {t.span_count} spans - {fmtCost(t.total_cost_usd)}
                {t.outcome ? ` - ${t.outcome}` : ''}
              </div>
            </button>
          </li>
        );
      })}
    </ul>
  );
}

export function TurnDetailView({ turn }: { turn: TurnDetail }) {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-5)' }}>
      <GlassCard title="Where the time went" accent="decisions">
        <p className="tabular-nums" style={{ margin: '0 0 var(--space-4)', color: 'var(--text-muted)', fontSize: 13 }}>
          {fmtMs(turn.duration_ms)} total - {fmtCost(turn.total_cost_usd)}
          {turn.cost_complete === false ? ' (lower bound)' : ''}
          {turn.route ? ` - route ${turn.route}` : ''}{turn.tier ? ` - tier ${turn.tier}` : ''}
        </p>
        <TurnWaterfall spans={turn.spans} durationMs={turn.duration_ms} />
      </GlassCard>
      <GlassCard title="Where the tokens went" accent="goals">
        <TokenBar blocks={turn.prompt_blocks} userMessageShare={turn.user_message_share}
          tokensCached={turn.tokens_cached} contextBudget={turn.context_budget} />
      </GlassCard>
    </div>
  );
}
