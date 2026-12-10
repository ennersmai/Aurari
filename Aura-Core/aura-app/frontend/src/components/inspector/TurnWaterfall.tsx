import React from 'react';
import { accentVar, Legend, SUBSYSTEMS } from '../ui';
import type { TraceSpan } from '../../services/inspectorService';
import { fmtCost, fmtMs, spanAccent } from './model';

export interface TurnWaterfallProps {
  spans: TraceSpan[];
  durationMs?: number | null;
}

const LEGEND = SUBSYSTEMS.map((a) => ({ label: a, accent: a }));
const COLS = '180px 1fr 150px';

/** One row per span: label left, bar on a shared time axis, coloured by subsystem. */
export function TurnWaterfall({ spans, durationMs }: TurnWaterfallProps) {
  if (!spans.length) {
    return <p style={{ color: 'var(--text-muted)', fontSize: 13 }}>No spans recorded for this turn.</p>;
  }
  const end = Math.max(durationMs ?? 0, ...spans.map((s) => s.start_ms + (s.duration_ms ?? 0)), 1);
  const ticks = [0, 0.25, 0.5, 0.75, 1].map((f) => f * end);
  return (
    <div data-testid="waterfall">
      <Legend items={LEGEND} />
      <div style={{ overflowX: 'auto', marginTop: 'var(--space-4)' }}>
        <div style={{ minWidth: 560 }}>
          <div style={{ display: 'grid', gridTemplateColumns: COLS, gap: 'var(--space-3)',
            fontSize: 11, color: 'var(--text-muted)', marginBottom: 'var(--space-2)' }}>
            <span />
            <div className="tabular-nums" style={{ display: 'flex', justifyContent: 'space-between' }}>
              {ticks.map((t) => <span key={t}>{fmtMs(t)}</span>)}
            </div>
            <span />
          </div>
          {spans.map((s, i) => {
            const accent = spanAccent(s.name, s.kind);
            const left = (s.start_ms / end) * 100;
            const width = Math.max(((s.duration_ms ?? 0) / end) * 100, 0.4);
            const tokens = s.tokens_in != null || s.tokens_out != null
              ? `${s.tokens_in ?? 0} in / ${s.tokens_out ?? 0} out${s.tokens_estimated ? ' (est.)' : ''}` : '';
            const tip = [s.name, fmtMs(s.duration_ms), s.model, tokens, s.cost_usd != null ? fmtCost(s.cost_usd) : '']
              .filter(Boolean).join(' - ');
            return (
              <div key={`${s.name}-${i}`} data-span={s.name} data-accent={accent} title={tip}
                style={{ display: 'grid', gridTemplateColumns: COLS, gap: 'var(--space-3)',
                  alignItems: 'center', height: 26, fontSize: 12 }}>
                <span style={{ paddingLeft: s.parent ? 'var(--space-4)' : 0, overflow: 'hidden', textOverflow: 'ellipsis',
                  whiteSpace: 'nowrap', color: 'var(--text-bright)' }}>{s.name}</span>
                <div style={{ position: 'relative', height: 10, background: 'var(--glass-fill)', borderRadius: 5 }}>
                  <div data-bar style={{ position: 'absolute', left: `${left}%`, width: `${width}%`, top: 0, bottom: 0,
                    borderRadius: 5, background: accentVar(accent), boxShadow: `0 0 8px ${accentVar(accent)}` }} />
                </div>
                <span className="tabular-nums" style={{ color: 'var(--text-muted)', textAlign: 'right' }}>
                  {fmtMs(s.duration_ms)}{s.cost_usd != null ? ` - ${fmtCost(s.cost_usd)}` : ''}
                </span>
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}
